pub mod metrics;
pub mod parser;
pub mod rework;

use crate::git::rework::Hunk;

#[derive(Debug, Clone)]
pub struct FileChange {
    pub added: usize,
    pub deleted: usize,
    pub head_path: String,
    pub old_path: String,
    pub new_path: String,
    pub hunks: Vec<Hunk>,
}

#[derive(Debug, Clone)]
pub struct CommitRecord {
    pub sha: String,
    pub ts: i64,
    pub author: String,
    pub subject: String,
    pub changes: Vec<FileChange>,
}

#[derive(Debug, Clone)]
pub struct FileGitSignals {
    pub path: String,
    pub commits: usize,
    pub churn_lines: usize,
    pub added_lines: usize,
    pub deleted_lines: usize,
    pub authors: usize,
    pub fix_commits: usize,
    pub fix_ratio: f64,
    pub early_rework_rate: f64,
    pub early_rework_lines: usize,
    pub out_coupled_partners: usize,
    pub in_coupled_partners: usize,
    pub coupling_cochanges: usize,
    pub coupling_max_in_conf: f64,
}

#[derive(Debug, Clone)]
pub struct CouplingPair {
    pub file_a: String,
    pub file_b: String,
    pub co_changes: usize,
    pub confidence_a_to_b: f64,
    pub confidence_b_to_a: f64,
}

pub fn is_test_or_noise(rel_path: &str) -> bool {
    let parts: Vec<String> = rel_path
        .split('/')
        .map(|p| p.to_ascii_lowercase())
        .collect();
    let Some(file_name) = parts.last() else {
        return false;
    };
    let dir_parts = &parts[..parts.len().saturating_sub(1)];
    if dir_parts.iter().any(|d| {
        matches!(
            d.as_str(),
            "tests" | "test" | "docs" | "examples" | "benchmarks" | "benches" | "scripts"
        )
    }) {
        return true;
    }
    file_name.starts_with("test_")
        || file_name.ends_with("_test.py")
        || file_name.ends_with("_test.rs")
        || file_name == "conftest.py"
}
