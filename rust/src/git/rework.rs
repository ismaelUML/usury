//! Exact hunk-level early rework tracking via line-interval coordinate transforms.
//!
//! En v0.1.0 usabamos un proxy a nivel archivo (si se borraban lineas en un archivo
//! tocado recientemente, sumaba rework aunque fuera en otra punta del archivo).
//! Aca rastreamos intervalos [start, end) exactos de lineas agregadas en la ventana
//! reciente y los desplazamos commit a commit segun los hunks `@@ -a,b +c,d @@`.

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Hunk {
    /// 1-based start in pre-commit file (0 when inserting at top of an empty file).
    pub old_start: usize,
    pub old_count: usize,
    /// 1-based start in post-commit file (0 when deleting the entire file).
    pub new_start: usize,
    pub new_count: usize,
}

impl Hunk {
    /// Intervalo 0-based semi-abierto [start, end) en coordenadas PRE-commit.
    /// Para inserciones puras (`old_count == 0`), el punto de insercion es exactamente
    /// `old_start` (despues de la linea 1-based `old_start`).
    pub fn pre_delete_range(self) -> (usize, usize) {
        if self.old_count == 0 {
            (self.old_start, self.old_start)
        } else {
            let start = self.old_start.saturating_sub(1);
            (start, start + self.old_count)
        }
    }

    /// Intervalo 0-based semi-abierto [start, end) en coordenadas POST-commit.
    pub fn post_insert_range(self) -> Option<(usize, usize)> {
        if self.new_count == 0 {
            return None;
        }
        let start = self.new_start.saturating_sub(1);
        Some((start, start + self.new_count))
    }

    pub fn line_delta(self) -> isize {
        self.new_count as isize - self.old_count as isize
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
struct AddedSpan {
    start: usize,
    end: usize,
    ts: i64,
}

#[derive(Debug, Default, Clone)]
pub struct FileReworkTracker {
    spans: Vec<AddedSpan>,
}

impl FileReworkTracker {
    /// Aplica los hunks ordenados de un commit en `commit_ts` y devuelve la cantidad
    /// exacta de lineas borradas/reescritas que solapaban codigo agregado dentro de
    /// `window_secs`.
    pub fn apply_commit(&mut self, commit_ts: i64, window_secs: i64, hunks: &[Hunk]) -> usize {
        self.spans
            .retain(|s| commit_ts.saturating_sub(s.ts) <= window_secs);

        if hunks.is_empty() {
            return 0;
        }

        let mut rework_lines = 0usize;
        let mut next_spans: Vec<AddedSpan> = Vec::with_capacity(self.spans.len() + hunks.len());

        for span in &self.spans {
            let mut cur_start = span.start;
            let cur_end = span.end;
            let mut cum_shift: isize = 0;

            for hunk in hunks {
                let (d0, d1) = hunk.pre_delete_range();

                // Parte intacta estrictamente antes del hunk
                if cur_start < d0 {
                    let left_end = cur_end.min(d0);
                    push_shifted(&mut next_spans, cur_start, left_end, cum_shift, span.ts);
                    cur_start = left_end;
                }

                // Parte que solapa exactamente con lineas borradas/reemplazadas
                if cur_start < cur_end && cur_start < d1 && cur_end > d0 {
                    let ov_start = cur_start.max(d0);
                    let ov_end = cur_end.min(d1);
                    rework_lines += ov_end - ov_start;
                    cur_start = ov_end;
                }

                cum_shift += hunk.line_delta();
                if cur_start >= cur_end {
                    break;
                }
            }

            // Cola que sobrevivio a todos los hunks del commit
            if cur_start < cur_end {
                push_shifted(&mut next_spans, cur_start, cur_end, cum_shift, span.ts);
            }
        }

        for hunk in hunks {
            if let Some((ins_start, ins_end)) = hunk.post_insert_range() {
                next_spans.push(AddedSpan {
                    start: ins_start,
                    end: ins_end,
                    ts: commit_ts,
                });
            }
        }

        // Ordenamos y compactamos spans contiguos del mismo commit para no crecer sin limite
        next_spans.sort_unstable_by_key(|s| (s.start, s.end));
        let mut merged: Vec<AddedSpan> = Vec::with_capacity(next_spans.len());
        for span in next_spans {
            if let Some(last) = merged.last_mut()
                && last.ts == span.ts
                && last.end >= span.start
            {
                last.end = last.end.max(span.end);
                continue;
            }
            merged.push(span);
        }
        self.spans = merged;

        rework_lines
    }
}

fn push_shifted(out: &mut Vec<AddedSpan>, start: usize, end: usize, shift: isize, ts: i64) {
    if start >= end {
        return;
    }
    let s = (start as isize + shift).max(0) as usize;
    let e = (end as isize + shift).max(0) as usize;
    if s < e {
        out.push(AddedSpan { start: s, end: e, ts });
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const DAY: i64 = 86_400;
    const WINDOW: i64 = 14 * DAY;

    #[test]
    fn unrelated_deletion_elsewhere_in_file_counts_zero_rework() {
        let mut tracker = FileReworkTracker::default();
        // Dia 1: se agregan 50 lineas al final del archivo (lineas 500..550)
        let r1 = tracker.apply_commit(
            DAY,
            WINDOW,
            &[Hunk {
                old_start: 499,
                old_count: 0,
                new_start: 500,
                new_count: 50,
            }],
        );
        assert_eq!(r1, 0);

        // Dia 3: otro dev borra 30 lineas legacy arriba (lineas 10..40) -> cero solapamiento
        let r2 = tracker.apply_commit(
            3 * DAY,
            WINDOW,
            &[Hunk {
                old_start: 10,
                old_count: 30,
                new_start: 10,
                new_count: 0,
            }],
        );
        assert_eq!(r2, 0);
    }

    #[test]
    fn tracks_exact_overlap_after_coordinate_shift_above() {
        let mut tracker = FileReworkTracker::default();
        // Dia 1: agrega 10 lineas en 11..21 (0-based [10, 20))
        tracker.apply_commit(
            DAY,
            WINDOW,
            &[Hunk {
                old_start: 10,
                old_count: 0,
                new_start: 11,
                new_count: 10,
            }],
        );

        // Dia 2: inserta 5 lineas arriba del todo -> el bloque pasa a 16..26 (0-based [15, 25))
        let r_shift = tracker.apply_commit(
            2 * DAY,
            WINDOW,
            &[Hunk {
                old_start: 0,
                old_count: 0,
                new_start: 1,
                new_count: 5,
            }],
        );
        assert_eq!(r_shift, 0);

        // Dia 5: reescribe lineas 18..22 (4 lineas) -> debe detectar exactamente 4 lineas de rework
        let r_hit = tracker.apply_commit(
            5 * DAY,
            WINDOW,
            &[Hunk {
                old_start: 18,
                old_count: 4,
                new_start: 18,
                new_count: 6,
            }],
        );
        assert_eq!(r_hit, 4);
    }

    #[test]
    fn insertion_inside_recent_span_splits_without_false_rework() {
        let mut tracker = FileReworkTracker::default();
        // Agrega 10 lineas en 11..21 ([10, 20))
        tracker.apply_commit(
            DAY,
            WINDOW,
            &[Hunk {
                old_start: 10,
                old_count: 0,
                new_start: 11,
                new_count: 10,
            }],
        );

        // Inserta 3 lineas en el medio (despues de linea 15) -> 0 rework
        let r_ins = tracker.apply_commit(
            2 * DAY,
            WINDOW,
            &[Hunk {
                old_start: 15,
                old_count: 0,
                new_start: 16,
                new_count: 3,
            }],
        );
        assert_eq!(r_ins, 0);

        // Dia 4: borra lineas 19..24 (la segunda mitad desplazada [18, 23)) -> 5 lineas exactas
        let r_del = tracker.apply_commit(
            4 * DAY,
            WINDOW,
            &[Hunk {
                old_start: 19,
                old_count: 5,
                new_start: 19,
                new_count: 0,
            }],
        );
        assert_eq!(r_del, 5);
    }

    #[test]
    fn expires_spans_outside_rework_window() {
        let mut tracker = FileReworkTracker::default();
        tracker.apply_commit(
            DAY,
            WINDOW,
            &[Hunk {
                old_start: 0,
                old_count: 0,
                new_start: 1,
                new_count: 20,
            }],
        );
        // Dia 20 (> 14 dias): borrar esas lineas ya no es rework temprano
        let r = tracker.apply_commit(
            20 * DAY,
            WINDOW,
            &[Hunk {
                old_start: 1,
                old_count: 20,
                new_start: 1,
                new_count: 0,
            }],
        );
        assert_eq!(r, 0);
    }
}
