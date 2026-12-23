//! Same-buffer LSP references. Syntax only vetoes ambiguous locations; it
//! never supplies a reference or infers identity from spelling.
use super::{Connection, Encoding, Position, Source};
use crate::syntax::CodeSyntax;
use serde::Deserialize;
use serde_json::{Value, json};
use std::{
    io,
    ops::Range,
    path::Path,
    time::{Duration, Instant},
};
use tokio::{sync::oneshot, time::timeout};
use tree_sitter::{Node, ParseOptions, ParseState, Parser};

pub(crate) const MAX_BYTES: usize = 512 * 1024;
const MAX_OCCURRENCES: usize = 4096;

pub(crate) fn supported(path: &Path) -> bool {
    CodeSyntax::for_path(path).is_some()
}

pub(super) fn canceled() -> io::Error {
    io::Error::new(io::ErrorKind::Interrupted, "symbol navigation canceled")
}

pub(super) async fn request(
    connection: &mut Connection,
    method: &str,
    params: Value,
    cancel: &mut oneshot::Receiver<()>,
    wait: Duration,
) -> io::Result<Value> {
    if cancel.try_recv().is_ok() {
        return Err(canceled());
    }
    let write_budget = Duration::from_millis(250);
    // Only the reply wait may be interrupted; writes must finish the frame.
    let id = timeout(write_budget, connection.start_request(method, params)).await??;
    let error = tokio::select! {
        biased;
        _ = cancel => canceled(),
        reply = timeout(wait, connection.reply(id)) => {
            match reply {
                Ok(result) => return result,
                Err(_) => invalid("symbol references timed out"),
            }
        }
    };
    timeout(
        write_budget,
        connection.notify("$/cancelRequest", json!({"id": id})),
    )
    .await??;
    Err(error)
}

#[derive(Deserialize)]
struct LspRange {
    start: Position,
    end: Position,
}

pub(super) fn ring(
    source: &Source,
    uri: &str,
    encoding: Encoding,
    cursor: usize,
    reply: Value,
) -> io::Result<Vec<Range<usize>>> {
    let entries = match &reply {
        Value::Null => return Ok(Vec::new()),
        Value::Array(entries) => entries,
        _ => return Err(invalid("invalid symbol references reply")),
    };
    let deadline = Instant::now() + Duration::from_millis(80);
    let mut ranges = Vec::new();
    for entry in entries {
        if Instant::now() >= deadline {
            return Err(invalid("symbol reference validation timed out"));
        }
        if entry["uri"]
            .as_str()
            .ok_or_else(|| invalid("reference has no URI"))?
            != uri
        {
            continue;
        }
        if ranges.len() >= MAX_OCCURRENCES {
            return Err(invalid("too many same-buffer references"));
        }
        let range = LspRange::deserialize(&entry["range"])
            .map_err(|_| invalid("invalid reference range"))?;
        ranges.push(
            exact_range(source, encoding, range)
                .ok_or_else(|| invalid("reference falls outside the live buffer"))?,
        );
    }
    ranges.sort_unstable_by_key(|range| (range.start, range.end));
    ranges.dedup();
    if ranges.len() < 2 || !ranges.iter().any(|range| range.contains(&cursor)) {
        return Ok(Vec::new());
    }
    if ranges.windows(2).any(|pair| pair[0].end > pair[1].start) {
        return Err(invalid("overlapping symbol references"));
    }

    let language = CodeSyntax::for_path(&source.path)
        .ok_or_else(|| invalid("unsupported occurrence language"))?
        .grammar();
    let text = source.text.to_string();
    let mut parser = Parser::new();
    parser
        .set_language(&language)
        .expect("compatible bundled grammar");
    let mut expired = |_: &ParseState| Instant::now() >= deadline;
    let tree = parser
        .parse_with_options(
            &mut |offset, _| &text.as_bytes()[offset..],
            None,
            Some(ParseOptions::new().progress_callback(&mut expired)),
        )
        .ok_or_else(|| invalid("could not validate symbol reference ranges"))?;
    let root = tree.root_node();
    ranges.retain(|range| single_role_identifier(root, range));
    if ranges.len() < 2 || !ranges.iter().any(|range| range.contains(&cursor)) {
        ranges.clear();
    }
    Ok(ranges)
}

fn exact_range(source: &Source, encoding: Encoding, range: LspRange) -> Option<Range<usize>> {
    let line = range.start.line;
    if line != range.end.line || line >= source.text.line_len() {
        return None;
    }
    let content = source.text.line(line);
    let start = encoding.exact_byte_column(content, range.start.character)?;
    let end = encoding.exact_byte_column(content, range.end.character)?;
    if start >= end || !content.is_grapheme_boundary(start) || !content.is_grapheme_boundary(end) {
        return None;
    }
    let base = source.text.byte_of_line(line);
    Some(base + start..base + end)
}

fn single_role_identifier(root: Node<'_>, range: &Range<usize>) -> bool {
    let Some(node) = root.named_descendant_for_byte_range(range.start, range.end) else {
        return false;
    };
    if node.byte_range() != *range
        || !matches!(
            node.kind(),
            "identifier"
                | "field_identifier"
                | "type_identifier"
                | "self"
                | "property_identifier"
                | "private_property_identifier"
        )
    {
        return false;
    }
    // JS object and destructuring shorthands have their own node kinds,
    // excluded above. Rust shorthand and macro arguments require ancestry.
    let mut ancestor = node.parent();
    while let Some(parent) = ancestor {
        match parent.kind() {
            "shorthand_field_initializer" | "token_tree" | "token_tree_pattern" | "ERROR" => {
                return false;
            }
            // Only land on the local binding in an explicit alias. An
            // unaliased JS specifier names both sides of the module boundary.
            "aliased_import" | "import_specifier"
                if parent.child_by_field_name("alias") != Some(node) =>
            {
                return false;
            }
            "export_specifier"
                if parent.child_by_field_name("alias").is_none()
                    || parent.child_by_field_name("name") != Some(node) =>
            {
                return false;
            }
            "export_statement" if parent.child_by_field_name("source").is_some() => return false,
            // TypeScript parameter properties name both a field and a local.
            "required_parameter" | "optional_parameter"
                if parent.child_by_field_name("pattern") == Some(node) =>
            {
                let mut cursor = parent.walk();
                if parent.children(&mut cursor).any(|child| {
                    matches!(
                        child.kind(),
                        "accessibility_modifier" | "readonly" | "override_modifier"
                    )
                }) {
                    return false;
                }
            }
            _ => {}
        }
        ancestor = parent.parent();
    }
    true
}

fn invalid(message: &'static str) -> io::Error {
    io::Error::new(io::ErrorKind::InvalidInput, message)
}

#[cfg(test)]
mod tests {
    use super::*;

    // Simulate a server reporting selected spans, including ambiguous roles.
    // Exercise every reported origin: a rejected destination must not seed a cycle.
    fn check(file: &str, text: &str, word: &str, reported: &[usize], valid: &[usize]) {
        let source = Source {
            path: file.into(),
            text: text.into(),
            revision: 1,
            dirty: true,
        };
        let uri = "file:///current";
        let spans: Vec<_> = text
            .match_indices(word)
            .map(|(i, _)| i..i + word.len())
            .collect();
        let mut reply = vec![json!({"uri":"file:///other"})];
        for &i in reported.iter().rev() {
            reply.push(json!({"uri":uri,"range":{
                "start":Encoding::Utf16.position(&source.text, spans[i].start),
                "end":Encoding::Utf16.position(&source.text, spans[i].end)
            }}));
        }
        reply.push(reply[1].clone());
        let expected: Vec<_> = valid.iter().map(|&i| spans[i].clone()).collect();
        for &i in reported {
            let result = ring(&source, uri, Encoding::Utf16, spans[i].start, json!(reply)).unwrap();
            if valid.contains(&i) {
                assert_eq!(result, expected, "{file}: origin {i}");
            } else {
                assert!(result.is_empty(), "{file}: origin {i}: {result:?}");
            }
        }
    }

    #[test]
    fn python_occurrences_only_use_exact_reported_identifiers() {
        for file in ["demo.py", "demo.pyi"] {
            check(
                file,
                "from x import data as data\r\nprint('😀', data, database, 'data') # data\r\ndef f(data): return data\r\n",
                "data",
                &[0, 1, 2, 3, 4, 5],
                &[1, 2],
            );
        }
    }

    #[test]
    fn js_occurrences_skip_shorthand_and_module_boundary_ambiguity() {
        for file in ["demo.js", "demo.jsx", "demo.ts", "demo.tsx"] {
            check(
                file,
                "import {value as value} from 'm'; const x = {value}; export {value as value}; f(value); export {value as other} from 'n';",
                "value",
                &[0, 1, 2, 3, 4, 5, 6],
                &[1, 3, 5],
            );
            check(
                file,
                "import {value} from 'm'; export {value}; f(value, value); function g({value}) {}",
                "value",
                &[0, 1, 2, 3, 4],
                &[2, 3],
            );
        }
    }

    #[test]
    fn ts_occurrences_distinguish_properties_and_parameter_properties() {
        check(
            "demo.ts",
            "class Box { constructor(public value: number) {} } const box = {value: 1}; f(box.value);",
            "value",
            &[0, 1, 2],
            &[1, 2],
        );
        check(
            "demo.tsx",
            "type Props = {}; const f = (p: Props) => <b/>;",
            "Props",
            &[0, 1],
            &[0, 1],
        );
    }
}
