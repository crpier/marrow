//! Tree-sitter definitions, function jumps and comma-separated text objects.
use super::{Budget, MAX_BYTES, ObjectKind, TextObject, checked_range, parse, rust, whole_node};
use crate::{document::Document, syntax::CodeSyntax};
use std::ops::Range;
use tree_sitter::Node;

pub(super) fn parameter(
    doc: &Document,
    at: usize,
    around: bool,
    end_line: usize,
) -> Option<(Range<usize>, bool)> {
    let budget = &Budget::new(doc.len());
    if doc.len() > MAX_BYTES {
        return None;
    }
    let grammar = CodeSyntax::for_path(doc.path()?)?.grammar();
    let text = doc.slice(0..doc.len());
    let tree = parse(&text, grammar, budget)?;
    let mut list = tree
        .root_node()
        .descendant_for_byte_range(at, at.checked_add(1)?)?;
    while !matches!(
        list.kind(),
        "parameters" | "arguments" | "argument_list" | "formal_parameters"
    ) {
        if budget.exhausted() {
            return None;
        }
        if list.kind() == "arrow_function"
            && !list.has_error()
            && let Some(single) = list
                .child_by_field_name("parameter")
                .filter(|p| p.byte_range().contains(&at))
        {
            return checked_range(doc, single.byte_range(), false, budget);
        }
        list = list.parent()?;
    }
    // Python reuses argument_list for class bases, which aren't call arguments.
    if list.has_error() || list.kind() == "argument_list" && list.parent()?.kind() != "call" {
        return None;
    }
    let mut walk = list.walk();
    let mut previous: Option<Range<usize>> = None;
    let mut chosen: Option<Range<usize>> = None;
    let mut attributes = None;
    let mut following = None;
    for child in list.children(&mut walk) {
        if budget.exhausted() {
            return None;
        }
        match child.kind() {
            "attribute_item" => {
                attributes.get_or_insert(child.start_byte());
                continue;
            }
            "line_comment" | "block_comment" | "comment" => continue,
            "keyword_separator" | "positional_separator"
                if chosen.is_none() && child.end_byte() > at =>
            {
                return None;
            }
            "_" => {}
            _ if !child.is_named() => continue,
            _ => {}
        }
        let range = attributes.take().unwrap_or(child.start_byte())..child.end_byte();
        if chosen.is_some() {
            following = Some(range.start);
            break;
        }
        if range.end > at && doc.line_of(range.start) <= end_line {
            chosen = Some(range);
        } else {
            previous = Some(range);
        }
    }
    let mut range = chosen?;
    if around {
        let comma = |text: &str| text.trim_matches(|c: char| c.is_ascii_whitespace()) == ",";
        if let Some(next) = following.filter(|&next| comma(&text[range.end..next])) {
            range.end = next;
        } else {
            let tail = text.get(range.end..list.end_byte().checked_sub(1)?)?;
            if comma(tail) {
                range.end += tail.find(',')? + 1;
            } else if let Some(prev) = previous
                .as_ref()
                .filter(|prev| comma(&text[prev.end..range.start]))
            {
                range.start = prev.end;
            } else if following.is_some() || previous.is_some() {
                // Do not discard a comment in order to reach a separator.
                return None;
            }
        }
    }
    checked_range(doc, range, false, budget)
}

pub(crate) fn function_boundary(
    doc: &Document,
    at: usize,
    backward: bool,
    end: bool,
    count: usize,
) -> Result<usize, &'static str> {
    let syntax = doc
        .path()
        .and_then(CodeSyntax::for_path)
        .ok_or("Rust, Python, JavaScript or TypeScript source required")?;
    let grammar = syntax.grammar();
    let rust = syntax == CodeSyntax::Rust;
    let timeout = if rust {
        "Rust syntax timed out"
    } else {
        "Syntax timed out"
    };
    if doc.len() > MAX_BYTES {
        return Err(if rust {
            "Rust syntax size limit"
        } else {
            "Syntax size limit"
        });
    }
    let budget = &Budget::new(doc.len());
    let text = doc.slice(0..doc.len());
    let tree = parse(&text, grammar, budget).ok_or(timeout)?;
    let snapshot = doc.snapshot();
    let mut targets = Vec::new();
    visit_definitions(
        tree.root_node(),
        ObjectKind::Function,
        &text,
        budget,
        0..=doc.len(),
        |item| {
            if item.body.is_none() {
                return;
            }
            let target = if end {
                doc.previous_grapheme(item.outer.end)
            } else {
                item.outer.start
            };
            if (backward && target < at || !backward && target > at)
                && snapshot.is_grapheme_boundary(target)
            {
                targets.push(target);
            }
        },
    )
    .ok_or(timeout)?;
    targets.sort_unstable();
    targets.dedup();
    let index = if backward {
        targets.len().checked_sub(count)
    } else {
        count.checked_sub(1)
    };
    index
        .and_then(|index| targets.get(index))
        .copied()
        .ok_or(if rust {
            "No Rust function boundary"
        } else {
            "No function boundary"
        })
}

struct Definition<'tree> {
    outer: Range<usize>,
    // Keep an incomplete declaration in the search so an operator on it
    // cannot silently delete the next valid function. Motions skip it.
    body: Option<Node<'tree>>,
}

// Objects need only the containing branch and a short lookahead. Jumps use
// the same definitions over the entire document, sorted by the selected edge.
fn visit_definitions<'tree>(
    root: Node<'tree>,
    kind: ObjectKind,
    text: &str,
    budget: &Budget,
    window: std::ops::RangeInclusive<usize>,
    mut visit: impl FnMut(Definition<'tree>),
) -> Option<()> {
    let mut walk = root.walk();
    loop {
        if budget.exhausted() {
            return None;
        }
        let node = walk.node();
        // A preceding decorator or trailing semicolon can overlap the
        // window even when the function itself doesn't. For a single arrow
        // binding we must also descend through the variable declarator.
        if let Some(item) = definition_at(node, kind, text, budget)
            && item.outer.start <= *window.end()
            && item.outer.end > *window.start()
        {
            visit(item);
        }
        if (node.end_byte() > *window.start() || node.kind() == "variable_declarator")
            && node.start_byte() <= *window.end()
            && walk.goto_first_child()
        {
            continue;
        }
        while !walk.goto_next_sibling() {
            if !walk.goto_parent() {
                return (!budget.exhausted()).then_some(());
            }
        }
    }
}

// Visit the actual function once. Decorators, exports and a lone variable
// binding belong to its outer range, not to additional navigation stops.
fn definition_at<'tree>(
    node: Node<'tree>,
    kind: ObjectKind,
    text: &str,
    budget: &Budget,
) -> Option<Definition<'tree>> {
    if kind == ObjectKind::Class {
        if node.kind() != "class_definition" {
            return None;
        }
    } else if !matches!(
        node.kind(),
        "function_item"
            | "function_definition"
            | "function_declaration"
            | "generator_function_declaration"
            | "generator_function"
            | "method_definition"
            | "function_expression"
            | "arrow_function"
    ) {
        return None;
    }
    let mut outer = node;
    if let Some(binding) = node.parent().filter(|n| n.kind() == "variable_declarator")
        && binding.child_by_field_name("value") == Some(node)
        && let Some(declaration) = binding.parent().filter(|n| {
            matches!(n.kind(), "lexical_declaration" | "variable_declaration")
                && n.named_child_count() == 1
        })
    {
        outer = declaration;
    }
    if let Some(wrapper) = outer
        .parent()
        .filter(|p| matches!(p.kind(), "decorated_definition" | "export_statement"))
    {
        outer = wrapper;
    }
    let body = node
        .child_by_field_name("body")
        .filter(|body| !body.byte_range().is_empty() && !outer.has_error());
    let mut first = outer;
    match node.kind() {
        "function_item" => first = rust::decorated_start(node, budget)?,
        "function_definition" | "class_definition" => (),
        _ => {
            while let Some(prev) = first.prev_named_sibling() {
                if budget.exhausted() {
                    return None;
                }
                if !(prev.kind() == "decorator"
                    || prev.kind() == "comment" && text[prev.byte_range()].starts_with("/**"))
                    || !text[prev.end_byte()..first.start_byte()].trim().is_empty()
                {
                    break;
                }
                if prev.has_error() {
                    return None;
                }
                first = prev;
            }
        }
    }
    Some(Definition {
        outer: first.start_byte()..outer.end_byte(),
        body,
    })
}

pub(super) fn definition(
    doc: &Document,
    at: usize,
    object: TextObject,
    last_line: usize,
) -> Option<(Range<usize>, bool)> {
    let syntax = CodeSyntax::for_path(doc.path()?)?;
    let class = object.kind == ObjectKind::Class;
    if doc.len() > MAX_BYTES || class && syntax != CodeSyntax::Python {
        return None;
    }
    let language = syntax.grammar();
    let budget = &Budget::new(doc.len());
    let text = doc.slice(0..doc.len());
    let tree = parse(&text, language, budget)?;
    let mut containing = None;
    let mut ahead = None;
    visit_definitions(
        tree.root_node(),
        object.kind,
        &text,
        budget,
        at..=doc.line_end(last_line),
        |item| {
            if item.outer.contains(&at) {
                containing = Some(item);
            } else if ahead.is_none() {
                ahead = Some(item);
            }
        },
    )?;
    let item = containing.or(ahead)?;
    let body = item.body?;
    let (range, linewise) = if object.around {
        whole_node(doc, &text, item.outer)
    } else if body.kind() == "statement_block" {
        let start = body.start_byte() + 1;
        let interior = text
            .get(body.byte_range())?
            .strip_prefix('{')?
            .strip_suffix('}')?;
        let offset = start + interior.len() - interior.trim_ascii_start().len();
        (offset..offset + interior.trim_ascii().len(), false)
    } else {
        (body.byte_range(), false)
    };
    checked_range(doc, range, linewise, budget)
}
