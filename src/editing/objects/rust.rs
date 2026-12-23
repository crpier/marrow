//! Rust function text objects. Parse the current document, including unsaved changes.
use super::{Budget, MAX_BYTES, checked_range, parse, whole_node};
use crate::document::Document;
use std::ops::Range;
use tree_sitter::Node;

fn source(doc: &Document) -> Option<String> {
    (doc.len() <= MAX_BYTES && doc.path()?.extension()? == "rs").then(|| doc.slice(0..doc.len()))
}

pub(super) fn function(doc: &Document, at: usize, around: bool) -> Option<(Range<usize>, bool)> {
    let budget = &Budget::new(doc.len());
    let text = source(doc)?;
    let tree = parse(&text, tree_sitter_rust::LANGUAGE.into(), budget)?;
    let end_line = super::last_search_line(doc, at);
    let end = doc.line_start((end_line + 1).min(doc.line_count()));
    let (node, start) = find(tree.root_node(), at, end, end_line, budget)?;
    if node.has_error() {
        return None;
    }
    let body = node.child_by_field_name("body")?;
    let open = body.child(0)?;
    let close = body.child(body.child_count().checked_sub(1)?)?;
    if open.kind() != "{" || close.kind() != "}" || open.is_missing() || close.is_missing() {
        return None;
    }
    let (range, linewise) = if around {
        whole_node(doc, &text, start..node.end_byte())
    } else {
        let start = open.end_byte();
        let interior = &text[start..close.start_byte()];
        let trimmed = interior.trim_matches(|c: char| c.is_ascii_whitespace());
        let offset = start + interior.len()
            - interior
                .trim_start_matches(|c: char| c.is_ascii_whitespace())
                .len();
        (offset..offset + trimmed.len(), false)
    };
    checked_range(doc, range, linewise, budget)
}

pub(super) fn swap_siblings(
    root: Node<'_>,
    at: usize,
    line: usize,
    function: bool,
    backward: bool,
    budget: &Budget,
) -> Option<(Range<usize>, Range<usize>)> {
    let (current, other) = if function {
        let (node, start) = find(root, at, at, line, budget)?;
        if at < start || at >= node.end_byte() || node.has_error() {
            return None;
        }
        let current_start = swap_start(node, budget)?;
        let mut peer = if backward {
            current_start.prev_named_sibling()?
        } else {
            node.next_named_sibling()?
        };
        // Attributes and doc comments preceding the next function are sibling nodes.
        while !backward && (peer.kind() == "attribute_item" || is_outer_doc(peer)) {
            if budget.exhausted() {
                return None;
            }
            peer = peer.next_named_sibling()?;
        }
        if peer.kind() != "function_item" || peer.has_error() {
            return None;
        }
        (
            current_start.start_byte()..node.end_byte(),
            swap_start(peer, budget)?.start_byte()..peer.end_byte(),
        )
    } else {
        let mut list = root.descendant_for_byte_range(at, at.checked_add(1)?)?;
        while !matches!(list.kind(), "parameters" | "arguments") {
            list = list.parent()?;
        }
        if list.has_error() {
            return None;
        }
        let mut cursor = list.walk();
        let mut attributes = None;
        let mut interleaved_comment = false;
        let mut parts = Vec::new();
        for item in list.children(&mut cursor) {
            if budget.exhausted() {
                return None;
            }
            match item.kind() {
                "attribute_item" => {
                    attributes.get_or_insert(item.start_byte());
                    continue;
                }
                "line_comment" | "block_comment" => {
                    interleaved_comment |= attributes.is_some();
                    continue;
                }
                "_" => {}
                _ if !item.is_named() => continue,
                _ => {}
            }
            parts.push((
                attributes.take().unwrap_or(item.start_byte())..item.end_byte(),
                std::mem::take(&mut interleaved_comment)
                    || matches!(item.kind(), "self_parameter" | "variadic_parameter"),
            ));
        }
        let i = parts.iter().position(|(range, _)| range.contains(&at))?;
        let j = if backward { i.checked_sub(1)? } else { i + 1 };
        let (peer, fixed) = parts.get(j)?;
        if *fixed || parts[i].1 {
            return None;
        }
        (parts[i].0.clone(), peer.clone())
    };
    Some(if backward {
        (other, current)
    } else {
        (current, other)
    })
}

fn swap_start<'tree>(node: Node<'tree>, budget: &Budget) -> Option<Node<'tree>> {
    let decorated = decorated_start(node, budget)?;
    let mut first = node;
    while first != decorated {
        if budget.exhausted() {
            return None;
        }
        let prev = first.prev_named_sibling()?;
        if prev.kind() != "attribute_item" && !is_outer_doc(prev) {
            // Do not drag an ordinary comment, or detach metadata on its
            // other side, just because the item is moving away from the gap.
            return None;
        }
        first = prev;
    }
    Some(first)
}

fn is_outer_doc(node: Node<'_>) -> bool {
    matches!(node.kind(), "line_comment" | "block_comment")
        && node.child_by_field_name("outer").is_some()
}

fn find<'tree>(
    root: Node<'tree>,
    at: usize,
    end: usize,
    end_line: usize,
    budget: &Budget,
) -> Option<(Node<'tree>, usize)> {
    let mut cursor = root.walk();
    let mut containing = None;
    let mut next = None;
    loop {
        if budget.exhausted() {
            return None;
        }
        let node = cursor.node();
        let visit = node.end_byte() > at && node.start_byte() <= end;
        // An attached attribute can start in range even if the `fn` starts just
        // beyond it. Check function siblings before pruning their descendants.
        if node.kind() == "function_item" && node.end_byte() > at {
            let start = decorated_start(node, budget)?;
            if start.start_byte() <= at {
                containing = Some((node, start.start_byte()));
            } else if next.is_none() && start.start_position().row <= end_line {
                next = Some((node, start.start_byte()));
            }
        }
        if containing.is_some_and(|(node, _)| at < node.start_byte())
            || containing.is_none() && next.is_some()
        {
            break;
        }
        if visit && cursor.goto_first_child() {
            continue;
        }
        loop {
            if containing.is_some_and(|(node, _)| node == cursor.node()) {
                return containing;
            }
            if cursor.goto_next_sibling() {
                break;
            }
            if !cursor.goto_parent() {
                return containing.or(next);
            }
        }
    }
    containing.or(next)
}

pub(super) fn decorated_start<'tree>(node: Node<'tree>, budget: &Budget) -> Option<Node<'tree>> {
    let mut first = node;
    let mut sibling = node;
    while let Some(prev) = sibling.prev_named_sibling() {
        if budget.exhausted() {
            return None;
        }
        let comment = matches!(prev.kind(), "line_comment" | "block_comment");
        if prev.kind() == "attribute_item" || comment && prev.child_by_field_name("outer").is_some()
        {
            first = prev;
        } else if !comment || prev.child_by_field_name("inner").is_some() {
            break;
        }
        sibling = prev;
    }
    Some(first)
}
