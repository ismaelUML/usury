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
const TS_CONTRACT_KINDS: &[&str] = &[
    "interface_declaration",
    "type_alias_declaration",
    "ambient_declaration",
    "abstract_class_declaration",
    "method_signature",
    "function_signature",
];

/// Spec parametrizado para la familia JS/TS/TSX: comparten exactamente las mismas
/// reglas de control de flujo y operadores, solo cambia la gramatica y extensiones.
pub struct JsFamilySpec {
    name: &'static str,
    extensions: &'static [&'static str],
    contract_kinds: &'static [&'static str],
    grammar: fn() -> Language,
}

impl LanguageSpec for JsFamilySpec {
    fn name(&self) -> &'static str {
        self.name
    }

    fn extensions(&self) -> &'static [&'static str] {
        self.extensions
    }

    fn language(&self) -> Language {
        (self.grammar)()
    }

    fn function_kinds(&self) -> &'static [&'static str] {
        JS_TS_FUNCTION_KINDS
    }

    fn contract_kinds(&self) -> &'static [&'static str] {
        self.contract_kinds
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
        kind == "binary_expression" && matches!(op_text, Some("&&" | "||" | "??"))
    }

    fn line_comment_prefix(&self) -> &'static str {
        "//"
    }
}

pub const TS_SPEC: JsFamilySpec = JsFamilySpec {
    name: "typescript",
    extensions: &["ts", "mts", "cts"],
    contract_kinds: TS_CONTRACT_KINDS,
    grammar: || tree_sitter_typescript::LANGUAGE_TYPESCRIPT.into(),
};

pub const TSX_SPEC: JsFamilySpec = JsFamilySpec {
    name: "tsx",
    extensions: &["tsx"],
    contract_kinds: TS_CONTRACT_KINDS,
    grammar: || tree_sitter_typescript::LANGUAGE_TSX.into(),
};

pub const JS_SPEC: JsFamilySpec = JsFamilySpec {
    name: "javascript",
    extensions: &["js", "jsx", "mjs", "cjs"],
    contract_kinds: &[],
    grammar: || tree_sitter_javascript::LANGUAGE.into(),
};
