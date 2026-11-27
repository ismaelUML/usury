pub mod python;
pub mod rust_lang;

use std::collections::HashMap;
use std::io::Write;
use std::path::Path;
use std::process::{Command, Stdio};
use std::sync::LazyLock;

use rayon::prelude::*;
use regex::Regex;
use tree_sitter::{Language, Node, Parser};

use crate::ast::python::PythonSpec;
use crate::ast::rust_lang::RustSpec;

// Contrato abierto/cerrado para lenguajes: sumar TypeScript o Go despues es
// implementar este trait en un archivo nuevo y registrarlo en `spec_for_path`.
pub trait LanguageSpec: Sync {
    fn name(&self) -> &'static str;
    fn extensions(&self) -> &'static [&'static str];
    fn language(&self) -> Language;
    fn function_kinds(&self) -> &'static [&'static str];
    fn nesting_kinds(&self) -> &'static [&'static str];
    fn flat_kinds(&self) -> &'static [&'static str];
    fn comment_kinds(&self) -> &'static [&'static str];
    fn is_boolean_op(&self, kind: &str, op_text: Option<&str>) -> bool;
    fn line_comment_prefix(&self) -> &'static str;
}

static PY_SPEC: PythonSpec = PythonSpec;
static RS_SPEC: RustSpec = RustSpec;

static SATD_RE: LazyLock<Regex> = LazyLock::new(|| {
    Regex::new(r"(?i)\b(TODO|FIXME|HACK|XXX|WORKAROUND|KLUDGE)\b").expect("regex valido")
});

#[derive(Debug, Clone)]
pub struct FileAstSignals {
    pub path: String,
    pub language: String,
    pub sloc: usize,
    pub cognitive_complexity: usize,
    pub max_func_cognitive: usize,
    pub cog_density: f64,
    pub max_nesting: usize,
    pub max_func_lines: usize,
    pub func_count: usize,
    pub satd_count: usize,
}

pub fn spec_for_path(path: &str) -> Option<&'static dyn LanguageSpec> {
    let ext = Path::new(path).extension()?.to_str()?;
    let specs: [&'static dyn LanguageSpec; 2] = [&PY_SPEC, &RS_SPEC];
    specs
        .into_iter()
        .find(|spec| spec.extensions().iter().any(|e| e.eq_ignore_ascii_case(ext)))
}

pub fn is_supported_source(path: &str) -> bool {
    spec_for_path(path).is_some()
}

#[derive(Default)]
struct WalkAcc {
    score: usize,
    max_func_cog: usize,
    max_nesting: usize,
    max_func_lines: usize,
    func_count: usize,
    satd_count: usize,
}

fn node_op_text<'a>(node: Node<'a>, source: &'a [u8]) -> Option<&'a str> {
    let op_node = node.child_by_field_name("operator")?;
    op_node.utf8_text(source).ok()
}

fn walk_node(node: Node<'_>, source: &[u8], spec: &dyn LanguageSpec, nesting: usize) -> WalkAcc {
    let mut acc = WalkAcc {
        max_nesting: nesting,
        ..Default::default()
    };

    let kind = node.kind();

    if spec.comment_kinds().contains(&kind) {
        if let Ok(text) = node.utf8_text(source) {
            if SATD_RE.is_match(text) {
                acc.satd_count += 1;
            }
        }
        return acc;
    }

    if spec.function_kinds().contains(&kind) {
        acc.func_count = 1;
        acc.max_func_lines = (node.end_position().row - node.start_position().row) + 1;
        // Funciones top-level (o metodos en impl/class) arrancan su cuenta interna en 0;
        // funciones anidadas dentro de control-flow heredan el peso del anidamiento.
        let child_nesting = if nesting > 0 { nesting + 1 } else { 0 };
        let mut own_body_cog = 0usize;

        let mut cursor = node.walk();
        for child in node.children(&mut cursor) {
            let child_acc = walk_node(child, source, spec, child_nesting);
            own_body_cog += child_acc.score;
            acc.max_func_cog = acc.max_func_cog.max(child_acc.max_func_cog);
            acc.max_nesting = acc.max_nesting.max(child_acc.max_nesting);
            acc.max_func_lines = acc.max_func_lines.max(child_acc.max_func_lines);
            acc.func_count += child_acc.func_count;
            acc.satd_count += child_acc.satd_count;
        }
        acc.score = own_body_cog;
        acc.max_func_cog = acc.max_func_cog.max(own_body_cog);
        return acc;
    }

    let mut next_nesting = nesting;
    if spec.nesting_kinds().contains(&kind) {
        acc.score += 1 + nesting;
        next_nesting = nesting + 1;
        acc.max_nesting = acc.max_nesting.max(next_nesting);
    } else if spec.flat_kinds().contains(&kind) {
        acc.score += 1;
    } else {
        let op_text = node_op_text(node, source);
        if spec.is_boolean_op(kind, op_text) {
            // Igual que la spec de Sonar: penalizamos la secuencia booleana inicial y
            // cada cambio de operador (ej. `a && b || c`), no cada `&&` repetido.
            match node.parent() {
                Some(parent)
                    if spec.is_boolean_op(parent.kind(), node_op_text(parent, source)) =>
                {
                    if op_text != node_op_text(parent, source) {
                        acc.score += 1;
                    }
                }
                _ => acc.score += 1,
            }
        }
    }

    let mut cursor = node.walk();
    for child in node.children(&mut cursor) {
        let child_acc = walk_node(child, source, spec, next_nesting);
        acc.score += child_acc.score;
        acc.max_func_cog = acc.max_func_cog.max(child_acc.max_func_cog);
        acc.max_nesting = acc.max_nesting.max(child_acc.max_nesting);
        acc.max_func_lines = acc.max_func_lines.max(child_acc.max_func_lines);
        acc.func_count += child_acc.func_count;
        acc.satd_count += child_acc.satd_count;
    }

    acc
}

fn count_sloc(source: &[u8], comment_prefix: &str) -> usize {
    let text = String::from_utf8_lossy(source);
    text.lines()
        .map(str::trim)
        .filter(|line| !line.is_empty() && !line.starts_with(comment_prefix))
        .count()
}

pub fn analyze_source_bytes(path: &str, source: &[u8]) -> Option<FileAstSignals> {
    let spec = spec_for_path(path)?;
    let mut parser = Parser::new();
    parser.set_language(&spec.language()).ok()?;
    let tree = parser.parse(source, None)?;

    let acc = walk_node(tree.root_node(), source, spec, 0);
    let sloc = count_sloc(source, spec.line_comment_prefix());
    let cog_density = if sloc > 0 {
        acc.score as f64 / sloc as f64
    } else {
        0.0
    };

    Some(FileAstSignals {
        path: path.to_string(),
        language: spec.name().to_string(),
        sloc,
        cognitive_complexity: acc.score,
        max_func_cognitive: acc.max_func_cog,
        cog_density,
        max_nesting: acc.max_nesting,
        max_func_lines: acc.max_func_lines,
        func_count: acc.func_count,
        satd_count: acc.satd_count,
    })
}

pub fn extract_ast_files(repo_path: &Path, rel_paths: &[String]) -> HashMap<String, FileAstSignals> {
    rel_paths
        .par_iter()
        .filter_map(|rel| {
            let full = repo_path.join(rel);
            let bytes = std::fs::read(&full).ok()?;
            let sig = analyze_source_bytes(rel, &bytes)?;
            Some((rel.clone(), sig))
        })
        .collect()
}

/// Lee los blobs exactos en `commit_sha` via un unico `git cat-file --batch`
/// y luego parsea los AST en paralelo con rayon. Cero data leakage en backtests T1 -> T2.
pub fn extract_ast_at_commit(
    repo_path: &Path,
    commit_sha: &str,
    head_to_commit_path: &HashMap<String, String>,
) -> Result<HashMap<String, FileAstSignals>, String> {
    if head_to_commit_path.is_empty() {
        return Ok(HashMap::new());
    }

    let head_paths: Vec<&String> = head_to_commit_path.keys().collect();
    let mut spec_input = String::new();
    for hp in &head_paths {
        if let Some(cp) = head_to_commit_path.get(*hp) {
            spec_input.push_str(commit_sha);
            spec_input.push(':');
            spec_input.push_str(cp);
            spec_input.push('\n');
        }
    }

    let mut child = Command::new("git")
        .arg("-C")
        .arg(repo_path)
        .arg("cat-file")
        .arg("--batch")
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()
        .map_err(|e| format!("no se pudo ejecutar git cat-file: {e}"))?;

    if let Some(mut stdin) = child.stdin.take() {
        stdin
            .write_all(spec_input.as_bytes())
            .map_err(|e| format!("error escribiendo stdin a git cat-file: {e}"))?;
    }

    let output = child
        .wait_with_output()
        .map_err(|e| format!("error esperando git cat-file: {e}"))?;

    if !output.status.success() {
        let stderr = String::from_utf8_lossy(&output.stderr);
        return Err(format!("git cat-file fallo: {stderr}"));
    }

    // Separamos blobs secuencialmente (protocolo binario de cat-file) y despues
    // corremos tree-sitter en paralelo sobre todos los blobs extraidos.
    let data = &output.stdout;
    let mut pos = 0usize;
    let mut blobs: Vec<(String, Vec<u8>)> = Vec::with_capacity(head_paths.len());

    for hp in head_paths {
        if pos >= data.len() {
            break;
        }
        let Some(rel_nl) = data[pos..].iter().position(|&b| b == b'\n') else {
            break;
        };
        let header = String::from_utf8_lossy(&data[pos..pos + rel_nl])
            .trim()
            .to_string();
        pos += rel_nl + 1;

        if header.ends_with(" missing") {
            continue;
        }

        let mut parts = header.split_whitespace();
        let _oid = parts.next();
        let _kind = parts.next();
        let Some(size) = parts.next().and_then(|s| s.parse::<usize>().ok()) else {
            continue;
        };

        if pos + size > data.len() {
            break;
        }
        blobs.push((hp.clone(), data[pos..pos + size].to_vec()));
        pos += size + 1; // salta el '\n' separador de git cat-file
    }

    let parsed = blobs
        .par_iter()
        .filter_map(|(hp, bytes)| analyze_source_bytes(hp, bytes).map(|s| (hp.clone(), s)))
        .collect();

    Ok(parsed)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn python_cognitive_complexity_and_peak_function() {
        let src = br#"
# TODO: limpiar esto despues
def simple(x):
    return x + 1

def tangled(items, flag):
    total = 0
    for x in items:
        if x > 0 and flag or x < -10:
            if x % 2 == 0:
                total += x
            else:
                total -= 1
    return total
"#;
        let sig = analyze_source_bytes("pkg/mod.py", src).expect("deberia parsear .py");
        assert_eq!(sig.language, "python");
        assert_eq!(sig.func_count, 2);
        assert_eq!(sig.satd_count, 1);
        assert_eq!(sig.max_nesting, 3);
        // for (+1, nest=0) + if (+2, nest=1) + bool `and` (+1) + bool switch `or` (+1)
        // + inner if (+3, nest=2) + else (+1) = 9
        assert_eq!(sig.max_func_cognitive, 9);
        assert_eq!(sig.cognitive_complexity, 9);
    }

    #[test]
    fn rust_cognitive_complexity_and_peak_function() {
        let src = br#"
// FIXME: sacar este hack cuando estabilicen el trait
fn clean(a: i32) -> i32 {
    a + 1
}

fn messy(vals: &[i32], ok: bool) -> i32 {
    let mut acc = 0;
    for &v in vals {
        if v > 0 && ok || v == -1 {
            match v {
                1 => acc += 1,
                _ => acc += 2,
            }
        }
    }
    acc
}
"#;
        let sig = analyze_source_bytes("src/lib.rs", src).expect("deberia parsear .rs");
        assert_eq!(sig.language, "rust");
        assert_eq!(sig.func_count, 2);
        assert_eq!(sig.satd_count, 1);
        assert_eq!(sig.max_nesting, 3);
        // for (+1) + if (+2) + && (+1) + || switch (+1) + match (+3) = 8
        assert_eq!(sig.max_func_cognitive, 8);
        assert_eq!(sig.cognitive_complexity, 8);
    }
}
