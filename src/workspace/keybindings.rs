//! Catalog for discovery; commands still go through the modal dispatcher.

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Context {
    File,
    Explorer,
    GitDiff,
    Terminal,
    Picker,
    Search,
    Prompt,
    Keymaps,
    SearchResults,
    LiveGrep,
    Bookmarks,
    Quickfix,
    Registers,
    QuickfixWindow,
    PiQueue,
    Buffers,
    Branches,
    Projects,
    MarkdownHeadings,
    Todos,
    PiCommands,
    PiModels,
    PiThinking,
    PiAgents,
    PiSessions,
    PiDraft,
    PiTranscript,
    PiConversation,
    Explorations,
    ExplorationFiles,
    ExplorationExclude,
}

impl Context {
    pub fn label(self) -> &'static str {
        match self {
            Self::File => "File buffer",
            Self::Explorer => "Project explorer",
            Self::GitDiff => "Git diff",
            Self::Terminal => "Terminal buffer",
            Self::Picker => "Picker",
            Self::Search => "Local search",
            Self::Prompt => "Command prompt",
            Self::Keymaps => "Keymaps",
            Self::SearchResults => "Search results",
            Self::LiveGrep => "Live grep",
            Self::Bookmarks => "Bookmarks",
            Self::Quickfix => "Quickfix",
            Self::Registers => "Registers",
            Self::QuickfixWindow => "Quickfix window",
            Self::PiQueue => "Pi queue",
            Self::Buffers => "Open buffers",
            Self::Branches => "Local branches",
            Self::Projects => "Projects",
            Self::MarkdownHeadings => "Markdown headings",
            Self::Todos => "TODOs",
            Self::PiCommands => "Pi commands",
            Self::PiModels => "Pi models",
            Self::PiAgents => "Pi agents",
            Self::PiThinking => "Pi thinking",
            Self::PiSessions => "Pi sessions",
            Self::PiDraft => "Pi draft",
            Self::PiTranscript => "Pi transcript",
            Self::PiConversation => "Pi conversation",
            Self::Explorations => "Explorations",
            Self::ExplorationFiles => "Exploration files",
            Self::ExplorationExclude => "Exclude from exploration",
        }
    }
}

#[derive(Clone, Copy)]
pub(super) struct Scope {
    pub(super) context: Context,
    pub(super) shell_focus: bool,
    pub(super) file_references: bool,
    pub(super) markdown_outline: bool,
    pub(super) language: Option<&'static str>,
    picker: Option<super::picker::actions::Actions>,
}

impl Scope {
    pub(super) fn new(context: Context) -> Self {
        Self {
            context,
            shell_focus: true,
            file_references: false,
            markdown_outline: false,
            language: None,
            picker: None,
        }
    }

    pub(super) fn for_picker(actions: super::picker::actions::Actions) -> Self {
        Self {
            picker: Some(actions),
            ..Self::new(actions.context())
        }
    }

    fn includes(self, binding: &Keymap) -> bool {
        use Context::*;
        let context = self.context;
        if binding.language == Some("code") {
            return context == File && matches!(self.language, Some("rust" | "python" | "js-ts"));
        }
        if binding.language == Some("html") {
            return context == File && matches!(self.language, Some("html" | "angular"));
        }
        if binding.language.is_some() && binding.language != self.language {
            return false;
        }
        if binding.context == Terminal
            && binding.mode == "t"
            && !self.shell_focus
            && matches!(binding.mapping, "Ctrl-h" | "Ctrl-j" | "Ctrl-k" | "Ctrl-l")
        {
            return false;
        }
        match binding.context {
            File if context == PiTranscript
                && (binding.mode == "i"
                    || matches!(binding.mapping, "[t" | "]t" | "G" | "K" | "Enter")) =>
            {
                false
            }
            File if context == PiDraft
                && (matches!(binding.mapping, "Ctrl-s" | "Ctrl-c" | ":w" | ":wq" | "ZZ")
                    || binding.mapping == "Space Space a" && binding.mode == "v") =>
            {
                false
            }
            File if binding.mode == "n"
                && matches!(binding.mapping, "o" | "O" | ":w" | "Ctrl-s") =>
            {
                matches!(context, File | PiDraft)
            }
            File if matches!(binding.mapping, "gf" | "gF") => self.file_references,
            File if matches!(binding.mapping, "sh" | "]]" | "[[" | "]{1–6}" | "[{1–6}") => {
                self.markdown_outline
            }
            File if matches!(binding.mapping, "j" | "k" | "Down Arrow" | "Up Arrow")
                && binding.mode == "nv" =>
            {
                matches!(context, File | PiDraft | PiTranscript)
            }
            File => matches!(context, File | Explorer | PiDraft | PiTranscript),
            _ => binding.context == context,
        }
    }
}

#[derive(Clone, Copy)]
pub struct Keymap {
    pub context: Context,
    pub mode: &'static str,
    pub mapping: &'static str,
    pub alias: &'static str,
    pub description: &'static str,
    language: Option<&'static str>,
}

impl Keymap {
    pub(super) fn picker(
        context: Context,
        mode: &'static str,
        mapping: &'static str,
        alias: &'static str,
        description: &'static str,
    ) -> Self {
        Self {
            context,
            mode,
            mapping,
            alias,
            description,
            language: None,
        }
    }

    pub(super) fn example(&self) -> String {
        let mode = match self.mode.as_bytes().first() {
            Some(b'i') => "Insert",
            Some(b'v') => "Visual",
            Some(b't') => "Terminal Input",
            _ => "Normal",
        };
        let keys = match self.mapping {
            "d" | "y" | "c" if self.mode == "n" => format!("{}w", self.mapping),
            "d;" => "f: then d;".into(),
            "Space y" if self.mode == "n" => "Space yiw".into(),
            "ys{motion}{pair}" => "ysiw)".into(),
            "yss{pair}" => "yss)".into(),
            "ds" => "ds)".into(),
            "cs" => "cs)]".into(),
            "gs" | "S" => format!("{})", self.mapping),
            "q" if self.alias.is_empty() && self.context != Context::GitDiff => "qa … q".into(),
            "@" => "@a".into(),
            "\"" | "\"a–\"z" => "\"ayy".into(),
            "\"0 / \"- / \"1–\"9" => "\"0p".into(),
            "\"_" => "\"_dd".into(),
            "\"+y" | "\"+d" | "\"+c" => format!("{}w", self.mapping),
            "/" | "?" | "s/" | "s?" => format!("{}TODO Enter", self.mapping),
            "f" | "t" | "F" | "T" | "r" if self.mode != "ov" => format!("{}x", self.mapping),
            ":piname" => ":piname Review Enter".into(),
            ":health" => ":health git Enter".into(),
            ":" => ":messages Enter".into(),
            key if key.starts_with(':') => format!("{key} Enter"),
            key if self.mode.starts_with('o') => format!("y{key}"),
            key => key.replace("{char}", "x").replace("{1–6}", "2"),
        };
        format!("{mode} · {keys}")
    }
}

// Each group shares availability. Explicit aliases keep the canonical key
// separate from the display label and searchable even on its alias's row.
struct Group {
    contexts: &'static [Context],
    mode: &'static str,
    language: Option<&'static str>,
    rows: &'static [(&'static str, &'static str, &'static str)],
}

macro_rules! group {
    ([$($context:ident),+] $mode:literal $(@ $language:literal)?; $($key:literal $(=> $alias:literal)? : $description:literal),+ $(,)?) => {
        Group {
            contexts: &[$(Context::$context),+], mode: $mode,
            language: group!(@language $($language)?),
            rows: &[$(($key, group!(@alias $($alias)?), $description)),+],
        }
    };
    (@alias $alias:literal) => { $alias };
    (@alias) => { "" };
    (@language $language:literal) => { Some($language) };
    (@language) => { None };
}

const GROUPS: &[Group] = &[
    group!([File, Terminal, Picker, Search, Prompt] "nv";
        "h": "Move left", "Left Arrow" => "h": "Move left",
        "l": "Move right", "Right Arrow" => "l": "Move right",
        "w": "Next word", "W": "Next WORD", "b": "Previous word", "B": "Previous WORD",
        "e": "End of word", "E": "End of WORD", "ge": "Previous word end", "gE": "Previous WORD end",
        "0": "Start of line", "Home" => "0": "Start of line", "^": "First nonblank",
        "$": "End of line", "End" => "$": "End of line",
        "f": "Find character forward", "F": "Find character backward",
        "t": "Move before next character", "T": "Move after previous character",
        ";": "Repeat character find", ",": "Reverse character find",
        "v": "Toggle character selection", "V": "Toggle line selection",
        "Ctrl-v": "Toggle block selection", "gv": "Restore last selection",
    ),
    group!([File] "nv";
        "j": "Move down by display row when wrapped", "Down Arrow": "Move down one logical line",
        "k": "Move up by display row when wrapped", "Up Arrow": "Move up one logical line",
    ),
    group!([Explorer, Terminal] "nv";
        "j": "Move down", "Down Arrow" => "j": "Move down",
        "k": "Move up", "Up Arrow" => "k": "Move up",
    ),
    group!([File, Terminal] "nv";
        "gg": "First line", "G": "Last line or counted line", "H": "Top of window",
        "M": "Middle of window", "L": "Bottom of window", "%": "Matching bracket or percentage line",
        "{": "Previous paragraph", "}": "Next paragraph",
        "Ctrl-d": "Half-page down", "Ctrl-u": "Half-page up", "Ctrl-f": "Page down", "Ctrl-b": "Page up",
        "zt": "Scroll caret line to top", "zz": "Center caret line", "zb": "Scroll caret line to bottom",
        "/": "Search forward", "?": "Search backward", "n": "Repeat search", "N": "Reverse search",
        "*": "Find word forward", "#": "Find word backward",
    ),
    group!([File, Terminal, Picker, Search, Prompt] "n";
        "sk": "Find keymaps for this context", "q": "Start or stop macro recording",
        "@": "Play a macro", "@@": "Repeat last macro", "y": "Yank with a motion", "yy": "Yank a line", "Y" => "yy": "Yank a line",
    ),
    group!([File, Terminal, Picker, Search, Prompt] "nv";
        "\"": "Select a text register for the next operation",
        "\"a–\"z": "Use a named register; uppercase appends on write",
        "\"0 / \"- / \"1–\"9": "Use yank, small-delete, or numbered delete history registers",
        "\"_": "Use the black-hole register to discard text",
    ),
    group!([File, Terminal] "nv";
        "\"+y": "Yank to the system clipboard register",
    ),
    group!([File] "nv";
        "\"+d": "Delete and copy to the system clipboard register",
        "\"+c": "Change and copy to the system clipboard register",
    ),
    group!([File, Picker, Search, Prompt] "n";
        "i": "Insert at the caret", "a": "Insert after the caret", "I": "Insert at first nonblank", "A": "Insert at line end",
        "d": "Delete with a motion", "c": "Change with a motion", "dd": "Delete a line", "cc": "Change a line",
        "d;": "Delete through repeated character find",
        "x": "Delete character", "Delete" => "x": "Delete character", "X": "Delete previous character", "r": "Replace a character",
        "D" => "d$": "Delete to line end", "C" => "c$": "Change to line end",
        "p": "Put after the caret", "P": "Put before the caret",
        "u": "Undo", "Ctrl-r": "Redo", ".": "Repeat last change",
    ),
    group!([File, Picker, Search, Prompt] "v";
        "d": "Delete selection", "c": "Change selection", "y": "Yank selection",
        "x" => "d": "Delete selection", "Delete" => "d": "Delete selection", "p": "Replace selection and save displaced text",
        "P": "Replace selection without changing the register", "o": "Swap selection ends",
    ),
    group!([Terminal] "v"; "y": "Yank selection", "o": "Swap selection ends"),
    group!([File] "nv"; ":s": "Substitute on a line; :%s for buffer, Visual :s for selected lines; g all per line, c confirm"),
    group!([File, Terminal] "v"; "//": "Find next Exact match for selection", "Space y": "Copy selection to system clipboard"),
    group!([File] "v"; "Space Space a": "Add selection to the Pi draft without sending"),
    group!([File, Terminal] "ov";
        "iw": "Inner word", "aw": "A word", "iW": "Inner WORD", "aW": "A WORD",
        "is": "Inner identifier part", "as": "An identifier part", "i_": "Inner line", "a_": "A line",
        "n": "Near end of line", "r": "Rest of paragraph",
    ),
    group!([PiDraft, PiTranscript] "n";
        "Space Space /": "Browse Pi actions and resources",
        ":picommands" => "Space Space /": "Browse Pi actions and resources"),
    group!([File, Terminal] "n";
        "Esc": "Clear search highlight or cancel pending keys", "Ctrl-c" => "Esc": "Cancel pending keys",
        ":noh": "Hide search highlights", ":nohlsearch" => ":noh": "Hide search highlights",
        "Ctrl-o": "Older jump", "Ctrl-i": "Newer jump", ":nearback": "Jump to nearby older position",
        "sf": "Find Git files", "sF": "Find filesystem files", "stp": "Find Python files", "stP": "Find Python tests", "stl": "Find Lua files",
        "s Space": "Find open buffers", "so": "Find recent files", "sr": "Resume the last picker", "sp": "Find projects",
        "s/": "Search project for literal text", "s?": "Search project for whole literal words", "sw": "Search project for word under caret", "sl": "Live project regex search", "sW": "Live project whole-word regex search",
        "s\"": "Find and put local registers", ":registers" => "s\"": "Find and put local registers", ":reg" => ":registers": "Find and put local registers",
        "sq": "Open the Quickfix picker", "[q": "Previous quickfix entry", "]q": "Next quickfix entry", "[Q": "First quickfix entry", "]Q": "Last quickfix entry",
        "sto": "Find project TODO tags, including modified buffers", "sgc": "Find changed files", "sgb": "Find local branches",
        "mm": "Add project bookmark", "ma": "Visit bookmark 1", "ms": "Visit bookmark 2", "md": "Visit bookmark 3",
        "mf": "Visit bookmark 4", "mq": "Manage project bookmarks",
        "m{letter}": "Set project mark (lowercase except a s d f g m q)",
        "`{letter}": "Jump to exact project mark", "`0…`9": "Jump to a previous exit (0 newest)",
        "``": "Previous jump position", "`\"": "Last position in file", "`.": "Last change", "`^": "Last insert end",
        "`<": "Last selection start", "`>": "Last selection end", "`[": "Last change or yank start", "`]": "Last change or yank end",
        "Space y": "Copy a motion to the system clipboard", "Space yy": "Copy a line to the system clipboard",
        "Space yf{char}": "Copy through the next occurrence of the character",
        "Space d": "Close buffer", ":bd" => "Space d": "Close buffer", ":bdelete" => ":bd": "Close buffer",
        "Ctrl-w h": "Focus left window", "Ctrl-h" => "Ctrl-w h": "Focus left window",
        "Ctrl-w j": "Focus lower window", "Ctrl-j" => "Ctrl-w j": "Focus lower window",
        "Ctrl-w k": "Focus upper window", "Ctrl-k" => "Ctrl-w k": "Focus upper window",
        "Ctrl-w l": "Focus right window", "Ctrl-l" => "Ctrl-w l": "Focus right window",
        "Ctrl-w s": "Split below", "Ctrl-w v": "Split right", "Ctrl-w w": "Focus next window", "Ctrl-w p": "Focus previous window",
        "Ctrl-w +": "Resize window taller", "Ctrl-w -": "Resize window shorter",
        "Ctrl-w >": "Resize window wider", "Ctrl-w <": "Resize window narrower",
        "Ctrl-w _": "Set window height (with count) or maximize height", "Ctrl-w |": "Set window width (with count) or maximize width",
        ":term": "Open shell buffer", ":terminal" => ":term": "Open shell buffer", "mg": "Open or resume project shell",
        "Ctrl-/": "Toggle bottom shell window", "Ctrl-_" => "Ctrl-/": "Toggle bottom shell window",
        "Space lg": "Open LazyGit in a terminal buffer", ":q": "Close window or quit", ":quit" => ":q": "Close window or quit",
        ":qa": "Quit all windows", ":qa!": "Quit all windows without saving",
        ":usage": "Show local usage totals", ":messages": "Recall recent feedback and errors",
        ":health": "Check external tools or :health TOOL for one", ":": "Open command prompt",
        "Q": "Close window or ask before losing edits", "ZQ": "Close window or quit without saving",
        "]b": "Switch to next buffer", "[b": "Switch to previous buffer", "Ctrl-6": "Switch to this window's alternate buffer",
        ":bn" => "]b": "Switch to next buffer", ":bp" => "[b": "Switch to previous buffer", ":only": "Close other windows",
        "gt": "Switch to next tab (count selects tab)", "gT": "Switch to previous tab",
        "gm": "Switch between Markdown source and reader in one buffer slot", ":render" => "gm": "Toggle live Markdown rendering",
        // These first Pi chords also fit in the capped Space Space prefix hint.
        "Space Space p": "Start Pi or focus its prompt",
        "Space Space i": "Start editing the Pi draft",
        "Space Space C": "Compact the Pi conversation after pending work",
        "Space Space B": "Show where to open older history in Pi Roam",
        "Space Space t": "Cycle collapsed calls, turn summaries, and expanded Pi tools",
        "Space Space T": "Show or hide Pi thinking independently of effort and tools",
        "Space Space f": "Find an exchange in the current Pi transcript",
        "Space Space m": "Choose the model for the attached Pi session",
        "Space Space M": "Cycle the Pi model",
        "Space Space h": "Choose a thinking level supported by the current Pi model",
        "Space Space H": "Cycle the Pi thinking level",
        "Space Space n": "Start a fresh Pi session without sending",
        "Space Space N": "Open :piname to name or rename the attached idle Pi session",
        "Space Space g": "Choose the main agent or a subagent in this session",
        "Space Space b": "Return to the main agent in this session",
        "Space Space s": "Find and attach to a Pi Roam session",
        "Space Space S": "Read a snapshot of the attached Pi session and pending work",
        "Space Space u": "Focus pending Pi messages and compaction",
        "Space Space a": "Abort the active Pi turn",
        "Space Space c": "Detach without stopping Pi Roam",
        ":pihistory" => "Space Space B": "Open older history in Pi Roam; use live to return to the transcript",
        ":pi" => "Space Space p": "Start Pi Roam or focus its prompt; :pi ID attaches to a saved session",
        ":piprompt" => "Space Space i": "Start editing the Pi draft",
        ":piqueue" => "Space Space u": "Focus pending Pi messages and compaction",
        ":pitools" => "Space Space t": "Cycle Pi tool display (Enter toggles a fold)",
        ":pithinkingview" => "Space Space T": "Show or hide Pi thinking text",
        ":pifind" => "Space Space f": "Find an exchange in the current Pi transcript",
        ":pimodel" => "Space Space m": "Choose the model for the attached Pi session",
        ":pimodelnext" => "Space Space M": "Cycle the Pi model",
        ":pithinking" => "Space Space h": "Choose a thinking level supported by the current Pi model",
        ":pithinkingnext" => "Space Space H": "Cycle the Pi thinking level",
        ":pinew" => "Space Space n": "Start a fresh Pi session without sending",
        ":coverage": "Start fresh for this file; :coverage quickfix uses pinned files; :coverage status reports progress",
        ":piagents" => "Space Space g": "Choose the main agent or a subagent in this session",
        ":pimain" => "Space Space b": "Return to the main agent in this session",
        ":pisessions" => "Space Space s": "Find and attach to a Pi Roam session",
        ":pisession" => ":pisessions": "Find and attach to a Pi Roam session",
        ":piname": "Name or rename the attached idle Pi session: :piname NAME",
        ":piabort" => "Space Space a": "Abort the active Pi turn",
        ":piclose" => "Space Space c": "Detach without stopping Pi Roam",
        ":picompact" => "Space Space C": "Compact after pending work; optional instructions follow the command",
        "Space e": "Open or focus explorer at the left edge of this tab", ":exploreleft" => "Space e": "Open or focus explorer on the left",
        "Space E": "Open explorer here, or beside a comparison", ":explore": "Open project explorer in this window",
        ":tabnew": "Open a new layout tab", ":tabedit" => ":tabnew": "Open a file in a new layout tab", ":tabclose": "Close the current tab",
        ":split" => "Ctrl-w s": "Split below", ":vsplit" => "Ctrl-w v": "Split right",
    ),
    group!([File] "n";
        "o": "Open line below in Insert", "O": "Open line above in Insert", "[Space": "Open blank line above", "]Space": "Open blank line below",
        "J": "Join lines", "gJ": "Join lines without adding space", ">>": "Indent line", "<<": "Unindent line",
        "Ctrl-a": "Increase number", "Ctrl-x": "Decrease number",
        ">p": "Indent last change", "<p": "Unindent last change", "gcc": "Toggle line comment", "gco": "Open comment below", "gcO": "Open comment above",
        "gs": "Surround the current word", "ys{motion}{pair}": "Surround the motion or text object target", "yss{pair}": "Surround the current line", "ds": "Delete surround", "cs": "Change surround",
        "gf": "Open file, URL, or rendered link at the caret", "gF": "Open file or link at its referenced line and local column",
        "Ctrl-t": "Return from definition jump", "sd": "Find diagnostics", "[d": "Previous diagnostic", "]d": "Next diagnostic", "g;": "Show diagnostic details",
        "Ctrl-q": "Toggle the tab's quickfix window",
        "[t": "Previous TODO comment", "]t": "Next TODO comment", "[c": "Previous Git hunk", "]c": "Next Git hunk",
        "g/": "Preview or focus Git hunk", "g.": "Stage Git hunk", "g>": "Stage all hunks in saved buffer", "g,": "Revert Git hunk in buffer", "g<": "Revert all unstaged hunks in buffer", "gl": "Blame line in HEAD", "gL": "Show or focus full Git blame",
        ":retrycut": "Resend last clipboard cut", ":putcut": "Put last clipboard cut", ":copyfile": "Export oversized clipboard text to a new file",
        ":renamereview": "Review, save or undo the last multi-file rename",
        ":copy": "Copy to system clipboard", ":paste": "Paste from system clipboard", ":copypath": "Copy file path", ":copylink": "Copy GitHub whole-file link", "y!": "Show process working directory",
        ":compare": "Compare local edits with disk and choose changes", ":recreate": "Recreate a deleted file without replacing an existing one",
        ":w": "Save file", "Ctrl-s" => ":w": "Save file", ":wq": "Save and close window", "ZZ" => ":wq": "Save and close window",
        ":e": "Open or reload file, or refetch web snapshot", ":history": "Browse undo history", "yow": "Toggle soft wrap", "[ow": "Disable soft wrap", "]ow": "Enable soft wrap", "yos": "Toggle spell-check", "[os": "Disable spell-check", "]os": "Enable spell-check", "z=": "Show spelling suggestions", "zg": "Add word to dictionary",
    ),
    group!([File] "v";
        ":copylink": "Copy GitHub link to selected lines",
        "gc": "Toggle line comment", "S": "Surround selection",
        "J": "Join selected lines", "gJ": "Join selected lines without adding space",
        ">": "Indent selected lines", "<": "Unindent selected lines",
        "Ctrl-a": "Increment first number on each selected row", "Ctrl-x": "Decrement first number on each selected row",
        "g Ctrl-a": "Progressive increment on selected rows", "g Ctrl-x": "Progressive decrement on selected rows",
    ),
    group!([File] "ov"; "ih": "Added or modified lines of current Git hunk"),
    group!([File] "nov" @ "code";
        "[m": "Previous function start", "]m": "Next function start", "[M": "Previous function end", "]M": "Next function end",
    ),
    group!([File] "n" @ "code";
        "Sp": "Swap parameter or argument with next", "SP": "Swap parameter or argument with previous",
        "Sf": "Swap function or method with next", "SF": "Swap function or method with previous",
    ),
    group!([File] "n" @ "code";
        "Ctrl-n": "Next same-symbol occurrence in this buffer",
        "Ctrl-p": "Previous same-symbol occurrence in this buffer",
        "gd": "Go to definition", "grr": "Find references", "gri": "Find implementations if supported", "grs": "Find document symbols",
        "K": "Show symbol help", "grn": "Preview symbol rename", "gra": "Show same-buffer quick fixes",
    ),
    group!([File] "n" @ "rust"; "gq": "Format Rust buffer with rustfmt"),
    group!([File] "n" @ "python"; "gq": "Apply safe Ruff fixes, sort imports, and format Python"),
    group!([File] "n" @ "js-ts"; "gq": "Format JavaScript or TypeScript with Prettier"),
    group!([PiDraft] "n";
        ":w" => "Ctrl-s": "Keep the Pi draft in memory without sending",
        "Enter": "Start editing the Pi draft",
        "Space Space z": "Stash the whole draft in a free named register; s\" to recover",
        ":pistash" => "Space Space z": "Stash the whole draft in a free named register",
        "Space Space v": "Paste a PNG or JPEG from the system clipboard into this draft",
        "Space Space o": "Open :piattach to complete a local PNG or JPEG path",
        ":pipaste" => "Space Space v": "Attach a clipboard image without sending",
        ":piattach" => "Space Space o": "Attach a PNG or JPEG; use :piattach PATH or complete a local path",
        "]i": "Next image attachment", "[i": "Previous image attachment",
        "K": "Preview the image or peek at the quotation; K again edits the quote"),
    group!([PiDraft] "niv";
        "Ctrl-s": "Keep the Pi draft in memory without sending",
        "Ctrl-y": "Send if idle, or queue a follow-up",
        "Ctrl-Enter" => "Ctrl-y": "Send or queue a follow-up in supporting terminals",
        "Ctrl-g": "Steer the active Pi turn",
        "Ctrl-c": "Return to the transcript without sending"),
    group!([PiTranscript] "n";
        "[p": "Previous user prompt", "]p": "Next user prompt",
        "[a": "Previous assistant reply", "]a": "Next assistant reply",
        "[t": "Previous visible tool call", "]t": "Next visible tool call",
        "[e": "Previous visible error", "]e": "Next visible error",
        "G": "Return to live activity and follow it; count goes to a line",
        "Enter": "Toggle a fold under the caret or start editing the draft",
        "K": "Inspect available tool output or preview a link destination",
    ),
    group!([File] "n" @ "rendered-markdown";
        "]i": "Next image in rendered Markdown", "[i": "Previous image in rendered Markdown",
        "]v": "Next video in rendered Markdown", "[v": "Previous video in rendered Markdown",
        "Enter": "Pause or resume the video at the caret",
        "K": "Show link destination (repeat to focus)"),
    group!([File] "n";
        "sh": "Find Markdown headings",
        "]]": "Next Markdown heading", "[[": "Previous Markdown heading",
        "]{1–6}": "Next Markdown heading at exact level", "[{1–6}": "Previous Markdown heading at exact level"),
    group!([File] "n" @ "html";
        "gd": "Go to template definition in an Angular workspace", "K": "Show template symbol help in an Angular workspace",
    ),
    group!([File] "n" @ "angular";
        "gq": "Format Angular component template with Prettier",
    ),
    group!([File] "ov" @ "code"; "if": "Inner function", "af": "A function", "ia": "Inner parameter or argument", "aa": "A parameter or argument"),
    group!([File] "ov" @ "python"; "ic": "Inner class", "ac": "A class", "iy": "Inner docstring", "ay": "A docstring"),
    group!([File, Picker, Search] "i"; "Esc": "Return to Normal mode"),
    group!([File, Picker, Search, Prompt] "i";
        "Backspace": "Delete previous character", "Delete": "Delete next character",
        "Ctrl-w": "Delete previous word", "Ctrl-u": "Delete to start of line",
        "Left Arrow": "Move left", "Right Arrow": "Move right", "Home": "Start of line", "Ctrl-a" => "Home": "Start of line", "End": "End of line",
    ),
    group!([File] "i";
        "Ctrl-c" => "Esc": "Return to Normal mode", "Enter": "Insert newline", "Tab": "Advance argument unless a completion was explicitly selected; otherwise accept or indent",
        "Up Arrow": "Move up or select previous completion", "Down Arrow": "Move down or select next completion",
        "Ctrl-p" => "Up Arrow": "Select previous completion", "Ctrl-n" => "Down Arrow": "Select next completion",
        "Ctrl-Space": "Show completion or its documentation", "Ctrl-e": "Dismiss completion or move to line end",
        "Ctrl-d": "Scroll completion documentation down", "Ctrl-u": "Scroll completion documentation up when open", "Ctrl-s": "Save file",
    ),
    group!([Explorer] "n";
        "gf": "Move to the highlighted file",
        "o": "Queue a new file in this directory",
        "O": "Queue a new directory in this directory",
        ":w": "Review pending explorer changes", "Ctrl-s" => ":w": "Review pending explorer changes",
    ),
    group!([File, GitDiff] "n";
        "su": "Create, resume, reset, or delete an exploration",
        "Space xs": "Toggle exploration shading behind line numbers",
        ":coverage show" => "Space xs": "Toggle exploration shading behind line numbers",
        "sU": "Browse exploration files, least explored first",
        "Space xp": "Pause or resume exploration",
        "Space xe": "Exclude a file or directory from the active exploration",
        "Space xr": "Refresh the active exploration",
        "[u": "Go to the previous unexplored region", "]u": "Go to the next unexplored region"),
    group!([File, GitDiff] "n";
        "Space xv": "Mark the current file visited", "Space xu": "Mark the current file unvisited"),
    group!([File] "v";
        "Space xv": "Mark the selected lines visited", "Space xu": "Mark the selected lines unvisited"),
    group!([File, Explorer, GitDiff] "n"; "gA": "Stage all saved changes in the project Git worktree"),
    group!([File, GitDiff] "n";
        ":blame": "Show read-only file blame; press ~ for the first parent",
        ":gitblame" => ":blame": "Show read-only file blame",
        ":Git blame" => ":blame": "Show read-only file blame"),
    group!([File, Explorer, GitDiff] "n";
        ":gitdiff": "Show changes left to stage for the current file", ":gitdiffall": "Show the repository's changed files",
        ":gitdiffall --staged": "Review staged changes (HEAD to index, read-only)",
        "gD" => ":gitdiffall": "Show the repository's changed files"),
    group!([GitDiff] "n";
        "Space e": "Show or focus the changed-file tree", "Space E": "Switch to the project explorer",
        "Ctrl-h": "Focus the changed-file tree", "Ctrl-l": "Focus the comparison",
        "/": "Search tree rows forward", "?": "Search tree rows backward", "n": "Repeat tree search", "N": "Repeat tree search in reverse",
        "j": "Move or scroll down", "k": "Move or scroll up", "Enter": "Expand a directory or compare the selected file",
        "h": "Pan the comparison left", "l": "Pan the comparison right",
        "[c": "Previous Git hunk", "]c": "Next Git hunk",
        "[f": "Previous changed file in the gitdiffall comparison", "]f": "Next changed file in the gitdiffall comparison",
        ":gitdiffrefresh": "Refresh changes without switching files or reloading buffers",
        ":diffbase": "Compare a conflict against Base (read-only)",
        ":diffours": "Compare a conflict against Ours (read-only)",
        ":difftheirs": "Compare a conflict against Theirs (read-only)",
        "q": "Close the Git diff view"),
    group!([Terminal] "n";
        ":hide": "Hide terminal without stopping the job", ":stop": "Stop job and close terminal across tabs",
        ":restart": "Restart exited terminal and replace output",
        "i": "Enter Terminal Input", "a" => "i": "Enter Terminal Input", "I" => "i": "Enter Terminal Input", "A" => "i": "Enter Terminal Input",
    ),
    group!([Terminal] "t";
        "Ctrl-/": "Hide bottom shell; inspect other terminals", "Ctrl-_" => "Ctrl-/": "Hide bottom shell; inspect other terminals",
        "Ctrl-\\ Ctrl-n": "Inspect terminal output without hiding",
        "Ctrl-\\ Ctrl-q": "Quit Den (refuse if files have unsaved changes)",
        "Ctrl-h": "Focus left window", "Ctrl-j": "Focus lower window", "Ctrl-k": "Focus upper window", "Ctrl-l": "Focus right window",
    ),
    group!([File, Terminal, QuickfixWindow] "n"; ":qswap": "Swap this tab's current and previous Quickfix lists",
        ":qolder": "Revisit an older Quickfix list", ":qnewer": "Return to a newer Quickfix list"),
    group!([File, QuickfixWindow] "n";
        "Space Space r": "Pin open Pi Roam review threads in Quickfix",
        ":pireview" => "Space Space r": "Refresh review threads; :pireview all includes resolved threads and drafts",
        ":pithread": "Read the selected review thread and its original quote",
        ":piask": "Prepare a question about this thread in the selected agent’s empty draft",
        ":pireply": "Draft a reply in Roam Changes with :pireply TEXT, without sending",
        ":piresolve": "Resolve the selected review thread in Roam",
        ":pireopen": "Reopen the selected review thread in Roam"),
    group!([QuickfixWindow] "n";
        "j": "Select next entry", "Down Arrow" => "j": "Select next entry",
        "k": "Select previous entry", "Up Arrow" => "k": "Select previous entry",
        "gg": "Go to first entry", "G": "Go to last entry",
        "0": "Go to start of row", "$": "Go to end of row", "w": "Move to next word", "b": "Move to previous word",
        "/": "Search Quickfix text forward", "?": "Search Quickfix text backward", "n": "Repeat search", "N": "Repeat search in reverse",
        "v": "Select text", "V": "Select rows", "Ctrl-v": "Select a block", "yy": "Yank the current row",
        "Enter": "Visit in last editor window", ":": "Open command prompt",
        "dd": "Remove quickfix entry", "Q": "Close quickfix window", "q" => "Q": "Close quickfix window", "Ctrl-q" => "Q": "Close quickfix window",
        "Ctrl-w c" => "q": "Close quickfix window",
        "Ctrl-k": "Return to the editor", "sk": "Show quickfix window keymaps",
    ),
    group!([File, Terminal, QuickfixWindow] "n"; "@:": "Re-run the last submitted colon command"),
    group!([QuickfixWindow] "v"; "y": "Yank the selection"),
    group!([PiQueue] "n";
        "h": "Move left", "l": "Move right", "j": "Next line", "k": "Previous line",
        "gg": "Go to the start of the queue", "G": "Go to the end of the queue",
        "/": "Search pending messages", "?": "Search backward", "n": "Repeat search", "N": "Repeat search in reverse",
        "v": "Select text", "V": "Select lines", "Ctrl-v": "Select a block", "yy": "Yank the current line",
        "dd": "Retract or recover a Den-held message into a delete register; cancel pending compaction",
        "Esc": "Return to the draft", "Ctrl-c" => "Esc": "Return to the draft",
        "q" => "Esc": "Return to the draft", "Ctrl-j" => "Esc": "Return to the draft",
        "Space Space u" => "Esc": "Return to the draft", ":piqueue" => "Space Space u": "Return to the draft",
        ":": "Open command prompt", "sk": "Show Pi queue keymaps"),
    group!([PiQueue] "v"; "y": "Yank the selection"),
    group!([Search, Prompt] "niv"; "Enter": "Accept prompt", "Ctrl-c": "Cancel prompt"),
    group!([Search, Prompt] "n"; "Esc": "Cancel prompt"),
    group!([Search, Prompt] "i"; "Ctrl-e" => "End": "End of query"),
    group!([Search] "niv"; "Ctrl-t": "Cycle Exact, Fuzzy, and Regex", "Ctrl-y": "Toggle case sensitivity"),
    group!([Prompt] "i";
        "Up Arrow": "Preview the command above (wraps)",
        "Down Arrow": "Preview the command below (wraps)",
        "Tab": "Keep the preview or fill a sole completion",
        "Esc": "Restore the draft or leave Insert mode"),
    group!([Search] "i";
        "Up Arrow": "Select the history row above (wraps)",
        "Down Arrow": "Select the history row below (wraps)",
        "Tab": "Copy the selected history row into the input"),
];

fn catalog(scope: Option<Scope>) -> impl Iterator<Item = Keymap> {
    GROUPS
        .iter()
        .flat_map(|group| {
            group.contexts.iter().flat_map(move |&context| {
                group
                    .rows
                    .iter()
                    .map(move |&(mapping, alias, description)| Keymap {
                        context,
                        mode: group.mode,
                        mapping,
                        alias,
                        description,
                        language: group.language,
                    })
            })
        })
        .filter(move |row| scope.is_none_or(|scope| scope.includes(row)))
        .chain(
            scope
                .and_then(|scope| scope.picker)
                .into_iter()
                .flat_map(|actions| actions.keymaps()),
        )
        .chain(
            scope
                .is_none()
                .then(super::picker::actions::catalog)
                .into_iter()
                .flatten(),
        )
}

pub(super) fn continuations(scope: Scope, mode: super::Mode, keys: &str) -> Vec<String> {
    use super::Mode;
    let mode = match mode {
        Mode::Normal => 'n',
        Mode::Visual(_) => 'v',
        _ => return Vec::new(),
    };
    let keys = keys.trim_start_matches(|c: char| c.is_ascii_digit());
    if keys.is_empty() {
        return Vec::new();
    }
    // showcmd spells leader and window prefixes differently from Keymaps.
    let mut prefix = keys.replace("<20>", "Space ").replace("^W", "Ctrl-w ");
    let mut operator = "";
    if mode == 'n' && keys.starts_with(['d', 'c', 'y']) {
        let object = keys[1..].trim_start_matches(|c: char| c.is_ascii_digit());
        if matches!(object, "i" | "a") {
            operator = &keys[..1];
            prefix = object.into();
        }
    }
    let mode = if operator.is_empty() { mode } else { 'o' };
    let mut rows = Vec::new();
    for row in catalog(Some(scope)) {
        let key = row.mapping;
        if !row.mode.contains(mode)
            || !key.starts_with(&prefix)
            || key == prefix
            || key.starts_with("Space ") && !keys.starts_with("<20>")
            || key.starts_with("Ctrl-") && !keys.starts_with("^W")
            || matches!(key, "Delete" | "Down Arrow" | "End" | "Esc" | "Enter")
        {
            continue;
        }
        rows.push(format!("{operator}{key}  {}", row.description));
    }
    rows.dedup();
    if rows.len() > 6 {
        rows.truncate(5);
        rows.push("Esc then sk  Browse all shortcuts".into());
    }
    rows
}

pub(super) fn bindings(scope: Option<Scope>) -> Vec<Keymap> {
    let mut rows: Vec<_> = catalog(scope).collect();
    rows.sort_by_cached_key(|row| {
        (
            "nvoti".find(row.mode.chars().next().unwrap_or(' ')),
            row.mode,
            row.mapping.to_ascii_lowercase(),
            row.mapping,
            row.context.label(),
        )
    });
    rows.dedup_by(|a, b| {
        a.context == b.context
            && a.mode == b.mode
            && a.mapping == b.mapping
            && a.description == b.description
    });
    rows
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn coverage_display_toggle_is_discoverable_in_file_and_diff_keymaps() {
        for context in [Context::File, Context::GitDiff] {
            let rows = bindings(Some(Scope::new(context)));
            assert!(rows.iter().any(|row| row.mode == "n"
                && row.mapping == "Space xs"
                && row.description == "Toggle exploration shading behind line numbers"));
            assert!(rows.iter().any(|row| row.mode == "n"
                && row.mapping == ":coverage show"
                && row.alias == "Space xs"));
        }
    }

    #[test]
    fn code_shortcuts_are_discoverable_only_in_supported_files() {
        for language in [
            Some("rust"),
            Some("python"),
            Some("js-ts"),
            Some("markdown"),
            Some("angular"),
            Some("html"),
            None,
        ] {
            let mut file = Scope::new(Context::File);
            file.language = language;
            let rows = bindings(Some(file));
            let code = matches!(language, Some("rust" | "python" | "js-ts"));
            for key in [
                "Sf", "SF", "Sp", "SP", "grn", "gra", "grs", "[m", "]M", "ia", "aa", "if", "af",
            ] {
                assert_eq!(
                    rows.iter().any(|row| row.mapping == key),
                    code,
                    "{language:?}: {key}"
                );
            }
            for key in ["Ctrl-n", "Ctrl-p"] {
                assert_eq!(
                    rows.iter().any(|row| row.mode == "n" && row.mapping == key),
                    code
                );
            }
            assert_eq!(
                rows.iter().any(|row| row.mapping == "gd"),
                code || matches!(language, Some("angular" | "html"))
            );
            assert_eq!(
                rows.iter().any(|row| row.mapping == "gq"),
                code || language == Some("angular")
            );
            assert!(
                rows.iter()
                    .filter(|row| row.mapping == "grs")
                    .all(|row| row.description == "Find document symbols")
            );
        }
    }

    #[test]
    fn remapped_keys_are_discoverable_only_under_their_current_spellings() {
        let mut file = Scope::new(Context::File);
        file.language = Some("rust");
        let rows = bindings(Some(file));
        for mapping in [
            "su", "sU", "gd", "gD", "gA", "gm", "Space d", "Sp", "SP", "Sf", "SF",
        ] {
            assert!(
                rows.iter()
                    .any(|row| row.mode == "n" && row.mapping == mapping),
                "{mapping}"
            );
        }
        assert!(rows.iter().any(|row| row.mode == "v" && row.mapping == "S"));

        for row in bindings(None) {
            for key in [row.mapping, row.alias] {
                assert!(!key.starts_with("Space p"), "{key}");
                assert!(
                    !matches!(
                        key,
                        "Space gd"
                            | "Space ga"
                            | "Space m"
                            | "Space bd"
                            | "Space xx"
                            | "Space xf"
                            | "Space tsp"
                            | "Space tsP"
                            | "Space tsf"
                            | "Space tsF"
                    ),
                    "{key}"
                );
            }
        }
        let diff = Scope::new(Context::GitDiff);
        let hints = continuations(diff, super::super::Mode::Normal, "g");
        for mapping in ["gD", "gA"] {
            assert!(
                hints
                    .iter()
                    .any(|hint| hint.starts_with(&format!("{mapping}  "))),
                "{hints:?}"
            );
        }
    }

    #[test]
    fn pi_keymaps_describe_the_focused_buffer_without_collisions() {
        let file = bindings(Some(Scope::new(Context::File)));
        assert!(!file.iter().any(|row| matches!(
            row.mapping,
            "Space Space /" | "Space Space o" | "Space Space v" | "Space Space z"
        )));
        let draft = bindings(Some(Scope::new(Context::PiDraft)));
        for (mode, key, description) in [
            ('n', "Enter", "Start editing the Pi draft"),
            ('i', "Enter", "Insert newline"),
            ('i', "Ctrl-s", "Keep the Pi draft in memory without sending"),
            ('n', "Ctrl-s", "Keep the Pi draft in memory without sending"),
            ('i', "Ctrl-g", "Steer the active Pi turn"),
            ('n', "]i", "Next image attachment"),
        ] {
            let rows: Vec<_> = draft
                .iter()
                .filter(|row| row.mode.contains(mode) && row.mapping == key)
                .collect();
            assert_eq!(rows.len(), 1, "{key} in {mode}");
            assert_eq!(rows[0].description, description);
        }
        assert!(
            draft
                .iter()
                .any(|row| row.mapping == "K" && row.description.contains("quote"))
        );
        assert!(
            !draft
                .iter()
                .any(|row| row.mapping == "Space Space a" && row.mode.contains('v'))
        );
        for (command, key) in [
            (":piattach", "Space Space o"),
            (":pipaste", "Space Space v"),
            (":pistash", "Space Space z"),
        ] {
            assert!(
                draft
                    .iter()
                    .any(|row| row.mapping == command && row.alias == key)
            );
            assert!(draft.iter().any(|row| row.mapping == key));
        }

        let mut transcript = Scope::new(Context::PiTranscript);
        transcript.language = Some("rendered-markdown");
        let live = bindings(Some(transcript));
        for key in ["Enter", "K", "G", "]t"] {
            let rows: Vec<_> = live
                .iter()
                .filter(|row| row.mode.contains('n') && row.mapping == key)
                .collect();
            assert_eq!(rows.len(), 1, "{key}");
            assert_eq!(rows[0].context, Context::PiTranscript);
            if key == "Enter" {
                assert_eq!(
                    rows[0].description,
                    "Toggle a fold under the caret or start editing the draft"
                );
            }
        }
        assert!(live.iter().any(|row| row.mapping == "Space Space B"));
    }

    #[test]
    fn delete_through_find_is_discoverable_in_file_keymaps_and_on_the_prefix() {
        let scope = Scope::new(Context::File);
        let row = bindings(Some(scope))
            .into_iter()
            .find(|row| row.mapping == "d;")
            .unwrap();
        assert_eq!(row.example(), "Normal · f: then d;");
        assert!(
            continuations(scope, crate::editing::Mode::Normal, "d")
                .iter()
                .any(|hint| hint.starts_with("d;  "))
        );
    }
}
