use tree_sitter::{Language, Node};

use crate::ast::LanguageSpec;

pub struct PythonSpec;

fn is_stub_statement(node: Node<'_>, source: &[u8]) -> bool {
    match node.kind() {
        "pass_statement" | "ellipsis" | "comment" => true,
        "expression_statement" => {
            let mut cursor = node.walk();
            let children: Vec<Node<'_>> = node
                .named_children(&mut cursor)
                .filter(|c| c.kind() != "comment")
                .collect();
            children.len() == 1
                && matches!(children[0].kind(), "ellipsis" | "string" | "concatenated_string")
        }
        "raise_statement" => node
            .utf8_text(source)
            .map(|t| t.contains("NotImplementedError"))
            .unwrap_or(false),
        _ => false,
    }
}

impl LanguageSpec for PythonSpec {
    fn name(&self) -> &'static str {
        "python"
    }

    fn extensions(&self) -> &'static [&'static str] {
        &["py", "pyi"]
    }

    fn language(&self) -> Language {
        tree_sitter_python::LANGUAGE.into()
    }

    fn function_kinds(&self) -> &'static [&'static str] {
        &["function_definition"]
    }

    fn contract_kinds(&self) -> &'static [&'static str] {
        &["type_alias_statement"]
    }

    fn is_contract_node(&self, node: Node<'_>, source: &[u8]) -> bool {
        if node.kind() == "type_alias_statement" {
            return true;
        }
        if node.kind() == "class_definition"
            && let Some(bases) = node.child_by_field_name("superclasses")
            && let Ok(text) = bases.utf8_text(source)
        {
            return text.contains("Protocol")
                || text.contains("ABC")
                || text.contains("TypedDict")
                || text.contains("NamedTuple");
        }
        if node.kind() == "assignment"
            && let Ok(text) = node.utf8_text(source)
        {
            return text.contains("TypeAlias")
                || text.contains("TypeVar(")
                || text.contains("ParamSpec(")
                || text.contains("Union[")
                || text.contains("Callable[");
        }
        false
    }

    fn is_ignored_guard(&self, node: Node<'_>, source: &[u8]) -> bool {
        if node.kind() == "if_statement"
            && let Some(cond) = node.child_by_field_name("condition")
            && let Ok(text) = cond.utf8_text(source)
        {
            let trimmed = text.trim();
            return trimmed == "TYPE_CHECKING" || trimmed.ends_with(".TYPE_CHECKING");
        }
        false
    }

    fn is_stub_function(&self, node: Node<'_>, source: &[u8]) -> bool {
        let Some(body) = node.child_by_field_name("body") else {
            return false;
        };
        let mut cursor = body.walk();
        let stmts: Vec<Node<'_>> = body
            .named_children(&mut cursor)
            .filter(|c| c.kind() != "comment")
            .collect();
        !stmts.is_empty() && stmts.iter().all(|s| is_stub_statement(*s, source))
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
