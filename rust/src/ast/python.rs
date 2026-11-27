use tree_sitter::Language;

use crate::ast::LanguageSpec;

pub struct PythonSpec;

impl LanguageSpec for PythonSpec {
    fn name(&self) -> &'static str {
        "python"
    }

    fn extensions(&self) -> &'static [&'static str] {
        &["py"]
    }

    fn language(&self) -> Language {
        tree_sitter_python::LANGUAGE.into()
    }

    fn function_kinds(&self) -> &'static [&'static str] {
        &["function_definition"]
    }

    fn nesting_kinds(&self) -> &'static [&'static str] {
        &[
            "if_statement",
            "for_statement",
            "while_statement",
            "except_clause",
            "match_statement",
            "conditional_expression",
            "lambda",
        ]
    }

    fn flat_kinds(&self) -> &'static [&'static str] {
        &["elif_clause", "else_clause"]
    }

    fn comment_kinds(&self) -> &'static [&'static str] {
        &["comment"]
    }

    fn is_boolean_op(&self, kind: &str, op_text: Option<&str>) -> bool {
        kind == "boolean_operator" && matches!(op_text, Some("and" | "or"))
    }

    fn line_comment_prefix(&self) -> &'static str {
        "#"
    }
}
