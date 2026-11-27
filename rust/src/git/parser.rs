use std::collections::HashMap;
use std::path::Path;
use std::process::Command;

use crate::git::{CommitRecord, FileChange};

const RECORD_SEP: char = '\x1e';

fn normalize_git_path(raw: &str) -> String {
    raw.trim()
        .trim_matches('"')
        .replace('\\', "/")
        .replace("//", "/")
}

/// Parsea el formato de `--find-renames --numstat` de git:
/// - `src/{old.rs => new.rs}`
/// - `old/path.py => new/path.py`
/// - `plain/path.py`
pub fn parse_rename(raw_path: &str) -> (String, String) {
    let Some((left, right)) = raw_path.split_once(" => ") else {
        let p = normalize_git_path(raw_path);
        return (p.clone(), p);
    };

    if let (Some(open_idx), Some(close_idx)) = (raw_path.find('{'), raw_path.rfind('}')) {
        if open_idx < close_idx {
            let prefix = &raw_path[..open_idx];
            let middle = &raw_path[open_idx + 1..close_idx];
            let suffix = &raw_path[close_idx + 1..];
            if let Some((old_mid, new_mid)) = middle.split_once(" => ") {
                let old_p = normalize_git_path(&format!("{prefix}{old_mid}{suffix}"));
                let new_p = normalize_git_path(&format!("{prefix}{new_mid}{suffix}"));
                return (old_p, new_p);
            }
        }
    }

    (normalize_git_path(left), normalize_git_path(right))
}

/// Parsea la salida de `git log` (que viene de mas nuevo a mas viejo) resolviendo renames
/// hacia HEAD y devuelve los commits ordenados cronologicamente (mas viejo -> mas nuevo).
pub fn parse_git_log_output(stdout: &str) -> Vec<CommitRecord> {
    let mut newest_first: Vec<CommitRecord> = Vec::new();
    let mut rename_to_head: HashMap<String, String> = HashMap::new();

    for block in stdout.split(RECORD_SEP) {
        let block = block.trim();
        if block.is_empty() {
            continue;
        }
        let mut lines = block.lines();
        let Some(header_line) = lines.next() else {
            continue;
        };

        let mut header_parts = header_line.splitn(4, '|');
        let (Some(sha), Some(ts_str), Some(author), Some(subject)) = (
            header_parts.next(),
            header_parts.next(),
            header_parts.next(),
            header_parts.next(),
        ) else {
            continue;
        };
        let Ok(ts) = ts_str.trim().parse::<i64>() else {
            continue;
        };

        let mut changes = Vec::new();
        for line in lines {
            if line.trim().is_empty() {
                continue;
            }
            let mut parts = line.splitn(3, '\t');
            let (Some(add_s), Some(del_s), Some(raw_path)) =
                (parts.next(), parts.next(), parts.next())
            else {
                continue;
            };
            // Binarios salen como "-" en numstat; no tienen sentido para churn de lineas.
            if add_s == "-" || del_s == "-" {
                continue;
            }
            let (Ok(added), Ok(deleted)) = (add_s.parse::<usize>(), del_s.parse::<usize>()) else {
                continue;
            };

            let (old_p, new_p) = parse_rename(raw_path);
            let head_path = rename_to_head
                .get(&new_p)
                .cloned()
                .unwrap_or_else(|| new_p.clone());
            if old_p != new_p {
                rename_to_head.insert(old_p.clone(), head_path.clone());
            }

            changes.push(FileChange {
                added,
                deleted,
                head_path,
                old_path: old_p,
                new_path: new_p,
            });
        }

        if !changes.is_empty() {
            newest_first.push(CommitRecord {
                sha: sha.to_string(),
                ts,
                author: author.trim().to_ascii_lowercase(),
                subject: subject.to_string(),
                changes,
            });
        }
    }

    newest_first.reverse();
    newest_first
}

pub fn load_git_commits(repo_path: &Path, max_commits: usize) -> Result<Vec<CommitRecord>, String> {
    let pretty = format!("--pretty=format:{RECORD_SEP}%H|%ct|%ae|%s");
    let limit = format!("-n{max_commits}");
    let output = Command::new("git")
        .arg("-C")
        .arg(repo_path)
        .arg("log")
        .arg(&limit)
        .arg("--no-merges")
        .arg("--find-renames")
        .arg(&pretty)
        .arg("--numstat")
        .output()
        .map_err(|e| format!("no se pudo ejecutar git log: {e}"))?;

    if !output.status.success() {
        let stderr = String::from_utf8_lossy(&output.stderr);
        return Err(format!("git log fallo en {}: {stderr}", repo_path.display()));
    }

    let stdout = String::from_utf8_lossy(&output.stdout);
    Ok(parse_git_log_output(&stdout))
}

/// Rebobina los renames ocurridos en T2 para conocer el path exacto de cada archivo
/// en el commit frontera entre T1 y T2 (permite leer el AST historico sin leakage).
pub fn map_head_paths_to_past(
    head_paths: &[String],
    future_commits_chrono: &[CommitRecord],
) -> HashMap<String, String> {
    let mut mapping: HashMap<String, String> = head_paths
        .iter()
        .map(|p| (p.clone(), p.clone()))
        .collect();

    for commit in future_commits_chrono.iter().rev() {
        for ch in &commit.changes {
            if ch.old_path != ch.new_path {
                if let Some(current) = mapping.get_mut(&ch.head_path) {
                    if *current == ch.new_path {
                        *current = ch.old_path.clone();
                    }
                }
            }
        }
    }
    mapping
}

/// Lista los archivos modificados entre `base_ref` y `head_ref` (o el working tree si head_ref es None).
pub fn list_changed_files(
    repo_path: &Path,
    base_ref: &str,
    head_ref: Option<&str>,
) -> Result<Vec<String>, String> {
    let mut cmd = Command::new("git");
    cmd.arg("-C")
        .arg(repo_path)
        .arg("diff")
        .arg("--name-only")
        .arg("--diff-filter=ACMR");

    match head_ref {
        Some(head) => {
            // Tres puntos (`base...head`) compara contra el merge-base real del branch,
            // igual que un PR de GitHub, sin ruido de commits nuevos en main.
            cmd.arg(format!("{base_ref}...{head}"));
        }
        None => {
            cmd.arg(base_ref);
        }
    }

    let output = cmd
        .output()
        .map_err(|e| format!("no se pudo ejecutar git diff: {e}"))?;

    if !output.status.success() {
        let stderr = String::from_utf8_lossy(&output.stderr);
        return Err(format!("git diff fallo: {stderr}"));
    }

    let stdout = String::from_utf8_lossy(&output.stdout);
    let mut files: Vec<String> = stdout
        .lines()
        .map(normalize_git_path)
        .filter(|p| !p.is_empty())
        .collect();
    files.sort();
    files.dedup();
    Ok(files)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn unwinds_chained_renames_to_head_and_back_to_past() {
        // Commit mas nuevo renombra b.py -> c.py; commit mas viejo renombra a.py -> b.py
        let raw = format!(
            "{sep}sha2|200|dev@x.com|rename b to c\n1\t1\tsrc/{{b.py => c.py}}\n\
             {sep}sha1|100|dev@x.com|rename a to b\n5\t0\tsrc/{{a.py => b.py}}\n",
            sep = RECORD_SEP
        );
        let commits = parse_git_log_output(&raw);
        assert_eq!(commits.len(), 2);
        // En orden cronologico, ambos cambios deben apuntar al path final src/c.py
        assert_eq!(commits[0].sha, "sha1");
        assert_eq!(commits[0].changes[0].head_path, "src/c.py");
        assert_eq!(commits[1].sha, "sha2");
        assert_eq!(commits[1].changes[0].head_path, "src/c.py");

        // Si T2 contiene solo sha2, al final de T1 el archivo se llamaba src/b.py
        let past = map_head_paths_to_past(&["src/c.py".to_string()], &commits[1..]);
        assert_eq!(past.get("src/c.py").map(String::as_str), Some("src/b.py"));
    }
}
