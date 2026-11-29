use tree_sitter::Language;

use crate::ast::LanguageSpec;

const JS_TS_FUNCTION_KINDS: &[&str] = &[
    "function_declaration",
    "method_definition",
    "arrow_function",
    "function_expression",
];

const JS_TS_NESTING_KINDS: &[&str] = &[
    "if_statement",
    "for_statement",
    "for_in_statement",
    "while_statement",
    "do_statement",
    "switch_statement",
    "catch_clause",
    "ternary_expression",
];

const JS_TS_FLAT_KINDS: &[&str] = &["else_clause"];
const JS_TS_COMMENT_KINDS: &[&str] = &["comment"];

fn is_js_ts_bool_op(kind: &str, op_text: Option<&str>) -> bool {
    kind == "binary_expression" && matches!(op_text, Some("&&" | "||" | "??"))
}

pub struct TypeScriptSpec;

impl LanguageSpec for TypeScriptSpec {
    fn name(&self) -> &'static str {
        "typescript"
    }

    fn extensions(&self) -> &'static [&'static str] {
        &["ts", "mts", "cts"]
    }

    fn language(&self) -> Language {
        tree_sitter_typescript::LANGUAGE_TYPESCRIPT.into()
    }

    fn function_kinds(&self) -> &'static [&'static str] {
        JS_TS_FUNCTION_KINDS
    }

    fn nesting_kinds(&self) -> &'static [&'static str] {
        JS_TS_NESTING_KINDS
    }

    fn flat_kinds(&self) -> &'static [&'static str] {
        JS_TS_FLAT_KINDS
    }

    fn comment_kinds(&self) -> &'static [&'static str] {
        JS_TS_COMMENT_KINDS
    }

    fn is_boolean_op(&self, kind: &str, op_text: Option<&str>) -> bool {
        is_js_ts_bool_op(kind, op_text)
    }

    fn line_comment_prefix(&self) -> &'static str {
        "//"
    }
}

pub struct TsxSpec;

impl LanguageSpec for TsxSpec {
    fn name(&self) -> &'static str {
        "tsx"
    }

    fn extensions(&self) -> &'static [&'static str] {
        &["tsx"]
    }

    fn language(&self) -> Language {
        tree_sitter_typescript::LANGUAGE_TSX.into()
    }

    fn function_kinds(&self) -> &'static [&'static str] {
        JS_TS_FUNCTION_KINDS
    }

    fn nesting_kinds(&self) -> &'static [&'static str] {
        JS_TS_NESTING_KINDS
    }

    fn flat_kinds(&self) -> &'static [&'static str] {
        JS_TS_FLAT_KINDS
    }

    fn comment_kinds(&self) -> &'static [&'static str] {
        JS_TS_COMMENT_KINDS
    }

    fn is_boolean_op(&self, kind: &str, op_text: Option<&str>) -> bool {
        is_js_ts_bool_op(kind, op_text)
    }

    fn line_comment_prefix(&self) -> &'static str {
        "//"
    }
}

pub struct JavaScriptSpec;

impl LanguageSpec for JavaScriptSpec {
    fn name(&self) -> &'static str {
        "javascript"
    }

    fn extensions(&self) -> &'static [&'static str] {
        &["js", "jsx", "mjs", "cjs"]
    }

    fn language(&self) -> Language {
        tree_sitter_javascript::LANGUAGE.into()
    }

    fn function_kinds(&self) -> &'static [&'static str] {
        JS_TS_FUNCTION_KINDS
    }

    fn nesting_kinds(&self) -> &'static [&'static str] {
        JS_TS_NESTING_KINDS
    }

    fn flat_kinds(&self) -> &'static [&'static str] {
        JS_TS_FLAT_KINDS
    }

    fn comment_kinds(&self) -> &'static [&'static str] {
        JS_TS_COMMENT_KINDS
    }

    fn is_boolean_op(&self, kind: &str, op_text: Option<&str>) -> bool {
        is_js_ts_bool_op(kind, op_text)
    }

    fn line_comment_prefix(&self) -> &'static str {
        "//"
    }
}
