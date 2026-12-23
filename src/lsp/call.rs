//! Bounded call templates from server signatures and single-line LSP snippets.
use super::Language;
use crate::editing::CallTemplate;
use unicode_segmentation::UnicodeSegmentation;

/// ty supplies a declaration on the completion; typescript-language-server
/// supplies one on resolve. Accept only simple positional signatures: defaults,
/// overloads, destructuring and nested types stay name-only completions.
pub(super) fn from_signature(
    language: Language,
    name: &str,
    signature: &str,
) -> Option<(String, CallTemplate)> {
    let (function, method, returns) = match language {
        Language::Python => ("def ", "bound method ", " -> "),
        Language::JsTs => ("function ", "(method) ", ": "),
        _ => return None,
    };
    let identifier = |value: &str| {
        let mut chars = value.chars();
        chars.next().is_some_and(|c| c == '_' || c.is_alphabetic())
            && chars.all(|c| c == '_' || c.is_alphanumeric())
    };
    let declaration = if let Some(function_name) = signature.strip_prefix(function) {
        function_name
    } else {
        let (owner, member) = signature.strip_prefix(method)?.split_once('.')?;
        if !identifier(owner) {
            return None;
        }
        member
    };
    let (declared, rest) = declaration.split_once('(')?;
    if declared != name || !identifier(name) {
        return None;
    }
    let (params, result) = rest.split_once(')')?;
    let result = result.strip_prefix(returns)?;
    if result.is_empty() || result.contains(['(', ')']) {
        return None;
    }
    let mut replacement = format!("{name}(");
    let mut arguments = Vec::new();
    if !params.is_empty() {
        for param in params.split(',') {
            let arg = match param.trim().split_once(':') {
                Some((arg, ty)) if ty.trim().split('.').all(identifier) => arg,
                None if language == Language::Python => param.trim(),
                _ => return None,
            };
            if !identifier(arg) || matches!(arg, "self" | "cls" | "this") || arguments.len() == 8 {
                return None;
            }
            if !arguments.is_empty() {
                replacement.push_str(", ");
            }
            let start = replacement.len();
            replacement.push_str(arg);
            arguments.push(start..replacement.len());
        }
    }
    replacement.push(')');
    let call = CallTemplate {
        arguments,
        exit: replacement.len(),
        signature: Some(signature.into()),
    };
    Some((replacement, call))
}

pub(super) fn expand(source: &str, signature: Option<String>) -> Option<(String, CallTemplate)> {
    let mut rest = source;
    let mut replacement = String::new();
    let mut slots = Vec::new();
    let mut exit = None;
    while let Some(ch) = take(&mut rest) {
        if ch == '\\' {
            replacement.push(escaped(&mut rest)?);
        } else if ch == '$' {
            let braced = rest.starts_with('{');
            if braced {
                rest = &rest[1..];
            }
            let digits = rest.bytes().take_while(u8::is_ascii_digit).count();
            let index = rest[..digits].parse::<usize>().ok()?;
            rest = &rest[digits..];
            if index > 8 {
                return None;
            }
            let start = replacement.len();
            if braced {
                if let Some(body) = rest.strip_prefix(':') {
                    rest = body;
                    loop {
                        match take(&mut rest)? {
                            '}' => break,
                            '\\' => replacement.push(escaped(&mut rest)?),
                            '$' | '{' => return None, // No nested placeholders or variables.
                            ch => replacement.push(ch),
                        }
                    }
                } else {
                    rest = rest.strip_prefix('}')?;
                }
            }
            if index == 0 {
                if start != replacement.len() || exit.replace(start).is_some() {
                    return None;
                }
            } else {
                slots.push((index, start..replacement.len()));
                if slots.len() > 8 {
                    return None;
                }
            }
        } else {
            replacement.push(ch);
        }
    }
    let end = replacement
        .trim_end()
        .trim_end_matches(';')
        .trim_end()
        .len();
    let closer = end.checked_sub(1)?;
    let close = char::from(replacement.as_bytes()[closer]);
    let open = match close {
        ')' => '(',
        ']' => '[',
        '}' => '{',
        _ => return None,
    };
    let opening = replacement.find(open)?;
    if opening == 0 {
        return None;
    }
    let boundaries: Vec<_> = replacement
        .grapheme_indices(true)
        .map(|(index, _)| index)
        .chain([replacement.len()])
        .collect();
    let mut previous_end = opening + 1;
    let mut arguments = Vec::with_capacity(slots.len());
    for (expected, (index, slot)) in (1..).zip(slots) {
        if index != expected
            || slot.start < previous_end
            || slot.end > closer
            || boundaries.binary_search(&slot.start).is_err()
            || boundaries.binary_search(&slot.end).is_err()
        {
            return None;
        }
        previous_end = slot.end;
        arguments.push(slot);
    }
    let exit = exit.unwrap_or(replacement.len());
    if exit < previous_end || boundaries.binary_search(&exit).is_err() {
        return None;
    }
    // Calls with arguments leave the delimiter on the final Tab. A no-argument
    // snippet may deliberately put the initial cursor inside the call (print!).
    let exit = if arguments.is_empty() {
        exit
    } else {
        exit.max(end)
    };
    Some((
        replacement,
        CallTemplate {
            arguments,
            exit,
            signature,
        },
    ))
}

fn take(rest: &mut &str) -> Option<char> {
    let ch = rest.chars().next()?;
    *rest = &rest[ch.len_utf8()..];
    Some(ch)
}

fn escaped(rest: &mut &str) -> Option<char> {
    let ch = take(rest)?;
    matches!(ch, '\\' | '$' | '}').then_some(ch)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn simple_declarations_preserve_the_signature_but_only_insert_identifiers() {
        for (language, signature) in [
            (Language::Python, "def join(左: str, 右) -> str"),
            (
                Language::Python,
                "bound method Example.join(左, 右) -> Unknown",
            ),
            (
                Language::JsTs,
                "(method) Example.join(左: string, 右: string): string",
            ),
            (Language::JsTs, "function join(左: any, 右: any): any"),
        ] {
            let (text, call) = from_signature(language, "join", signature).unwrap();
            assert_eq!(text, "join(左, 右)");
            assert_eq!(call.arguments, [5..8, 10..13]);
            assert_eq!(call.exit, text.len());
            assert_eq!(call.signature.as_deref(), Some(signature));
        }
        for signature in [
            "def join(a, b = 3) -> int",
            "def join(*args) -> int",
            "def join(a, *, b) -> int",
            "def join(a: dict[str, int]) -> int",
            "def other(a) -> int",
            "def join(a, b, c, d, e, f, g, h, i) -> int",
            "function join(a?: string): number",
            "function join(...args: any[]): number",
            "function join(a: string): number (+1 overload)",
            "function join({a}: Obj): number",
            "function join(cb: (a: number) => void): void",
        ] {
            for language in [Language::Python, Language::JsTs] {
                assert!(
                    from_signature(language, "join", signature).is_none(),
                    "{signature}"
                );
            }
        }
    }

    #[test]
    fn callable_subset_expands_arguments_and_rejects_ambiguous_snippets() {
        let (text, call) = expand("push(${1:value});$0", None).unwrap();
        assert_eq!(text, "push(value);");
        assert_eq!(call.arguments.len(), 1);
        assert_eq!(call.arguments[0], 5..10);
        assert_eq!(call.exit, 12);
        let (text, call) = expand("join(${1:世界}, ${2:sep})$0", None).unwrap();
        assert_eq!(text, "join(世界, sep)");
        assert_eq!(call.arguments, [5..11, 13..16]);
        assert_eq!(expand("print!($0)", None).unwrap().1.exit, 7);
        for unsupported in [
            "let ${1:name} = $0;",
            "f(${1:a}, $1)",
            "f(${1|a,b|})",
            "f(${1:${2:value}})",
            "f($NAME)",
            "f($2, $1)",
        ] {
            assert!(expand(unsupported, None).is_none(), "{unsupported}");
        }
    }
}
