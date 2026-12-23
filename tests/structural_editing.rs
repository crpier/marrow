use den::{
    editing::{Input, Mode},
    workspace::Workspace,
};

fn keys(w: &mut Workspace, sequence: &str) {
    for ch in sequence.chars() {
        let input = match ch {
            '\u{1b}' => Input::Escape,
            '\n' => Input::Enter,
            _ => Input::Char(ch),
        };
        let effect = w.handle(input);
        assert!(
            effect.is_none(),
            "unexpected effect for {ch:?} in {sequence:?}"
        );
    }
}

fn fixture(name: &str, text: &str) -> (tempfile::TempDir, Workspace) {
    let dir = tempfile::tempdir().unwrap();
    let path = dir.path().join(name);
    std::fs::write(&path, text).unwrap();
    let w = Workspace::open(&path).unwrap();
    (dir, w)
}

fn text(w: &Workspace) -> String {
    w.document.snapshot().to_string()
}

#[test]
fn function_jumps_use_counts_unsaved_code_and_the_jumplist() {
    let (_dir, mut w) = fixture(
        "main.rs",
        "fn one() {}\n// fn fake() {}\nfn two() {}\nfn three() {}\n",
    );
    keys(&mut w, "2]m");
    assert_eq!((w.cursor_line(), w.cursor_column()), (3, 0));
    w.handle(Input::Control('o'));
    assert_eq!(w.cursor_line(), 0);
    keys(&mut w, "]M");
    assert_eq!((w.cursor_line(), w.cursor_column()), (0, 10));
    keys(&mut w, "GO");
    w.handle(Input::Paste("fn inserted() {}".into()));
    keys(&mut w, "\u{1b}gg3]m");
    assert_eq!(w.document.line(w.cursor_line()), "fn inserted() {}");
    keys(&mut w, "[M");
    assert_eq!(w.document.line(w.cursor_line()), "fn three() {}");
}

#[test]
fn swap_nested_arguments_and_parameters_keeps_separators_with_undo_and_dot() {
    let source = "fn f(long: i32, short: i64) { call(inner(11, 2), β, 333); }\r\n";
    let (_dir, mut w) = fixture("code.rs", source);
    keys(&mut w, "flSp");
    assert!(text(&w).starts_with("fn f(short: i64, long: i32)"));
    keys(&mut w, "u");
    assert_eq!(text(&w), source);
    keys(&mut w, "0f1Sp");
    assert!(text(&w).contains("call(inner(2, 11), β, 333)"));
    let swapped = text(&w);
    keys(&mut w, "2.");
    assert!(w.message.contains("count does not apply"));
    assert_eq!(text(&w), swapped);
    keys(&mut w, "fβ.");
    assert!(text(&w).ends_with("call(inner(2, 11), 333, β); }\r\n"));
    keys(&mut w, "u");
    assert!(text(&w).contains("β, 333"));
    keys(&mut w, "u");
    assert_eq!(text(&w), source);
}

#[test]
fn function_swaps_take_metadata_but_do_not_cross_non_siblings() {
    let start =
        "/// First.\n#[inline]\nfn a() {}\n\n/// Second.\nfn b() {}\n\nmod other { fn c() {} }";
    let (_dir, mut w) = fixture("code.rs", start);
    keys(&mut w, "3GSf");
    assert_eq!(
        text(&w),
        "/// Second.\nfn b() {}\n\n/// First.\n#[inline]\nfn a() {}\n\nmod other { fn c() {} }"
    );
    keys(&mut w, "SF");
    assert_eq!(text(&w), start);
    keys(&mut w, "6GSf");
    assert_eq!(text(&w), start);
}

#[test]
fn python_objects_use_unsaved_parse_and_include_decorators_on_outer_objects() {
    let source = "@decorate\nclass Test:\n    @classmethod\n    def each(cls):\n        return 1\n\nnext_row()";
    let (_dir, mut w) = fixture("work.py", source);
    keys(&mut w, "5Gvify");
    assert_eq!(w.registers.get(None).unwrap().text(), "return 1");
    keys(&mut w, "5Gdaf");
    assert_eq!(text(&w), "@decorate\nclass Test:\n\nnext_row()");
    keys(&mut w, "u5Gdac");
    assert_eq!(text(&w), "\nnext_row()");
    keys(&mut w, "u5Gvicy");
    assert_eq!(
        w.registers.get(None).unwrap().text(),
        "@classmethod\n    def each(cls):\n        return 1"
    );
    assert_eq!(w.modal.mode(), Mode::Normal);
}

#[test]
fn visual_python_function_selects_whole_lines_when_the_node_ends_in_unicode() {
    for result in ["café", "cafe\u{301}", "café  # 👩‍💻"] {
        for (newline, rest) in [("\n", ""), ("\n", "after()"), ("\r\n", "after()")] {
            let function = format!(
                "def echo(café):{newline}    return {result}{}",
                if rest.is_empty() { "" } else { newline },
            );
            let source = format!("{function}{rest}");
            let (_dir, mut w) = fixture("work.py", &source);
            keys(&mut w, "vaf");
            let selection = w.view.selection.unwrap();
            assert_eq!(w.modal.mode(), Mode::Visual(selection.kind));
            assert_eq!(
                selection.kind,
                den::editing::selection::SelectionKind::Linewise
            );
            assert_eq!(w.cursor_line(), 1);
            assert_eq!(
                w.document
                    .slice(selection.range(&w.document, w.view.cursor)),
                function
            );
            keys(&mut w, "d");
            assert_eq!(text(&w), rest);
            keys(&mut w, "u");
            assert_eq!(text(&w), source);
        }
    }
}

#[test]
fn rust_swap_refuses_counts_and_treats_interleaved_plain_comments_as_a_fence() {
    let source = "fn a() {}\n/// B docs\n// ordinary\nfn b() {}\nfn c() {}\n";
    let (_dir, mut w) = fixture("code.rs", source);
    for keys_to_try in ["gg0Sf", "4G0SF", "4G0Sf", "5G0SF"] {
        keys(&mut w, keys_to_try);
        assert_eq!(text(&w), source);
        assert!(w.message.contains("No adjacent"));
    }
    let params = "fn f(a: i32, b: i32, c: i32) {}";
    let (_dir, mut w) = fixture("params.rs", params);
    keys(&mut w, "fa2Sp");
    assert_eq!(text(&w), params);
    assert!(w.message.contains("no count"));
    keys(&mut w, "Sp");
    assert_ne!(text(&w), params);
}

#[test]
fn rust_swaps_refuse_comments_that_would_move_or_change_owners() {
    for (source, attempts) in [
        ("fn a() {}\nfn b() {} // B docs\n", ["ggSf", "2GSF"]),
        ("fn f(a: u32, b: u32 /* bytes */) {}", ["ggfaSp", "ggfbSP"]),
        (
            "fn f(\n    a: i32,\n    #[allow(unused)]\n    // ordinary\n    b: i32,\n) {}",
            ["2G^Sp", "5G^SP"],
        ),
    ] {
        let (_dir, mut w) = fixture("code.rs", source);
        for attempt in attempts {
            keys(&mut w, attempt);
            assert_eq!(text(&w), source);
            assert!(w.message.contains("No adjacent"));
            assert!(!w.document.is_dirty());
        }
    }
}

#[test]
fn failed_structural_change_discards_attempted_insert_even_if_it_contains_quit_keys() {
    let (_dir, mut w) = fixture("broken.rs", "fn broken() {");
    keys(&mut w, "A!\x1b0cifddQ");
    assert!(w.message.starts_with("Esc: "));
    keys(&mut w, "\x1b");
    assert_eq!(text(&w), "fn broken() {!");
    assert!(!w.should_quit);
    assert_eq!(w.modal.mode(), Mode::Normal);
}

#[test]
fn rust_function_motion_reports_a_size_limit_not_a_missing_boundary() {
    let source = format!("// {}\nfn target() {{}}\n", "x".repeat(512 * 1024));
    let (_dir, mut w) = fixture("large.rs", &source);
    keys(&mut w, "]m");
    assert_eq!(w.view.cursor, 0);
    assert_eq!(w.message, "Rust syntax size limit");
}

#[test]
fn python_docstring_objects_handle_parentheses_and_keep_concatenation_contiguous() {
    let source = "def simple():\n    (\"\"\"abc\"\"\")\n\ndef chain():\n    (\"ab\" \"cd\")\n";
    let (_dir, mut w) = fixture("doc.py", source);
    keys(&mut w, "2Gfayiy");
    assert_eq!(w.registers.get(None).unwrap().text(), "abc");
    keys(&mut w, "5Gfayay");
    assert_eq!(w.registers.get(None).unwrap().text(), "\"ab\" \"cd\"");
    keys(&mut w, "5Gfadiy");
    assert_eq!(text(&w), source);
}

#[test]
fn python_docstrings_exclude_delimiter_lines_but_assigned_strings_are_not_docstrings() {
    let source = "def sample():\r\n    \"\"\"\r\n    text e\u{301}\r\n    \"\"\"\r\n    other = \"\"\"not documentation\"\"\"\r\n";
    let (_dir, mut w) = fixture("work.pyi", source);
    keys(&mut w, "3Gyiy");
    assert_eq!(w.registers.get(None).unwrap().text(), "    text e\u{301}");
    keys(&mut w, "3Gday");
    assert_eq!(
        text(&w),
        "def sample():\r\n    \r\n    other = \"\"\"not documentation\"\"\"\r\n"
    );
    keys(&mut w, "u5Gfnday");
    assert_eq!(text(&w), source);
}

#[test]
fn local_text_objects_preserve_graphemes_indentation_and_newlines() {
    let source = "    alpha_beta_gamma;  \r\n    myHTTPServer;\r\n\r\nnext";
    let (_dir, mut w) = fixture("data.txt", source);
    keys(&mut w, "fbdis");
    assert!(text(&w).starts_with("    alpha__gamma"));
    keys(&mut w, "u0fbdas");
    assert!(text(&w).starts_with("    alpha_gamma"));
    keys(&mut w, "u2GfHdis");
    assert!(text(&w).contains("myServer;"));
    keys(&mut w, "uggdi_");
    assert!(text(&w).starts_with("    \r\n"));
    keys(&mut w, "u0da_");
    assert!(text(&w).starts_with("\r\n"));
    keys(&mut w, "u^dn");
    assert!(text(&w).starts_with("    ;  \r\n"));
    keys(&mut w, "u2Gdr");
    assert_eq!(text(&w), "    alpha_beta_gamma;  \r\n\r\nnext");
    keys(&mut w, "uGdr");
    assert_eq!(
        text(&w),
        "    alpha_beta_gamma;  \r\n    myHTTPServer;\r\n\r\n"
    );
}

#[test]
fn indent_last_change_tracks_a_group_not_the_current_caret() {
    let (_dir, mut w) = fixture("data.txt", "first\nlast");
    keys(&mut w, "iintro\nsecond\n\u{1b}G>p");
    assert_eq!(text(&w), "  intro\n  second\nfirst\nlast");
    keys(&mut w, "G<p");
    assert_eq!(text(&w), "intro\nsecond\nfirst\nlast");
    keys(&mut w, "u");
    assert_eq!(text(&w), "  intro\n  second\nfirst\nlast");
}

#[test]
fn indent_last_change_tracks_unicode_appends_and_undoes_separately() {
    for suffix in ["é", "e\u{301}", "👩‍💻"] {
        for rest in ["", "\nnext", "\r\nnext"] {
            let source = format!("1é{rest}");
            let (_dir, mut w) = fixture("data.txt", &source);
            keys(&mut w, &format!("A{suffix}\x1b>p"));
            assert_eq!(text(&w), format!("  1é{suffix}{rest}"));
            keys(&mut w, "u");
            assert_eq!(text(&w), format!("1é{suffix}{rest}"));
            keys(&mut w, "u");
            assert_eq!(text(&w), source);
        }
    }
}

#[test]
fn indent_last_change_uses_the_deletion_point_when_no_inserted_text_remains() {
    let source = "head\r\nremove 🦀\r\nkeep e\u{301}";
    let (_dir, mut w) = fixture("data.txt", source);
    keys(&mut w, "jddgg>p");
    assert_eq!(text(&w), "head\r\n  keep e\u{301}");
    keys(&mut w, "u");
    assert_eq!(text(&w), "head\r\nkeep e\u{301}");
    keys(&mut w, "u");
    assert_eq!(text(&w), source);
}

#[test]
fn indent_last_change_leaves_the_line_above_a_linewise_put_at_eof_alone() {
    let (_dir, mut w) = fixture("data.txt", "first\r\nlast");
    keys(&mut w, "yyGp>p");
    assert_eq!(text(&w), "first\r\nlast\r\n  first\r\n");
}

#[test]
fn decorated_python_methods_swap_with_their_bodies_and_caret() {
    let first = "    @classmethod\r\n    def first(cls, left, right):\r\n        return left";
    let second = "    @staticmethod\r\n    async def second():\r\n        return 2";
    let source = format!("class C:\r\n{first}\r\n\r\n{second}\r\n");
    let (_dir, mut w) = fixture("methods.py", &source);
    keys(&mut w, "4G$Sf");
    assert_eq!(text(&w), format!("class C:\r\n{second}\r\n\r\n{first}\r\n"));
    assert_eq!(w.cursor_line(), 7);
    assert_eq!(w.cursor_column(), 18);
    keys(&mut w, "SF");
    assert_eq!(text(&w), source);
    keys(&mut w, "2G^Sfu");
    assert_eq!(text(&w), source);
}

#[test]
fn javascript_and_typescript_class_methods_take_docs_and_decorators() {
    for ext in ["js", "jsx", "ts", "tsx"] {
        let first = "  /** First */\n  @logged()\n  async first() { return 1; }";
        let second = "  /** Second */\n  @other\n  second() { return 2; }";
        let source = format!("class C {{\n{first}\n{second}\n}}");
        let (_dir, mut w) = fixture(&format!("methods.{ext}"), &source);
        keys(&mut w, "3G^Sf");
        assert_eq!(
            text(&w),
            format!("class C {{\n{second}\n{first}\n}}"),
            "{ext}: {}",
            w.message
        );
        assert_eq!((w.cursor_line(), w.cursor_column()), (5, 2));
        keys(&mut w, "SF");
        assert_eq!(text(&w), source);
    }
}

#[test]
fn non_rust_swaps_use_live_parameters_and_nested_calls_without_saving() {
    for (ext, head, tail) in [
        ("py", "def f(", "):\n    return call(inner(11, 2), 3)"),
        ("pyi", "def f(", "):\n    return call(inner(11, 2), 3)"),
        ("js", "function f(", ") { return call(inner(11, 2), 3); }"),
        ("jsx", "function F(", ") { return <T x={inner(11, 2)} />; }"),
        ("ts", "function f(", ") { return call(inner(11, 2), 3); }"),
        ("tsx", "function F(", ") { return <T x={inner(11, 2)} />; }"),
    ] {
        let source = format!("{head}left, right, third{tail}");
        let (dir, mut w) = fixture(&format!("file.{ext}"), &source);
        keys(&mut w, "f(laX\x1bSp");
        let once = format!("{head}right, lXeft, third{tail}");
        assert_eq!(text(&w), once, "{ext}: {}", w.message);
        assert_eq!(w.view.cursor, once.find('X').unwrap());
        keys(&mut w, ".");
        assert_eq!(text(&w), format!("{head}right, third, lXeft{tail}"));
        keys(&mut w, "uG0f1Sp");
        assert_eq!(text(&w), once.replace("11, 2", "2, 11"));
        keys(&mut w, "SP");
        assert_eq!(text(&w), once);
        assert_eq!(
            std::fs::read_to_string(dir.path().join(format!("file.{ext}"))).unwrap(),
            source
        );
    }
}

#[test]
fn standalone_functions_move_with_exports_and_preserve_separators() {
    for (name, first, second) in [
        (
            "a.py",
            "@decorate\ndef one():\n    return 1",
            "def two():\n    return 2",
        ),
        (
            "a.ts",
            "export function one(a: number) {}",
            "export async function two() {}",
        ),
        (
            "a.jsx",
            "export function One() {return <p/>}",
            "function Two() {return <b/>}",
        ),
    ] {
        let source = format!("{first}\n\n{second}");
        let (_dir, mut w) = fixture(name, &source);
        keys(&mut w, "Sf");
        assert_eq!(
            text(&w),
            format!("{second}\n\n{first}"),
            "{name}: {}",
            w.message
        );
        keys(&mut w, "u");
        assert_eq!(text(&w), source);
        assert!(!w.document.is_dirty());
    }
}

#[test]
fn swaps_refuse_receivers_separators_mixed_roles_and_ambiguous_neighbors() {
    for (name, source, attempt) in [
        ("a.py", "class C(Base, Other): pass", "fBSp"),
        ("a.py", "def f(self, b): pass", "fsSp"),
        ("a.py", "def f(a, /, b): pass", "faSp"),
        ("a.py", "def f(a, *, b): pass", "fbSP"),
        ("a.py", "def f(a, b=2): pass", "faSp"),
        ("a.py", "f(a, b=2)", "fbSP"),
        ("a.py", "def f(a, b, # b\n    c): pass", "faSp"),
        ("a.py", "def first(): pass\n# doc\ndef second(): pass", "Sf"),
        ("a.ts", "function f(this: T, b: string) {}", "f(lSp"),
        ("a.ts", "function f(a: T, b?: string) {}", "faSp"),
        ("a.js", "function f(a, ...b) {}", "faSp"),
        ("a.js", "function f() {} const g = () => 1", "Sf"),
        (
            "a.js",
            "const f = () => 1\nfunction g() {}\n[1].map(f)",
            "Sf",
        ),
        ("a.ts", "const a = () => 1, b = 2;\nfunction g() {}", "Sf"),
        ("a.js", "f(a, /* note */ b)", "faSp"),
        ("a.ts", "class C { one() {} field = 1; two() {} }", "foSf"),
        (
            "a.ts",
            "class C { one(x: T): T; one(x: any) {} two() {} }",
            "ftSF",
        ),
        ("a.js", "function a() {}\nfunction b() {} // note", "Sf"),
        ("a.tsx", "f(a, b", "faSp"),
        ("a.txt", "function f(a, b) {}", "faSp"),
    ] {
        let (_dir, mut w) = fixture(name, source);
        keys(&mut w, attempt);
        assert_eq!(text(&w), source, "{name}: {attempt}");
        assert!(w.message.contains("No adjacent"), "{source}: {}", w.message);
        assert!(!w.document.is_dirty());
    }
}

#[test]
fn a_method_can_be_swapped_from_the_indent_and_a_named_arrow_from_its_body() {
    let source = "class A:\n    def one(self): pass\n    def two(self): pass";
    let (_dir, mut w) = fixture("a.py", source);
    keys(&mut w, "j0Sf");
    assert_eq!(
        text(&w),
        "class A:\n    def two(self): pass\n    def one(self): pass"
    );
    assert_eq!((w.cursor_line(), w.cursor_column()), (2, 0));
    keys(&mut w, "SF");
    assert_eq!(text(&w), source);
    let one = "export const One = (x: number) => <p>{x}</p>;";
    let two = "export const Two = () => <div/>;";
    let (_dir, mut w) = fixture("a.tsx", &format!("{one}\n{two}"));
    keys(&mut w, "f<lSf");
    assert_eq!(text(&w), format!("{two}\n{one}"));
}

#[test]
fn typed_parameters_and_keyword_arguments_move_as_complete_units() {
    for (name, head, first, second, tail) in [
        ("a.py", "def f(", "x: int = 2", "y = 3", "): pass"),
        ("a.py", "call(", "x=inner(1, 2)", "y=3", ")"),
        (
            "a.ts",
            "function f(",
            "x: string",
            "y: Array<number>",
            ") {}",
        ),
        (
            "a.tsx",
            "const f = (",
            "x?: string",
            "y?: number",
            ") => <div/>;",
        ),
    ] {
        let source = format!("{head}{first},\n    {second},{tail}");
        let (_dir, mut w) = fixture(name, &source);
        keys(&mut w, "fxSp");
        assert_eq!(
            text(&w),
            format!("{head}{second},\n    {first},{tail}"),
            "{name}: {}",
            w.message
        );
        keys(&mut w, "u");
        assert_eq!(text(&w), source);
    }
}

#[test]
fn function_jumps_order_nested_starts_and_ends_on_live_text() {
    for (name, source, inserted) in [
        (
            "work.py",
            "# def fake():\nclass C:\n    @classmethod\n    def run(cls):\n        def nested(): return 1\n        return café",
            "def added(): pass",
        ),
        (
            "work.pyi",
            "# def fake():\nclass C:\n    @classmethod\n    def run(cls):\n        def nested(): ...\n        return café",
            "def added(): ...",
        ),
        (
            "work.js",
            "// function fake() {}\nclass C {\n  /** docs */\n  run() {\n    function nested() {}\n  }\n}",
            "function added() {}",
        ),
        (
            "work.ts",
            "// function fake() {}\nclass C {\n  @check\n  run() {\n    const nested = () => 1;\n  }\n}",
            "export function added() {}",
        ),
    ] {
        let (_dir, mut w) = fixture(name, source);
        keys(&mut w, "2]m");
        assert_eq!(w.cursor_line(), 4, "{name}");
        w.handle(Input::Control('o'));
        assert_eq!(w.cursor_line(), 0);
        keys(&mut w, "]m");
        assert_eq!(w.cursor_line(), 2);
        keys(&mut w, "2]M");
        assert_eq!(w.cursor_line(), 5);
        assert_eq!(
            w.view.cursor,
            w.document.previous_grapheme(w.document.line_end(5))
        );
        keys(&mut w, "[M");
        assert_eq!(w.cursor_line(), 4);
        keys(&mut w, "2[m");
        assert_eq!(w.cursor_line(), 2);
        keys(&mut w, "Go");
        w.handle(Input::Paste(inserted.into()));
        keys(&mut w, "\u{1b}gg3]my]M");
        assert_eq!(w.registers.get(None).unwrap().text(), inserted, "{name}");
    }
}

#[test]
fn js_family_objects_preserve_method_braces_and_take_metadata() {
    for name in ["code.js", "code.jsx", "code.ts", "code.tsx"] {
        let method = "  /** docs */\r\n  @trace\r\n  async run() { return await task(); }\r\n";
        let source = format!("class Job {{\r\n{method}}}\r\n");
        let (_dir, mut w) = fixture(name, &source);
        keys(&mut w, "4G^cif");
        w.handle(Input::Paste("return 3;".into()));
        w.handle(Input::Escape);
        assert_eq!(text(&w), source.replace("await task()", "3"), "{name}");
        keys(&mut w, "u2G^vafd");
        assert_eq!(text(&w), "class Job {\r\n}\r\n", "{name}");
        keys(&mut w, "u");
        assert_eq!(text(&w), source);
    }
}

#[test]
fn jsx_expression_arrows_and_nested_callbacks_have_distinct_objects() {
    for name in ["list.jsx", "list.tsx"] {
        let body = "<ul>{xs.map(x => <li>{x}</li>)}</ul>";
        let source = format!("// before\nexport const List = (xs) => {body};\nnext();");
        let (_dir, mut w) = fixture(name, &source);
        keys(&mut w, "]myif");
        assert_eq!(w.registers.get(None).unwrap().text(), body);
        keys(&mut w, "]myia");
        assert_eq!(w.registers.get(None).unwrap().text(), "x");
        keys(&mut w, "vify");
        assert_eq!(w.registers.get(None).unwrap().text(), "<li>{x}</li>");
        keys(&mut w, "2G$daf");
        assert_eq!(text(&w), "// before\nnext();");
        keys(&mut w, "uggdaf");
        assert_eq!(text(&w), "// before\nnext();");
    }
}

#[test]
fn parameter_objects_take_defaults_nested_calls_and_separators() {
    for (name, signature, param, end) in [
        ("f.py", "def f(a, β: int = 2):", "β: int = 2", "pass"),
        ("f.pyi", "def f(a, β: int = 2):", "β: int = 2", "..."),
        ("f.js", "function f(a, β = 2) {", "β = 2", "}"),
        ("f.jsx", "function f(a, β = 2) {", "β = 2", "}"),
        ("f.ts", "function f(a, β?: number) {", "β?: number", "}"),
        ("f.tsx", "function f(a, β?: number) {", "β?: number", "}"),
    ] {
        let source = format!("{signature}\n    outer(inner(1, 2), 3)\n    {end}");
        let (_dir, mut w) = fixture(name, &source);
        keys(&mut w, "fβviay");
        assert_eq!(w.registers.get(None).unwrap().text(), param, "{name}");
        keys(&mut w, "daa");
        assert_eq!(text(&w), source.replace(&format!(", {param}"), ""));
        keys(&mut w, "u2Gf1daa");
        assert_eq!(text(&w), source.replace("1, 2", "2"));
        keys(&mut w, "u2G0f1d2aa");
        assert_eq!(text(&w), source);
    }
}

#[test]
fn unsafe_or_incomplete_syntax_is_not_an_object() {
    for (name, source, operation) in [
        ("code.py", "class Child(Base, Other): pass", "fBdaa"),
        ("code.py", "def f(a, /, b): pass", "f/dia"),
        ("code.py", "f(1, # note\n  2)", "f1daa"),
        ("code.ts", "f(1, /* note */ 2)", "f1daa"),
        ("code.tsx", "function broken() { return <div>;", "daf"),
        ("code.jsx", "call(1, 2", "f1dia"),
        ("code.py", "def broken():\n", "daf"),
        ("code.ts", "function f() {}", "2daf"),
    ] {
        let (_dir, mut w) = fixture(name, source);
        keys(&mut w, operation);
        assert_eq!(text(&w), source, "{name}: {operation}");
    }
}

#[test]
fn malformed_definitions_block_edits_but_not_navigation_to_valid_siblings() {
    for (name, source) in [
        ("code.py", "# before\ndef broken():\ndef good(): pass"),
        (
            "code.js",
            "// before\nfunction broken() { let x = ; }\nfunction good() {}",
        ),
    ] {
        let (_dir, mut w) = fixture(name, source);
        keys(&mut w, "2Gdaf");
        assert_eq!(text(&w), source, "{name}");
        keys(&mut w, "gg]m");
        assert_eq!(w.cursor_line(), 2, "{name}");
    }
}
