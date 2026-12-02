use tree_sitter::Language;

use crate::ast::LanguageSpec;

pub struct GoSpec;

impl LanguageSpec for GoSpec {
    fn name(&self) -> &'static str {
        "go"
    }

    fn extensions(&self) -> &'static [&'static str] {
        &["go"]
    }

    fn language(&self) -> Language {
        tree_sitter_go::LANGUAGE.into()
    }

    fn function_kinds(&self) -> &'static [&'static str] {
        &["function_declaration", "method_declaration", "func_literal"]
    }

    fn contract_kinds(&self) -> &'static [&'static str] {
        &["interface_type", "struct_type"]
    }

    fn nesting_kinds(&self) -> &'static [&'static str] {
        &[
            "if_statement",
            "for_statement",
            "expression_switch_statement",
            "type_switch_statement",
            "select_statement",
        ]
    }

    fn flat_kinds(&self) -> &'static [&'static str] {
        // En tree-sitter-go el keyword `else` aparece como hijo anonimo directo de `if_statement`
        &["else"]
    }

    fn comment_kinds(&self) -> &'static [&'static str] {
        &["comment"]
    }

    fn is_boolean_op(&self, kind: &str, op_text: Option<&str>) -> bool {
        kind == "binary_expression" && matches!(op_text, Some("&&" | "||"))
    }

    fn line_comment_prefix(&self) -> &'static str {
        "//"
    }
}
