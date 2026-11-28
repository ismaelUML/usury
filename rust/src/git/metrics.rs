use std::collections::{HashMap, HashSet};
use std::sync::LazyLock;

use regex::Regex;

use crate::ast::is_supported_source;
use crate::git::rework::FileReworkTracker;
use crate::git::{CommitRecord, CouplingPair, FileGitSignals};

static FIX_COMMIT_RE: LazyLock<Regex> = LazyLock::new(|| {
    Regex::new(r"(?i)\b(fix|fixes|fixed|bug|bugfix|hotfix|revert|regression|crash|broken|workaround)\b")
        .expect("regex valido")
});

// Commits masivos de formateo o rename global ensucian el acoplamiento temporal.
const MAX_FILES_FOR_COUPLING: usize = 15;
const COUPLING_CONF_THRESHOLD: f64 = 0.40;

pub fn aggregate_git_signals(
    commits_chrono: &[CommitRecord],
    rework_window_days: u64,
    min_co_changes: usize,
) -> (HashMap<String, FileGitSignals>, Vec<CouplingPair>) {
    let mut commits_by_file: HashMap<String, usize> = HashMap::new();
    let mut added_by_file: HashMap<String, usize> = HashMap::new();
    let mut deleted_by_file: HashMap<String, usize> = HashMap::new();
    let mut authors_by_file: HashMap<String, HashSet<String>> = HashMap::new();
    let mut fix_by_file: HashMap<String, usize> = HashMap::new();

    // Rastreador exacto de intervalos de lineas por archivo (reemplaza el proxy de v0.1.0)
    let mut rework_trackers: HashMap<String, FileReworkTracker> = HashMap::new();
    let mut rework_deleted: HashMap<String, usize> = HashMap::new();
    let mut pair_counts: HashMap<(String, String), usize> = HashMap::new();

    let window_secs = (rework_window_days as i64) * 86_400;

    for commit in commits_chrono {
        let is_fix = FIX_COMMIT_RE.is_match(&commit.subject);
        let mut touched_sources: Vec<String> = Vec::new();

        for ch in &commit.changes {
            if !is_supported_source(&ch.head_path) {
                continue;
            }
            let path = &ch.head_path;
            touched_sources.push(path.clone());

            *commits_by_file.entry(path.clone()).or_insert(0) += 1;
            *added_by_file.entry(path.clone()).or_insert(0) += ch.added;
            *deleted_by_file.entry(path.clone()).or_insert(0) += ch.deleted;
            authors_by_file
                .entry(path.clone())
                .or_default()
                .insert(commit.author.clone());
            if is_fix {
                *fix_by_file.entry(path.clone()).or_insert(0) += 1;
            }

            let tracker = rework_trackers.entry(path.clone()).or_default();
            let hit = tracker.apply_commit(commit.ts, window_secs, &ch.hunks);
            if hit > 0 {
                *rework_deleted.entry(path.clone()).or_insert(0) += hit;
            }
        }

        touched_sources.sort();
        touched_sources.dedup();
        if (2..=MAX_FILES_FOR_COUPLING).contains(&touched_sources.len()) {
            for i in 0..touched_sources.len() {
                for j in (i + 1)..touched_sources.len() {
                    let key = (touched_sources[i].clone(), touched_sources[j].clone());
                    *pair_counts.entry(key).or_insert(0) += 1;
                }
            }
        }
    }

    let mut out_partners: HashMap<String, usize> = HashMap::new();
    let mut in_partners: HashMap<String, usize> = HashMap::new();
    let mut cochange_load: HashMap<String, usize> = HashMap::new();
    let mut max_in_conf: HashMap<String, f64> = HashMap::new();
    let mut strong_pairs: Vec<CouplingPair> = Vec::new();

    for ((fa, fb), co_count) in pair_counts {
        if co_count < min_co_changes {
            continue;
        }
        let ca = *commits_by_file.get(&fa).unwrap_or(&1) as f64;
        let cb = *commits_by_file.get(&fb).unwrap_or(&1) as f64;
        let conf_ab = co_count as f64 / ca; // P(B | A)
        let conf_ba = co_count as f64 / cb; // P(A | B)

        *cochange_load.entry(fa.clone()).or_insert(0) += co_count;
        *cochange_load.entry(fb.clone()).or_insert(0) += co_count;

        let entry_a = max_in_conf.entry(fa.clone()).or_insert(0.0);
        *entry_a = entry_a.max(conf_ba);
        let entry_b = max_in_conf.entry(fb.clone()).or_insert(0.0);
        *entry_b = entry_b.max(conf_ab);

        if conf_ab >= COUPLING_CONF_THRESHOLD {
            *out_partners.entry(fa.clone()).or_insert(0) += 1;
            *in_partners.entry(fb.clone()).or_insert(0) += 1;
        }
        if conf_ba >= COUPLING_CONF_THRESHOLD {
            *out_partners.entry(fb.clone()).or_insert(0) += 1;
            *in_partners.entry(fa.clone()).or_insert(0) += 1;
        }

        if conf_ab.max(conf_ba) >= COUPLING_CONF_THRESHOLD {
            strong_pairs.push(CouplingPair {
                file_a: fa,
                file_b: fb,
                co_changes: co_count,
                confidence_a_to_b: conf_ab,
                confidence_b_to_a: conf_ba,
            });
        }
    }

    strong_pairs.sort_by(|a, b| {
        let sa = (a.co_changes as f64) * a.confidence_a_to_b.max(a.confidence_b_to_a);
        let sb = (b.co_changes as f64) * b.confidence_a_to_b.max(b.confidence_b_to_a);
        sb.total_cmp(&sa)
    });

    let mut signals = HashMap::with_capacity(commits_by_file.len());
    for (path, commits) in commits_by_file {
        let added = *added_by_file.get(&path).unwrap_or(&0);
        let deleted = *deleted_by_file.get(&path).unwrap_or(&0);
        let fixes = *fix_by_file.get(&path).unwrap_or(&0);
        let rework_lines = *rework_deleted.get(&path).unwrap_or(&0);
        let rework_rate = if added > 0 {
            (rework_lines as f64 / added as f64).min(1.0)
        } else {
            0.0
        };

        signals.insert(
            path.clone(),
            FileGitSignals {
                path: path.clone(),
                commits,
                churn_lines: added + deleted,
                added_lines: added,
                deleted_lines: deleted,
                authors: authors_by_file.get(&path).map_or(0, HashSet::len),
                fix_commits: fixes,
                fix_ratio: fixes as f64 / commits as f64,
                early_rework_rate: rework_rate,
                early_rework_lines: rework_lines,
                out_coupled_partners: *out_partners.get(&path).unwrap_or(&0),
                in_coupled_partners: *in_partners.get(&path).unwrap_or(&0),
                coupling_cochanges: *cochange_load.get(&path).unwrap_or(&0),
                coupling_max_in_conf: *max_in_conf.get(&path).unwrap_or(&0.0),
            },
        );
    }

    (signals, strong_pairs)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::git::rework::Hunk;
    use crate::git::FileChange;

    fn make_commit(
        ts: i64,
        author: &str,
        subject: &str,
        files: &[(&str, Vec<Hunk>)],
    ) -> CommitRecord {
        CommitRecord {
            sha: format!("sha{ts}"),
            ts,
            author: author.to_string(),
            subject: subject.to_string(),
            changes: files
                .iter()
                .map(|(p, hunks)| {
                    let added = hunks.iter().map(|h| h.new_count).sum();
                    let deleted = hunks.iter().map(|h| h.old_count).sum();
                    FileChange {
                        added,
                        deleted,
                        head_path: (*p).to_string(),
                        old_path: (*p).to_string(),
                        new_path: (*p).to_string(),
                        hunks: hunks.clone(),
                    }
                })
                .collect(),
        }
    }

    #[test]
    fn tracks_in_coupling_and_exact_hunk_rework_without_unrelated_false_positives() {
        let day = 86_400;
        let commits = vec![
            make_commit(
                1 * day,
                "a@x.com",
                "feat core",
                &[
                    (
                        "hub.rs",
                        vec![Hunk {
                            old_start: 100,
                            old_count: 0,
                            new_start: 101,
                            new_count: 100,
                        }],
                    ),
                    (
                        "leaf.rs",
                        vec![Hunk {
                            old_start: 0,
                            old_count: 0,
                            new_start: 1,
                            new_count: 20,
                        }],
                    ),
                ],
            ),
            // Dia 3: borra 40 lineas dentro del rango recien agregado [101..200] -> 40 rework
            // y tambien borra 25 lineas legacy en [10..34] -> 0 rework extra
            make_commit(
                3 * day,
                "b@x.com",
                "fix hub bug",
                &[
                    (
                        "hub.rs",
                        vec![
                            Hunk {
                                old_start: 10,
                                old_count: 25,
                                new_start: 10,
                                new_count: 0,
                            },
                            Hunk {
                                old_start: 110,
                                old_count: 40,
                                new_start: 85,
                                new_count: 10,
                            },
                        ],
                    ),
                    (
                        "leaf.rs",
                        vec![Hunk {
                            old_start: 5,
                            old_count: 2,
                            new_start: 5,
                            new_count: 5,
                        }],
                    ),
                ],
            ),
            make_commit(
                5 * day,
                "c@x.com",
                "update leaf",
                &[
                    (
                        "hub.rs",
                        vec![Hunk {
                            old_start: 1,
                            old_count: 0,
                            new_start: 2,
                            new_count: 5,
                        }],
                    ),
                    (
                        "leaf.rs",
                        vec![Hunk {
                            old_start: 1,
                            old_count: 1,
                            new_start: 1,
                            new_count: 8,
                        }],
                    ),
                ],
            ),
            make_commit(
                30 * day,
                "a@x.com",
                "touch hub only",
                &[(
                    "hub.rs",
                    vec![Hunk {
                        old_start: 1,
                        old_count: 5,
                        new_start: 1,
                        new_count: 20,
                    }],
                )],
            ),
            make_commit(
                40 * day,
                "a@x.com",
                "touch hub again",
                &[(
                    "hub.rs",
                    vec![Hunk {
                        old_start: 1,
                        old_count: 0,
                        new_start: 2,
                        new_count: 15,
                    }],
                )],
            ),
            make_commit(
                50 * day,
                "a@x.com",
                "touch hub 3",
                &[(
                    "hub.rs",
                    vec![Hunk {
                        old_start: 1,
                        old_count: 0,
                        new_start: 2,
                        new_count: 10,
                    }],
                )],
            ),
        ];

        let (signals, pairs) = aggregate_git_signals(&commits, 14, 3);
        let hub = signals.get("hub.rs").expect("hub presente");
        let leaf = signals.get("leaf.rs").expect("leaf presente");

        assert_eq!(hub.in_coupled_partners, 1);
        assert_eq!(hub.coupling_cochanges, 3);
        assert_eq!(hub.authors, 3);
        assert_eq!(hub.fix_commits, 1);
        // Solo las 40 lineas solapadas en [110..149] cuentan; las 25 legacy en [10..34] NO.
        assert_eq!(hub.early_rework_lines, 40);
        assert_eq!(leaf.out_coupled_partners, 1);
        assert_eq!(pairs.len(), 1);
    }
}
