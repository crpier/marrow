//! Local sibling swaps. Only the syntax ranges vary by language; the editor
//! owns the transaction, caret, repeat and undo behavior.
use super::{Budget, MAX_BYTES, checked_range, parse, rust};
use crate::{document::Document, syntax::CodeSyntax};
use std::ops::Range;
use tree_sitter::Node;

type Pair = (Range<usize>, Range<usize>);

pub(crate) fn swap_ranges(
    doc: &Document,
    at: usize,
    function: bool,
    backward: bool,
) -> Option<Pair> {
    if doc.len() > MAX_BYTES {
        return None;
    }
    let syntax = CodeSyntax::for_path(doc.path()?)?;
    let budget = Budget::new(doc.len());
    let text = doc.slice(0..doc.len());
    let tree = parse(&text, syntax.grammar(), &budget)?;
    let root = tree.root_node();
    let (first, last) = if syntax == CodeSyntax::Rust {
        rust::swap_siblings(root, at, doc.line_of(at), function, backward, &budget)?
    } else if function {
        declarations(doc, root, at, &text, backward, &budget)?
    } else {
        let leaf = root.descendant_for_byte_range(at, at.checked_add(1)?)?;
        list_items(leaf, &text, backward, &budget)?
    };
    let gap = text.get(first.end..last.start)?.trim();
    if gap != if function { "" } else { "," } {
        return None;
    }
    // Never leave a trailing comment in place for a different item to inherit.
    let tail = text
        .get(last.end..doc.line_end(doc.line_of(last.end)))?
        .trim_start();
    let tail = if function {
        tail
    } else {
        tail.strip_prefix(',').unwrap_or(tail).trim_start()
    };
    if (syntax == CodeSyntax::Python && tail.starts_with('#'))
        || tail.starts_with("//")
        || tail.starts_with("/*")
    {
        return None;
    }
    let first = checked_range(doc, first, false, &budget)?.0;
    let last = checked_range(doc, last, false, &budget)?.0;
    let pair = if backward {
        (last, first)
    } else {
        (first, last)
    };
    pair.0.contains(&at).then_some(pair)
}

fn list_items(mut item: Node<'_>, text: &str, backward: bool, budget: &Budget) -> Option<Pair> {
    let list = loop {
        if budget.exhausted() {
            return None;
        }
        let parent = item.parent()?;
        if matches!(
            parent.kind(),
            "parameters" | "argument_list" | "formal_parameters" | "arguments"
        ) {
            break parent;
        }
        item = parent;
    };
    if list.has_error() || !item.is_named() {
        return None;
    }
    if list.kind() == "argument_list" && list.parent()?.kind() != "call" {
        // Python also uses argument_list for a class's base types.
        return None;
    }
    let (a, b) = if backward {
        (item.prev_named_sibling()?, item)
    } else {
        (item, item.next_named_sibling()?)
    };
    if a.prev_named_sibling()
        .is_some_and(|node| node.kind() == "comment")
    {
        return None;
    }
    // Separators, receivers and rest bindings stay fixed. Do not mix Python
    // positional/keyword arguments, required/default parameters or TS optionals.
    let role = |node: Node<'_>| match (list.kind(), node.kind()) {
        (
            _,
            "comment"
            | "rest_pattern"
            | "positional_separator"
            | "keyword_separator"
            | "list_splat_pattern"
            | "dictionary_splat_pattern"
            | "list_splat"
            | "dictionary_splat",
        ) => None,
        ("parameters", kind) => {
            let name = node
                .child_by_field_name("name")
                .or_else(|| node.named_child(0))
                .unwrap_or(node);
            if matches!(&text[name.byte_range()], "self" | "cls")
                || matches!(
                    name.kind(),
                    "list_splat_pattern" | "dictionary_splat_pattern"
                )
            {
                return None;
            }
            Some(match kind {
                "default_parameter" | "typed_default_parameter" => "default",
                "identifier" | "typed_parameter" => "required",
                _ => return None,
            })
        }
        ("formal_parameters", "required_parameter" | "optional_parameter") => {
            let pattern = node.child_by_field_name("pattern")?;
            if matches!(pattern.kind(), "this" | "rest_pattern") {
                return None;
            }
            Some(node.kind())
        }
        (_, "keyword_argument") => Some("keyword"),
        _ => Some("positional"),
    };
    (role(a)? == role(b)?).then_some((a.byte_range(), b.byte_range()))
}

fn is_function(node: Node<'_>) -> bool {
    match node.kind() {
        "function_definition" | "function_declaration" | "generator_function_declaration" => true,
        "lexical_declaration" => {
            // A single named const owns its arrow; never move unrelated
            // bindings from a compound declaration, or a callback argument.
            node.child(0).is_some_and(|kind| kind.kind() == "const")
                && node.named_child_count() == 1
                && node.named_child(0).is_some_and(|binding| {
                    binding
                        .child_by_field_name("name")
                        .is_some_and(|n| n.kind() == "identifier")
                        && binding
                            .child_by_field_name("value")
                            .is_some_and(|n| n.kind() == "arrow_function")
                })
        }
        "method_definition" => node.parent().is_some_and(|n| n.kind() == "class_body"),
        "decorated_definition" => node
            .child_by_field_name("definition")
            .is_some_and(|n| n.kind() == "function_definition"),
        "export_statement" => node
            .child_by_field_name("declaration")
            .is_some_and(is_function),
        _ => false,
    }
}

fn metadata(node: Node<'_>, text: &str) -> bool {
    node.kind() == "decorator"
        || node.kind() == "comment" && text[node.byte_range()].starts_with("/**")
}

// TypeScript decorators are class-body siblings, while JavaScript and Python
// include them in the method or its decorated_definition wrapper.
fn declaration_start<'a>(mut node: Node<'a>, text: &str, budget: &Budget) -> Option<Node<'a>> {
    if node.has_error() || !is_function(node) {
        return None;
    }
    // Some JS grammars absorb a trailing comment into the statement block.
    // Moving it could turn following code into part of a line comment.
    let end = node.end_byte();
    if node
        .descendant_for_byte_range(end.checked_sub(1)?, end)?
        .kind()
        == "comment"
    {
        return None;
    }
    while let Some(prev) = node.prev_named_sibling() {
        if budget.exhausted() {
            return None;
        }
        if metadata(prev, text) {
            if prev.has_error() || !text[prev.end_byte()..node.start_byte()].trim().is_empty() {
                return None;
            }
            node = prev;
        } else {
            // Do not separate implementations from overload signatures, or
            // guess whether an ordinary comment belongs to this declaration.
            let declaration = prev.child_by_field_name("declaration").unwrap_or(prev);
            if matches!(
                declaration.kind(),
                "comment" | "function_signature" | "method_signature"
            ) {
                return None;
            }
            break;
        }
    }
    Some(node)
}

fn skip_metadata<'a>(mut node: Node<'a>, text: &str, budget: &Budget) -> Option<Node<'a>> {
    while metadata(node, text) {
        if budget.exhausted() {
            return None;
        }
        node = node.next_named_sibling()?;
    }
    Some(node)
}

fn declaration_at<'a>(mut node: Node<'a>, text: &str, budget: &Budget) -> Option<Node<'a>> {
    loop {
        if budget.exhausted() {
            return None;
        }
        if node.kind() == "arrow_function" {
            let binding = node.parent()?;
            if binding.kind() != "variable_declarator"
                || binding.child_by_field_name("value")? != node
            {
                return None;
            }
            node = binding.parent()?;
            if !is_function(node) {
                return None;
            }
        }
        if metadata(node, text)
            && matches!(
                node.parent()?.kind(),
                "class_body" | "program" | "statement_block"
            )
        {
            return skip_metadata(node, text, budget);
        }
        if is_function(node) {
            if let Some(parent) = node
                .parent()
                .filter(|n| matches!(n.kind(), "decorated_definition" | "export_statement"))
            {
                node = parent;
            }
            return Some(node);
        }
        if matches!(
            node.kind(),
            "function_expression" | "class_definition" | "class_declaration" | "method_definition"
        ) {
            return None;
        }
        node = node.parent()?;
    }
}

fn declarations(
    doc: &Document,
    root: Node<'_>,
    at: usize,
    text: &str,
    backward: bool,
    budget: &Budget,
) -> Option<Pair> {
    // From indentation, resolve the method rather than its class.
    let line = text.get(at..doc.line_end(doc.line_of(at)))?;
    let target = at + line.len() - line.trim_start_matches([' ', '\t']).len();
    let leaf = root.descendant_for_byte_range(target, target.checked_add(1)?)?;
    let node = declaration_at(leaf, text, budget)?;
    let start = declaration_start(node, text, budget)?;
    let peer = if backward {
        start.prev_named_sibling()?
    } else {
        skip_metadata(node.next_named_sibling()?, text, budget)?
    };
    let peer_start = declaration_start(peer, text, budget)?;
    let (first, a, second, b) = if backward {
        (peer_start, peer, start, node)
    } else {
        (start, node, peer_start, peer)
    };
    // A semicolonless arrow at the new boundary could consume a following
    // expression through automatic semicolon insertion.
    let unclosed_arrow = |item: Node<'_>| {
        let inner = item.child_by_field_name("declaration").unwrap_or(item);
        inner.kind() == "lexical_declaration" && !text[item.byte_range()].ends_with(';')
    };
    if (unclosed_arrow(a)
        && b.next_named_sibling()
            .is_some_and(|next| !is_function(next)))
        || (unclosed_arrow(b) && a.end_position().row == second.start_position().row)
    {
        return None;
    }
    let mut left = first.start_byte()..a.end_byte();
    let mut right = second.start_byte()..b.end_byte();
    if at < start.start_byte() {
        let indent = |start| doc.line_start(doc.line_of(start));
        let prefix = &text[indent(left.start)..left.start];
        if !prefix.trim().is_empty() || prefix != &text[indent(right.start)..right.start] {
            return None;
        }
        left.start = indent(left.start);
        right.start = indent(right.start);
    }
    Some((left, right))
}
