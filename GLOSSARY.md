# Marrow

Shared vocabulary for Marrow's editing and workspace experience.

## Language

**Marrow instance**:
One running editor containing one or more tabs. Its launch directory need not be the project root for every view.

**Tab**:
One view of the work in a Marrow instance, with its own window layout and access to the instance’s document buffers.
_Avoid_: Buffer tab (for a label that just switches items)

**Open item**:
A buffer or persistent tool available to show in a window. An open item need not be displayed in any window.

**Pane**:
A slot in the tiled workspace layout.
_Avoid_: Window (when referring to the layout slot rather than what occupies it)

**Window**:
A place that shows a buffer or a widget. A **tiled window** occupies a pane; a **floating window** sits above the tiled layout.
_Avoid_: Fixed window (a tiled window can still move or resize)

**Widget**:
Interactive content shown in a window, such as a picker, whose primary purpose is something other than navigating or editing a text buffer.
_Avoid_: Panel (for this meaning)

**Picker**:
A widget for choosing from a list of results. File, branch, and keybinding pickers are kinds of pickers.

**Overlay**:
Content drawn above other content. Floating windows are overlays, but an overlay such as a toast does not have to be a window.

**Input owner**:
The part of Marrow currently receiving keystrokes, which can differ from the **Window** showing the active **Buffer**. For example, a **Picker** above a search prompt owns input until dismissed.

**Viewport**:
The visible portion of a buffer in a window. In a soft-wrapped document buffer, the top of the viewport can be a continuation of a logical line.

**Split**:
A division of the layout into two side-by-side or stacked regions. Splitting a window once gives two windows, not two splits.
_Avoid_: Split (when referring to a resulting window)

**Buffer**:
A text target in memory, distinct from any saved file and from the window that shows it.
_Avoid_: File (when referring to in-memory content)

**Rich text**:
Text that can include **annotations** and **image references** alongside ordinary prose.

**Annotation**:
An editable snapshot of selected text with its source information. A collapsed annotation shows a compact label for the snapshot, not a live link to the original text.

**Image reference**:
A place in **rich text** that represents an image. Its compact label and its preview refer to the same image.

**Document buffer**:
A buffer containing a text document. A scratch buffer has no backing file.

**Generated buffer**:
A buffer that exposes text derived from another source for ordinary text navigation, search, and copying. Quickfix derives its rows from the Quickfix list; the displayed text is not the list itself.

**File buffer**:
The single in-memory buffer for a local file in a Marrow session. It can be open in more than one tab without creating another editing copy.

**Web document**:
A read-only document buffer holding a snapshot fetched from an HTTP(S) URL, with no backing file.

### Terminals

**Terminal buffer**:
A buffer that presents one terminal session's live and retained output as read-only text. Distinct terminal buffers have distinct sessions; multiple windows can show the same terminal buffer.
_Avoid_: Terminal panel, terminal window (when referring to the buffer)

**Terminal session**:
The shell or other program and its terminal state, including the screen and scrollback. A session can run without being shown in a window, and its retained output can outlive the program.
_Avoid_: Terminal buffer (when referring to the running job)

**Terminal screen**:
The session's current grid of cells, including their text, colors, and styles. It is distinct from the older rows kept in scrollback and from the window showing the buffer.

**Scrollback**:
Older terminal rows retained after they scroll off the terminal screen.
_Avoid_: Shell history (the shell's record of entered commands)

**Terminal Input mode**:
The mode in which keys go to the program rather than to Marrow's modal commands, except for shortcuts Marrow reserves.
_Avoid_: Insert mode (which edits a document buffer)

**Terminal inspection**:
Using Marrow's ordinary Normal and Visual modes on a terminal buffer. Inspection changes where keys go; it is not a separate mode, buffer, or session.
_Avoid_: Terminal Normal (as a separate mode name), scrollback mode

**Outer terminal**:
The terminal application that hosts Marrow's terminal frontend, such as Ghostty. It is distinct from the embedded emulator that maintains each terminal session's screen and scrollback.

### Pi

**Pi session**:
A Pi Roam session, with a main conversation and possibly subagent conversations. Roam owns the history; Marrow displays one conversation at a time. Switching between the main agent and a subagent does not change sessions.

**Turn**:
A user prompt and Pi’s work on it, including any tool rounds. A **steer** changes the direction of work in progress; a **follow-up** requests work afterward.

**Draft**:
An editable prompt with no scheduled delivery. It may include **annotations** and **image references**.

**Review thread**:
A line comment and its replies in a Pi Roam session’s Changes pane. A **review draft** is stored on Roam for the signed-in person, unlike the local agent **draft**. A Quickfix entry points to the thread; removing the entry does not resolve or delete the thread.

**Stashed draft**:
The contents of a **draft**, including **annotations** and images, set aside in a register for later use in the same Marrow instance, independent of the **Pi session**.

**Queued message**:
A **steer** or **follow-up** awaiting delivery to the agent without further user action. Roam owns submitted messages. Marrow shows pending items; the sender can withdraw a still-queued message in Roam.

### Workspace and editing

**Frontend**:
The terminal or graphical interface through which a person interacts with Marrow.
_Avoid_: Client (which suggests a client–server relationship)

**Project root**:
The directory that defines the scope of project tools such as project search. It can differ from the process working directory and a language server's root.
_Avoid_: Working directory (when referring to project scope)

**Project bookmark**:
A saved file destination within a project. Visiting it resumes the file at its last cursor position.

**Named mark**:
A position in a file, named within a project. It identifies a specific line and column independently of where the cursor was last left.

**Jump**:
A deliberate departure from one document location to another, as distinct from routine cursor movement.

**Jumplist**:
The sequence of buffer locations a window can revisit by going backward and forward through jumps.
_Avoid_: Undo history (which tracks changes rather than navigation)

**Symbol occurrence**:
A location in the current buffer that language tooling identifies as the same symbol as the one at the caret. The validated occurrences form the `Ctrl-n` / `Ctrl-p` cycle and are the only locations eligible for idle occurrence highlighting.
_Avoid_: Text match (which need not refer to the same symbol)

**Symbol breadcrumbs**:
The trail of enclosing code symbols at a **Window**’s caret, from the outermost scope to the innermost. It describes the current location, not the path through files or past jumps.

**Manual highlight**:
A passage a reader marks for attention, optionally with a note, without changing the source. It exists independently of any **Quickfix list**.

**Quickfix list**:
An ordered working list of pinned source locations. An unnamed list belongs to a **Tab**. A named list belongs to the **Marrow instance**, with a separate selection in each tab. A **Picker** or a dedicated **Widget** can show it; the list itself is not a **Buffer**.
_Avoid_: Jumplist (which records where a window has already navigated)

**Editing command**:
An editing action that can be invoked independently of the keybinding or frontend used to request it.
_Avoid_: Keybinding (when referring to the action itself)

**Edit transaction**:
A group of related document changes treated as one undoable edit.
_Avoid_: Command (when referring to the changes produced rather than the action requested)
