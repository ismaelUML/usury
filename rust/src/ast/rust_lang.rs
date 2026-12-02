use tree_sitter::Language;

use crate::ast::LanguageSpec;

pub struct RustSpec;

impl LanguageSpec for RustSpec {
    fn name(&self) -> &'static str {
        "rust"
    }

    fn extensions(&self) -> &'static [&'static str] {
        &["rs"]
    }

    fn language(&self) -> Language {
        tree_sitter_rust::LANGUAGE.into()
    }

    fn function_kinds(&self) -> &'static [&'static str] {
        &["function_item"]
    }

    fn contract_kinds(&self) -> &'static [&'static str] {
        &[
            "trait_item",
            "type_item",
            "struct_item",
            "enum_item",
            "function_signature_item",
        ]
    }

    fn nesting_kinds(&self) -> &'static [&'static str] {
        &[
            "if_expression",
            "for_expression",
            "while_expression",
            "loop_expression",
            "match_expression",
            "closure_expression",
        ]
    }

    fn flat_kinds(&self) -> &'static [&'static str] {
        &["else_clause"]
    }

    fn comment_kinds(&self) -> &'static [&'static str] {
        &["line_comment", "block_comment"]
    }

    fn is_boolean_op(&self, kind: &str, op_text: Option<&str>) -> bool {
        // En tree-sitter-rust los && y || viven como binary_expression; filtramos por
        // operador para no penalizar sumas ni comparaciones comunes.
        kind == "binary_expression" && matches!(op_text, Some("&&" | "||"))
    }

    fn line_comment_prefix(&self) -> &'static str {
        "//"
    }
}
