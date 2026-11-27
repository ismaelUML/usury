use std::collections::{HashMap, HashSet};
use std::sync::LazyLock;

use regex::Regex;

use crate::ast::is_supported_source;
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

    // Ventana deslizante (timestamp, added_lines) por archivo para rework temprano
    let mut recent_adds: HashMap<String, Vec<(i64, usize)>> = HashMap::new();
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

            let recent = recent_adds.entry(path.clone()).or_default();
            recent.retain(|(prev_ts, _)| commit.ts - *prev_ts <= window_secs);
            let recent_pool: usize = recent.iter().map(|(_, a)| *a).sum();
            if ch.deleted > 0 && recent_pool > 0 {
                *rework_deleted.entry(path.clone()).or_insert(0) += ch.deleted.min(recent_pool);
            }
            if ch.added > 0 {
                recent.push((commit.ts, ch.added));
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
    use crate::git::FileChange;

    fn make_commit(ts: i64, author: &str, subject: &str, files: &[(&str, usize, usize)]) -> CommitRecord {
        CommitRecord {
            sha: format!("sha{ts}"),
            ts,
            author: author.to_string(),
            subject: subject.to_string(),
            changes: files
                .iter()
                .map(|(p, add, del)| FileChange {
                    added: *add,
                    deleted: *del,
                    head_path: (*p).to_string(),
                    old_path: (*p).to_string(),
                    new_path: (*p).to_string(),
                })
                .collect(),
        }
    }

    #[test]
    fn tracks_in_coupling_for_hubs_and_early_rework() {
        let day = 86_400;
        let commits = vec![
            make_commit(1 * day, "a@x.com", "feat core", &[("hub.rs", 100, 0), ("leaf.rs", 20, 0)]),
            make_commit(3 * day, "b@x.com", "fix hub bug", &[("hub.rs", 10, 40), ("leaf.rs", 5, 2)]),
            make_commit(5 * day, "c@x.com", "update leaf", &[("hub.rs", 5, 0), ("leaf.rs", 8, 1)]),
            make_commit(30 * day, "a@x.com", "touch hub only", &[("hub.rs", 20, 5)]),
            make_commit(40 * day, "a@x.com", "touch hub again", &[("hub.rs", 15, 0)]),
            make_commit(50 * day, "a@x.com", "touch hub 3", &[("hub.rs", 10, 0)]),
        ];

        let (signals, pairs) = aggregate_git_signals(&commits, 14, 3);
        let hub = signals.get("hub.rs").expect("hub presente");
        let leaf = signals.get("leaf.rs").expect("leaf presente");

        // leaf cambio 3 veces y en el 100% arrastro a hub -> hub tiene in_coupled_partners == 1
        assert_eq!(hub.in_coupled_partners, 1);
        assert_eq!(hub.coupling_cochanges, 3);
        assert_eq!(hub.authors, 3);
        assert_eq!(hub.fix_commits, 1);
        // 40 lineas borradas 2 dias despues de agregar 100 -> rework temprano == 40
        assert_eq!(hub.early_rework_lines, 40);
        assert_eq!(leaf.out_coupled_partners, 1);
        assert_eq!(pairs.len(), 1);
    }
}
