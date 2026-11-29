pub mod go_lang;
pub mod python;
pub mod rust_lang;
pub mod typescript;

use std::collections::HashMap;
use std::io::Write;
use std::path::Path;
use std::process::{Command, Stdio};
use std::sync::LazyLock;

use rayon::prelude::*;
use regex::Regex;
use tree_sitter::{Language, Node, Parser};

use crate::ast::go_lang::GoSpec;
use crate::ast::python::PythonSpec;
use crate::ast::rust_lang::RustSpec;
use crate::ast::typescript::{JavaScriptSpec, TsxSpec, TypeScriptSpec};

// Contrato abierto/cerrado para lenguajes: sumar otro lenguaje es implementar este trait
// en un archivo nuevo y agregarlo a `ALL_SPECS`. Tanto el walker como los pathspecs de git
// lo heredan automaticamente.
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
static TS_SPEC: TypeScriptSpec = TypeScriptSpec;
static TSX_SPEC: TsxSpec = TsxSpec;
static JS_SPEC: JavaScriptSpec = JavaScriptSpec;
static GO_SPEC: GoSpec = GoSpec;

static ALL_SPECS: [&'static dyn LanguageSpec; 6] = [
    &PY_SPEC,
    &RS_SPEC,
    &TS_SPEC,
    &TSX_SPEC,
    &JS_SPEC,
    &GO_SPEC,
];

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
    pub worst_func_name: String,
    /// 1-based start line of the worst function (0 if the file has no functions).
    pub worst_func_line: usize,
    pub cog_density: f64,
    pub max_nesting: usize,
    pub max_func_lines: usize,
    pub func_count: usize,
    pub satd_count: usize,
}

pub fn spec_for_path(path: &str) -> Option<&'static dyn LanguageSpec> {
    let ext = Path::new(path).extension()?.to_str()?;
    ALL_SPECS
        .into_iter()
        .find(|spec| spec.extensions().iter().any(|e| e.eq_ignore_ascii_case(ext)))
}

pub fn is_supported_source(path: &str) -> bool {
    spec_for_path(path).is_some()
}

/// Genera los pathspecs (`*.py`, `*.rs`, `*.ts`, `*.go`, ...) desde una sola fuente de verdad
/// para que `git log` y `tree-sitter` nunca queden desincronizados.
pub fn supported_glob_patterns() -> Vec<String> {
    let mut globs = Vec::new();
    for spec in ALL_SPECS {
        for ext in spec.extensions() {
            globs.push(format!("*.{ext}"));
        }
    }
    globs
}

#[derive(Default)]
struct WalkAcc {
    score: usize,
    max_func_cog: usize,
    worst_func_name: String,
    worst_func_line: usize,
    worst_func_len: usize,
    max_nesting: usize,
    max_func_lines: usize,
    func_count: usize,
    satd_count: usize,
}

impl WalkAcc {
    fn maybe_update_worst(&mut self, cog: usize, name: String, line: usize, len: usize) {
        let is_better = cog > self.max_func_cog
            || (cog == self.max_func_cog && len > self.worst_func_len && !name.is_empty());
        if is_better {
            self.max_func_cog = cog;
            self.worst_func_name = name;
            self.worst_func_line = line;
            self.worst_func_len = len;
        }
    }
}

fn node_op_text<'a>(node: Node<'a>, source: &'a [u8]) -> Option<&'a str> {
    let op_node = node.child_by_field_name("operator")?;
    op_node.utf8_text(source).ok()
}

fn extract_function_name(node: Node<'_>, source: &[u8]) -> String {
    if let Some(name_node) = node.child_by_field_name("name") {
        if let Ok(text) = name_node.utf8_text(source) {
            let trimmed = text.trim();
            if !trimmed.is_empty() {
                return trimmed.to_string();
            }
        }
    }
    // En JS/TS muchas funciones son `const handlePay = (...) => {}` o `{ run: () => {} }`.
    // Miramos el padre inmediato para rescatar un nombre util en vez de "<anonymous>".
    if let Some(parent) = node.parent() {
        let parent_name = parent
            .child_by_field_name("name")
            .or_else(|| parent.child_by_field_name("key"))
            .or_else(|| parent.child_by_field_name("left"));
        if let Some(pn) = parent_name {
            if let Ok(text) = pn.utf8_text(source) {
                let trimmed = text.trim();
                if !trimmed.is_empty() && trimmed.len() <= 64 {
                    return trimmed.to_string();
                }
            }
        }
    }
    "<anonymous>".to_string()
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
        let own_len = (node.end_position().row - node.start_position().row) + 1;
        let own_line = node.start_position().row + 1;
        let own_name = extract_function_name(node, source);
        acc.max_func_lines = own_len;

        // Funciones top-level (o metodos en impl/class) arrancan su cuenta interna en 0;
        // funciones anidadas dentro de control-flow heredan el peso del anidamiento.
        let child_nesting = if nesting > 0 { nesting + 1 } else { 0 };
        let mut own_body_cog = 0usize;

        let mut cursor = node.walk();
        for child in node.children(&mut cursor) {
            let child_acc = walk_node(child, source, spec, child_nesting);
            own_body_cog += child_acc.score;
            acc.maybe_update_worst(
                child_acc.max_func_cog,
                child_acc.worst_func_name,
                child_acc.worst_func_line,
                child_acc.worst_func_len,
            );
            acc.max_nesting = acc.max_nesting.max(child_acc.max_nesting);
            acc.max_func_lines = acc.max_func_lines.max(child_acc.max_func_lines);
            acc.func_count += child_acc.func_count;
            acc.satd_count += child_acc.satd_count;
        }
        acc.score = own_body_cog;
        acc.maybe_update_worst(own_body_cog, own_name, own_line, own_len);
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
        acc.maybe_update_worst(
            child_acc.max_func_cog,
            child_acc.worst_func_name,
            child_acc.worst_func_line,
            child_acc.worst_func_len,
        );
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
        worst_func_name: acc.worst_func_name,
        worst_func_line: acc.worst_func_line,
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
        pos += size + 1;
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
    fn python_cognitive_complexity_and_worst_func_location() {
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
        assert_eq!(sig.max_func_cognitive, 9);
        assert_eq!(sig.worst_func_name, "tangled");
        assert_eq!(sig.worst_func_line, 6);
    }

    #[test]
    fn rust_cognitive_complexity_and_worst_func_location() {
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
        assert_eq!(sig.max_func_cognitive, 8);
        assert_eq!(sig.worst_func_name, "messy");
        assert_eq!(sig.worst_func_line, 7);
    }

    #[test]
    fn typescript_arrow_and_function_complexity() {
        let src = br#"
export const processOrder = (items: number[], vip: boolean): number => {
    let sum = 0;
    for (const x of items) {
        if (x > 0 && vip || x > 100) {
            sum += x > 50 ? x * 2 : x;
        }
    }
    return sum;
};
"#;
        let sig = analyze_source_bytes("src/orders.ts", src).expect("deberia parsear .ts");
        assert_eq!(sig.language, "typescript");
        assert_eq!(sig.worst_func_name, "processOrder");
        assert_eq!(sig.worst_func_line, 2);
        // for (+1) + if (+2) + && (+1) + || switch (+1) + ternary (+3) = 8
        assert_eq!(sig.max_func_cognitive, 8);
        assert_eq!(sig.max_nesting, 3);
    }

    #[test]
    fn go_cognitive_complexity_and_worst_func() {
        let src = br#"package billing

func Compute(vals []int, active bool) int {
	total := 0
	for _, v := range vals {
		if v > 0 && active {
			switch v {
			case 1:
				total += 1
			default:
				total += 2
			}
		} else {
			total -= 1
		}
	}
	return total
}
"#;
        let sig = analyze_source_bytes("billing/compute.go", src).expect("deberia parsear .go");
        assert_eq!(sig.language, "go");
        assert_eq!(sig.worst_func_name, "Compute");
        assert_eq!(sig.worst_func_line, 3);
        // for (+1) + if (+2) + && (+1) + switch (+3) + else (+1) = 8
        assert_eq!(sig.max_func_cognitive, 8);
        assert_eq!(sig.max_nesting, 3);
    }

    #[test]
    fn dynamic_glob_patterns_cover_all_registered_languages() {
        let globs = supported_glob_patterns();
        for expected in ["*.py", "*.rs", "*.ts", "*.tsx", "*.js", "*.go"] {
            assert!(globs.iter().any(|g| g == expected), "falta {expected}");
        }
    }
}
