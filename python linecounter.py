#!/usr/bin/env python3
from pathlib import Path
from datetime import datetime
import sqlite3
import tkinter as tk
from tkinter import ttk
import ast  # <-- for Python function parsing
import os
import re

DB_NAME = "line_history.db"

# ------------------ data collection (lines) ------------------ #

def count_lines_in_file(path: Path) -> tuple[int, int]:
    """Return (total_lines, non_empty_lines) for a given file."""
    total = 0
    non_empty = 0

    with path.open("r", encoding="utf-8", errors="ignore") as f:
        for line in f:
            total += 1
            if line.strip():
                non_empty += 1

    return total, non_empty


SUPPORTED_EXTENSIONS = {
    ".py", ".c", ".h", ".cpp", ".hpp",
    ".html", ".css", ".js",  # add whatever you want here
}
# folders we don't want to walk into (too big / irrelevant) (i dont think this does anything useful)
SKIP_DIRS = {
    ".git",
    ".venv",
    "venv",
    "env",
    "node_modules",
    "__pycache__",
    ".mypy_cache",
    ".pytest_cache",
}

def discover_candidate_files(root_dir: Path, script_path: Path) -> list[str]:
    """
    Walk root_dir recursively and return a list of *relative* paths (POSIX-style)
    for all files with supported extensions, excluding this script and the DB.
    """
    candidates: list[str] = []
    script_real = script_path.resolve()
    db_path = script_path.parent / DB_NAME

    for dirpath, dirnames, filenames in os.walk(root_dir):
        # prevent os.walk from descending into big/irrelevant dirs
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]

        dirpath_p = Path(dirpath)
        for fname in filenames:
            full = dirpath_p / fname
            if not full.is_file():
                continue
            if full.suffix not in SUPPORTED_EXTENSIONS:
                continue
            # never select our own script or the DB
            if full.samefile(script_real):
                continue
            if full.samefile(db_path):
                continue

            rel = full.relative_to(root_dir).as_posix()
            candidates.append(rel)

    candidates.sort()
    return candidates

def load_selected_paths(db_path: Path, candidate_paths: list[str]) -> set[str]:
    """
    Load selection from the DB.

    For each candidate path:
      - if we already have a row in file_selection, use its value
      - if there's no row yet, default to selected=1 and insert it

    Returns the set of selected relative paths.
    """
    selected: set[str] = set()

    with sqlite3.connect(db_path) as conn:
        cur = conn.cursor()
        # make sure the table exists
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS file_selection (
                rel_path TEXT PRIMARY KEY,
                selected INTEGER NOT NULL
            );
            """
        )
        cur.execute("SELECT rel_path, selected FROM file_selection")
        rows = cur.fetchall()
        existing = {rel: bool(sel) for (rel, sel) in rows}

        for rel in candidate_paths:
            if rel in existing:
                if existing[rel]:
                    selected.add(rel)
            else:
                # new file -> default selected
                selected.add(rel)
                cur.execute(
                    "INSERT INTO file_selection (rel_path, selected) VALUES (?, ?)",
                    (rel, 1),
                )

        # Optionally drop rows for files that no longer exist
        # (not strictly required, but keeps the table tidy)
        for rel in list(existing.keys()):
            if rel not in candidate_paths:
                cur.execute(
                    "DELETE FROM file_selection WHERE rel_path = ?",
                    (rel,),
                )

        conn.commit()

    return selected


def save_selected_paths(
    db_path: Path,
    selected: set[str],
    candidate_paths: list[str],
) -> None:
    """
    Persist selection to the DB: all candidate_paths get a row,
    selected=1 if in `selected`, else 0.
    """
    with sqlite3.connect(db_path) as conn:
        cur = conn.cursor()
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS file_selection (
                rel_path TEXT PRIMARY KEY,
                selected INTEGER NOT NULL
            );
            """
        )

        for rel in candidate_paths:
            cur.execute(
                """
                INSERT OR REPLACE INTO file_selection (rel_path, selected)
                VALUES (?, ?)
                """,
                (rel, 1 if rel in selected else 0),
            )

        conn.commit()

def collect_stats_for_selection(
    root_dir: Path,
    selected_rel_paths: set[str],
) -> tuple[list[tuple[str, int, int]], int, int]:
    """
    Count lines for exactly the selected relative paths under root_dir.

    Returns (file_stats, total_lines, total_non_empty) where file_stats is:
        [(rel_path, total, non_empty), ...]
    """
    file_stats: list[tuple[str, int, int]] = []
    total_lines = 0
    total_non_empty = 0

    for rel in sorted(selected_rel_paths):
        full = root_dir / rel
        if not full.is_file():
            continue
        if full.suffix not in SUPPORTED_EXTENSIONS:
            continue

        file_total, file_non_empty = count_lines_in_file(full)
        file_stats.append((rel, file_total, file_non_empty))
        total_lines += file_total
        total_non_empty += file_non_empty

    return file_stats, total_lines, total_non_empty

# ------------------ data collection (functions) ------------------ #

class FunctionCollector(ast.NodeVisitor):
    """AST visitor that collects (function_name, lineno) for all functions
    (including async, methods, and nested functions).
    """

    def __init__(self) -> None:
        self.functions: list[tuple[str, int]] = []

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self.functions.append((node.name, node.lineno))
        self.generic_visit(node)

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        self.functions.append((node.name, node.lineno))
        self.generic_visit(node)


def collect_python_functions(path: Path) -> list[tuple[str, int]]:
    """Return (name, lineno) for Python functions in a file."""
    try:
        source = path.read_text(encoding="utf-8")
    except OSError:
        return []

    try:
        tree = ast.parse(source, filename=str(path))
    except SyntaxError:
        return []

    collector = FunctionCollector()
    collector.visit(tree)
    return collector.functions


# --- JavaScript function detection (heuristic) --- #

JS_FUNC_PATTERNS = [
    # function foo(...) { ... }
    re.compile(r'^\s*(?:export\s+)?function\s+([A-Za-z_]\w*)\s*\('),
    # const foo = function(...) { ... }
    re.compile(
        r'^\s*(?:const|let|var)\s+([A-Za-z_]\w*)\s*=\s*function\s*\('
    ),
    # const foo = (...) => { ... }
    re.compile(
        r'^\s*(?:const|let|var)\s+([A-Za-z_]\w*)\s*=\s*\([^)]*\)\s*=>'
    ),
]


def collect_js_functions(path: Path) -> list[tuple[str, int]]:
    """Heuristically detect top-level JS functions."""
    funcs: list[tuple[str, int]] = []
    try:
        lines = path.read_text(encoding="utf-8", errors="ignore").splitlines()
    except OSError:
        return funcs

    for lineno, line in enumerate(lines, start=1):
        for pat in JS_FUNC_PATTERNS:
            m = pat.match(line)
            if m:
                funcs.append((m.group(1), lineno))
                break
    return funcs


# --- C / C++ function detection (heuristic) --- #

C_FUNC_RE = re.compile(
    r"""
    ^\s*                              # leading spaces
    (?:[A-Za-z_]\w*\s+)*              # return type / qualifiers (rough)
    ([A-Za-z_]\w*)                    # function name
    \s*\([^;]*\)\s*                   # (...) with no semicolon (avoid prototypes)
    \{                                # opening brace on same line
    """,
    re.VERBOSE,
)


def collect_c_like_functions(path: Path) -> list[tuple[str, int]]:
    """Heuristically detect C/C++-style functions."""
    funcs: list[tuple[str, int]] = []
    try:
        lines = path.read_text(encoding="utf-8", errors="ignore").splitlines()
    except OSError:
        return funcs

    for lineno, line in enumerate(lines, start=1):
        stripped = line.lstrip()
        if stripped.startswith("#"):  # preprocessor / macro
            continue
        m = C_FUNC_RE.match(line)
        if m:
            funcs.append((m.group(1), lineno))
    return funcs


def collect_functions(
    root_dir: Path,
    script_path: Path,
    selected_rel_paths: set[str],
) -> dict[str, list[tuple[str, int]]]:
    """
    Collect functions for selected files under root_dir.

    Python files (.py) are parsed via AST.
    JavaScript files (.js) and C/C++ files (.c/.h/.cpp/.hpp) use regex heuristics.

    Returns mapping:
        { "subdir/file.ext": [(func_name, lineno), ...], ... }
    """
    result: dict[str, list[tuple[str, int]]] = {}
    script_real = script_path.resolve()

    for rel in sorted(selected_rel_paths):
        full = root_dir / rel
        if not full.is_file():
            continue

        suffix = full.suffix.lower()
        funcs: list[tuple[str, int]] = []

        if suffix == ".py":
            # skip our own script
            if full.resolve() == script_real:
                continue
            funcs = collect_python_functions(full)
        elif suffix == ".js":
            funcs = collect_js_functions(full)
        elif suffix in {".c", ".h", ".cpp", ".hpp"}:
            funcs = collect_c_like_functions(full)
        else:
            # .html / .css and any other types: no function support (yet)
            continue

        if funcs:
            result[rel] = funcs

    return result

# ------------------ database helpers ------------------ #

def init_db(db_path: Path):
    with sqlite3.connect(db_path) as conn:
        cur = conn.cursor()
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS snapshot (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp TEXT NOT NULL
            );
            """
        )
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS snapshot_line (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                snapshot_id INTEGER NOT NULL,
                filename TEXT NOT NULL,
                total_lines INTEGER NOT NULL,
                non_empty_lines INTEGER NOT NULL,
                FOREIGN KEY(snapshot_id) REFERENCES snapshot(id)
            );
            """
        )
        # NEW: store file selection in the DB
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS file_selection (
                rel_path TEXT PRIMARY KEY,
                selected INTEGER NOT NULL
            );
            """
        )
        conn.commit()

def save_snapshot(db_path: Path, file_stats):
    """Insert a new snapshot and its file stats."""
    timestamp = datetime.now().isoformat(timespec="seconds")
    with sqlite3.connect(db_path) as conn:
        cur = conn.cursor()
        cur.execute("INSERT INTO snapshot (timestamp) VALUES (?);", (timestamp,))
        snapshot_id = cur.lastrowid
        cur.executemany(
            """
            INSERT INTO snapshot_line
                (snapshot_id, filename, total_lines, non_empty_lines)
            VALUES (?, ?, ?, ?);
            """,
            [
                (snapshot_id, name, total, non_empty)
                for (name, total, non_empty) in file_stats
            ],
        )
        conn.commit()
    return snapshot_id, timestamp


def load_snapshots(db_path: Path, exclude_name: str):
    """
    Load all snapshots with their file stats.

    Returns list of dicts:
      {
        "id": int,
        "timestamp": str,
        "files": [(filename, total, non_empty), ...]
      }
    """
    if not db_path.exists():
        return []

    with sqlite3.connect(db_path) as conn:
        cur = conn.cursor()
        cur.execute(
            """
            SELECT s.id, s.timestamp, l.filename, l.total_lines, l.non_empty_lines
            FROM snapshot s
            JOIN snapshot_line l ON l.snapshot_id = s.id
            ORDER BY s.id, l.filename;
            """
        )
        rows = cur.fetchall()

    snapshots = []
    current = None
    last_id = None

    for snap_id, ts, filename, total, non_empty in rows:
        if filename == exclude_name:
            continue  # filter this script out of old snapshots too
        if snap_id != last_id:
            if current is not None:
                snapshots.append(current)
            current = {"id": snap_id, "timestamp": ts, "files": []}
            last_id = snap_id
        current["files"].append((filename, total, non_empty))

    if current is not None:
        snapshots.append(current)

    return snapshots

def delete_snapshots_from_db(db_path: Path, snapshot_ids: list[int]) -> None:
    """Delete snapshots and their line data from the database."""
    if not snapshot_ids:
        return

    placeholders = ",".join("?" for _ in snapshot_ids)
    with sqlite3.connect(db_path) as conn:
        cur = conn.cursor()
        cur.execute(
            f"DELETE FROM snapshot_line WHERE snapshot_id IN ({placeholders})",
            snapshot_ids,
        )
        cur.execute(
            f"DELETE FROM snapshot WHERE id IN ({placeholders})",
            snapshot_ids,
        )
        conn.commit()

# ------------------ Snapshots tab: colored text ------------------ #

def populate_snapshots_text(text: tk.Text, snapshots):
    text.config(state="normal")
    text.delete("1.0", "end")

    # Define tags for colors
    text.tag_configure("header", foreground="#d16fff")       # purple
    text.tag_configure("total", foreground="#e4e261")        # yellow-ish
    text.tag_configure("nonempty", foreground="#7cd67c")     # green-ish
    text.tag_configure("title", foreground="#d16fff",
                       font=("TkDefaultFont", 10, "bold"))
    text.tag_configure("weekday", foreground="#4a8bff",
                       font=("TkDefaultFont", 10, "bold"))

    if not snapshots:
        text.insert("end", "No snapshots yet. Run the script again to create one.")
        text.config(state="disabled")
        return

    n = len(snapshots)

    # Figure out which snapshot index (in chronological order) is the LAST of each day
    # snapshots is chronological (oldest -> newest)
    last_index_for_date = {}
    for idx, snap in enumerate(snapshots):
        ts = snap["timestamp"]
        date_str = ts.split("T", 1)[0]  # 'YYYY-MM-DD'
        last_index_for_date[date_str] = idx  # overwrite -> last one wins

    # newest snapshot first in display
    for i, snap in enumerate(reversed(snapshots)):
        orig_idx = n - 1 - i  # index in original list
        ts = snap["timestamp"]
        date_str = ts.split("T", 1)[0]

        is_last_of_day = (last_index_for_date.get(date_str) == orig_idx)
        weekday_str = ""
        if is_last_of_day:
            try:
                weekday_str = datetime.fromisoformat(ts).strftime("%A").upper()
            except ValueError:
                weekday_str = ""

        idx_display = n - i  # keep numbering chronological
        # header line: title + optional weekday tag
        title_text = f"Snapshot {idx_display} - {ts}"
        text.insert("end", title_text, "title")
        if weekday_str:
            text.insert("end", "  ")
            text.insert("end", weekday_str, "weekday")
        text.insert("end", "\n")

        file_stats = snap["files"]

        if not file_stats:
            text.insert("end", "(no files)\n\n")
            continue

        name_width = max(len(name) for name, *_ in file_stats) + 2
        header = (
            f"{'File':<{name_width}}"
            f"{'Total':>10}  "
            f"{'Non-empty':>12}  "
            f"{'Code %':>7}"
        )
        text.insert("end", header + "\n", "header")
        text.insert("end", "-" * len(header) + "\n")

        total_all = 0
        total_non_empty_all = 0

        for name, total, non_empty in file_stats:
            pct = (non_empty / total * 100) if total else 0.0

            # filename
            text.insert("end", f"{name:<{name_width}}")

            # total
            total_str = f"{total:>10}"
            text.insert("end", total_str, "total")
            text.insert("end", "  ")

            # non-empty
            non_str = f"{non_empty:>12}"
            text.insert("end", non_str, "nonempty")
            text.insert("end", "  ")

            # percentage
            pct_str = f"{pct:6.1f}%"
            text.insert("end", pct_str + "\n")

            total_all += total
            total_non_empty_all += non_empty

        text.insert("end", "\n")
        prefix = "Total lines (including empty): "
        text.insert("end", prefix)
        text.insert("end", f"{total_all}\n", "total")

        prefix = "Total non-empty lines:        "
        text.insert("end", prefix)
        text.insert("end", f"{total_non_empty_all}\n", "nonempty")

        text.insert("end", "=" * len(header) + "\n\n")

    text.config(state="disabled")


# ------------------ Functions tab: colored text ------------------ #

def populate_functions_text(
    text: tk.Text,
    functions_by_file: dict[str, list[tuple[str, int]]],
) -> None:
    """Fill the Functions tab with nicely aligned, colored function info."""
    text.config(state="normal")
    text.delete("1.0", "end")

    # Dark theme + tags
    bg_color = "#1e1e1e"
    fg_color = "#d4d4d4"
    text.configure(bg=bg_color, fg=fg_color, insertbackground=fg_color)

    text.tag_configure(
        "total",
        foreground="#00ff7f",  # green-ish
        font=("Consolas", 13, "bold"),
    )
    text.tag_configure(
        "file",
        foreground="#4fc3f7",  # blue-ish
        font=("Consolas", 12, "bold"),
    )
    text.tag_configure(
        "func",
        foreground="#dcdcaa",  # VS Code yellow-ish
        font=("Consolas", 11),
    )
    text.tag_configure(
        "lineinfo",
        foreground="#00ff7f",  # green for line info
        font=("Consolas", 11),
    )
    text.tag_configure(
        "dim",
        foreground="#808080",
    )

    # Global alignment: column after longest function name
    all_funcs = [name for funcs in functions_by_file.values() for (name, _) in funcs]
    global_max_name_len = max((len(name) for name in all_funcs), default=0)

    indent_str = "    "  # 4 spaces
    gap_after_name = "  "  # 2 spaces

    total_funcs = sum(len(funcs) for funcs in functions_by_file.values())
    text.insert(
        "end",
        f"Total functions found: {total_funcs}\n",
        "total",
    )
    text.insert("end", "=" * 80 + "\n\n", "dim")

    if not functions_by_file:
        text.insert("end", "No functions found in the selected files.\n", "dim")
        text.config(state="disabled")
        return

    for filename in sorted(functions_by_file.keys()):
        funcs = functions_by_file[filename]
        count = len(funcs)

        text.insert("end", f"{filename} ({count})\n", "file")

        for name, lineno in sorted(funcs, key=lambda x: x[1]):
            name_field = name.ljust(global_max_name_len)
            line_str = f"line {lineno}"

            text.insert("end", indent_str, "func")
            text.insert("end", name_field, "func")
            text.insert("end", gap_after_name, "func")
            text.insert("end", line_str, "lineinfo")
            text.insert("end", "\n")

        text.insert("end", "\n")

    text.config(state="disabled")


# ------------------ Graph tab helpers ------------------ #

def snapshot_to_map(snapshot):
    """Return {filename: total_lines} for a snapshot."""
    return {name: total for (name, total, _non_empty) in snapshot["files"]}


def build_gui(
    snapshots,
    functions_by_file,
    root_dir: Path,
    candidate_paths: list[str],
    selected_paths: set[str],
    db_path: Path,
):
    root = tk.Tk()
    root.title("Line Counter - Snapshots, Graph & Functions")

    # Window size that fits but never exceeds screen
    target_w, target_h = 1700, 1000
    screen_w = root.winfo_screenwidth()
    screen_h = root.winfo_screenheight()
    margin = 100

    max_w = max(800, screen_w - margin)
    max_h = max(600, screen_h - margin)

    win_w = min(target_w, max_w)
    win_h = min(target_h, max_h)

    x = (screen_w // 2) - (win_w // 2)
    y = (screen_h // 2) - (win_h // 2)
    root.geometry(f"{win_w}x{win_h}+{x}+{y}")

    notebook = ttk.Notebook(root)
    notebook.pack(fill="both", expand=True)

    # ---------- Tab 1: Snapshots ---------- #
    frame_snapshots = ttk.Frame(notebook)
    notebook.add(frame_snapshots, text="Snapshots (F1)")

    # LEFT: detailed text view
    left_snap = ttk.Frame(frame_snapshots)
    left_snap.pack(side="left", fill="both", expand=True)

    text_snap = tk.Text(left_snap, wrap="none")
    scroll_y_snap = ttk.Scrollbar(
        left_snap, orient="vertical", command=text_snap.yview
    )
    text_snap.configure(yscrollcommand=scroll_y_snap.set)
    text_snap.pack(side="left", fill="both", expand=True)
    scroll_y_snap.pack(side="right", fill="y")

    # RIGHT: snapshot list + delete button
    right_snap = ttk.Frame(frame_snapshots)
    right_snap.pack(side="right", fill="both", expand=False)
    right_snap.configure(width=380)
    right_snap.pack_propagate(False)

    top_right_snap = ttk.Frame(right_snap)
    bottom_right_snap = ttk.Frame(right_snap)
    top_right_snap.pack(side="top", fill="both", expand=True)
    bottom_right_snap.pack(side="bottom", fill="x")

    # Tree with newest snapshots at the top
    snapshot_tree = ttk.Treeview(
        top_right_snap,
        columns=("info", "weekday"),
        show="headings",
        selectmode="extended",
    )
    snapshot_tree.heading("info", text="Snapshot")
    snapshot_tree.heading("weekday", text="Day")
    snapshot_tree.column("info", width=260, anchor="w")
    snapshot_tree.column("weekday", width=80, anchor="center")

    scroll_y_tree = ttk.Scrollbar(
        top_right_snap, orient="vertical", command=snapshot_tree.yview
    )
    snapshot_tree.configure(yscrollcommand=scroll_y_tree.set)
    snapshot_tree.pack(side="left", fill="both", expand=True)
    scroll_y_tree.pack(side="right", fill="y")

    btn_delete_snapshots = ttk.Button(
        bottom_right_snap,
        text="Delete selected snapshots",
    )
    btn_delete_snapshots.pack(side="top", padx=10, pady=10)

    # mapping tree item -> snapshot id
    snapshot_item_to_id: dict[str, int] = {}

    def rebuild_snapshot_tree():
        """Fill the snapshot_tree from current snapshots list (newest first)."""
        snapshot_tree.delete(*snapshot_tree.get_children())
        snapshot_item_to_id.clear()
        if not snapshots:
            return

        n = len(snapshots)

        # which index is the last snapshot of each date
        last_index_for_date: dict[str, int] = {}
        for idx, snap in enumerate(snapshots):
            ts = snap["timestamp"]
            date_str = ts.split("T", 1)[0]
            last_index_for_date[date_str] = idx

        for i, snap in enumerate(reversed(snapshots)):
            orig_idx = n - 1 - i
            ts = snap["timestamp"]
            date_str = ts.split("T", 1)[0]

            is_last_of_day = (last_index_for_date.get(date_str) == orig_idx)
            weekday_str = ""
            if is_last_of_day:
                try:
                    weekday_str = datetime.fromisoformat(ts).strftime("%A")
                except ValueError:
                    weekday_str = ""

            idx_display = n - i
            label = f"Snapshot {idx_display} - {ts}"

            iid = snapshot_tree.insert(
                "",
                "end",
                values=(label, weekday_str),
            )
            snapshot_item_to_id[iid] = snap["id"]

    def refresh_snapshots_text_and_tree():
        populate_snapshots_text(text_snap, snapshots)
        rebuild_snapshot_tree()

    # initial fill
    refresh_snapshots_text_and_tree()

    # ---------- Tab 2: Graph (horizontal bar chart + scrollbar) ---------- #
    frame_graph = ttk.Frame(notebook)
    notebook.add(frame_graph, text="Graph (F2)")

    control_frame = ttk.Frame(frame_graph)
    control_frame.pack(side="top", fill="x")

    snapshot_info_label = ttk.Label(control_frame, text="No snapshots available.")
    snapshot_info_label.pack(side="left", padx=10, pady=5)

    btn_prev = ttk.Button(control_frame, text="▲ snapshot")  # newer
    btn_next = ttk.Button(control_frame, text="▼ snapshot")  # older
    btn_next.pack(side="right", padx=5, pady=5)
    btn_prev.pack(side="right", padx=5, pady=5)

    # Canvas + scrollbar for graph
    graph_container = ttk.Frame(frame_graph)
    graph_container.pack(side="top", fill="both", expand=True, padx=10, pady=10)

    canvas = tk.Canvas(graph_container, bg="white")
    scroll_y_graph = ttk.Scrollbar(
        graph_container, orient="vertical", command=canvas.yview
    )
    canvas.configure(yscrollcommand=scroll_y_graph.set)

    canvas.pack(side="left", fill="both", expand=True)
    scroll_y_graph.pack(side="right", fill="y")

    # ---------- Tab 3: Functions ---------- #
    frame_funcs = ttk.Frame(notebook)
    notebook.add(frame_funcs, text="Functions (F3)")

    text_funcs = tk.Text(
        frame_funcs,
        wrap="none",
        font=("Consolas", 11),
        borderwidth=0,
        highlightthickness=0,
    )
    scroll_y_funcs = ttk.Scrollbar(
        frame_funcs, orient="vertical", command=text_funcs.yview
    )
    text_funcs.configure(yscrollcommand=scroll_y_funcs.set)

    text_funcs.pack(side="left", fill="both", expand=True)
    scroll_y_funcs.pack(side="right", fill="y")

    populate_functions_text(text_funcs, functions_by_file)

    # ---------- Tab 4: Choose files ---------- #
    frame_choose = ttk.Frame(notebook)
    notebook.add(frame_choose, text="Choose files (F4)")

    # symbols for unchecked / checked (prefix in the tree text)
    UNCHECKED = "☐"
    CHECKED = "☑"

    # Single-column tree: "checkbox + folder/file name" in #0
    tree = ttk.Treeview(
        frame_choose,
        columns=(),
        show="tree headings",
        selectmode="none",  # we handle selection ourselves
    )
    tree.heading("#0", text="Select / Folder / File")

    tree.column("#0", width=700, anchor="w", stretch=True)

    scroll_y_choose = ttk.Scrollbar(
        frame_choose, orient="vertical", command=tree.yview
    )
    tree.configure(yscrollcommand=scroll_y_choose.set)

    tree.pack(side="left", fill="both", expand=True)
    scroll_y_choose.pack(side="right", fill="y")

    # mapping from tree item id -> (is_dir, rel_path or None)
    node_info: dict[str, tuple[bool, str | None]] = {}

    # We treat root_dir itself as the tree root
    root_label = root_dir.name
    # just the name for the root; no prefix checkbox
    root_id = tree.insert("", "end", text=root_label)
    node_info[root_id] = (True, None)  # root has no rel_path

    # organize candidate_paths into a nested dict: {dir: {sub: ..., "__files__":[...]} }
    from collections import defaultdict

    def nested_dict():
        return defaultdict(nested_dict)

    tree_model = nested_dict()
    FILES_KEY = "__files__"

    for rel in candidate_paths:
        parts = rel.split("/")
        d = tree_model
        for p in parts[:-1]:
            d = d[p]
        d.setdefault(FILES_KEY, []).append(parts[-1])

    def build_tree(parent_id: str, model, prefix: str | None):
        """Recursively create tree nodes from our nested dict model."""
        # folders
        for name, sub in sorted(
            ((k, v) for k, v in model.items() if k != FILES_KEY),
            key=lambda kv: kv[0].lower(),
        ):
            rel_dir = name if prefix is None else f"{prefix}/{name}"
            # folder: no checkbox prefix, just the name
            folder_id = tree.insert(parent_id, "end", text=name)
            node_info[folder_id] = (True, rel_dir)
            build_tree(folder_id, sub, rel_dir)

        # files
        for fname in sorted(model.get(FILES_KEY, []), key=str.lower):
            rel_file = fname if prefix is None else f"{prefix}/{fname}"
            checked = CHECKED if rel_file in selected_paths else UNCHECKED
            # file: prefix the name with checkbox symbol
            display_text = f"{checked} {fname}"
            file_id = tree.insert(parent_id, "end", text=display_text)
            node_info[file_id] = (False, rel_file)

    build_tree(root_id, tree_model, None)

    # after tree is built, compute folder checkboxes based on children
    def refresh_all_folder_nodes():
        for item_id, (is_dir, _rel) in node_info.items():
            if is_dir:
                update_folder_checkbox(item_id)

    # Helper functions for toggling
    def set_file_selected(rel_path: str, selected: bool):
        if selected:
            selected_paths.add(rel_path)
        else:
            selected_paths.discard(rel_path)
        # persist to DB (we know all candidates in candidate_paths)
        save_selected_paths(db_path, selected_paths, candidate_paths)

    def refresh_file_node(item_id: str):
        is_dir, rel = node_info[item_id]
        if is_dir or rel is None:
            return
        checked = CHECKED if rel in selected_paths else UNCHECKED
        # derive file name from its relative path
        fname = rel.split("/")[-1]
        tree.item(item_id, text=f"{checked} {fname}")

    def toggle_file(item_id: str):
        is_dir, rel = node_info[item_id]
        if is_dir or rel is None:
            return
        new_state = rel not in selected_paths
        set_file_selected(rel, new_state)
        refresh_file_node(item_id)

    def iter_descendant_files(item_id: str):
        for child in tree.get_children(item_id):
            is_dir, rel = node_info[child]
            if is_dir:
                yield from iter_descendant_files(child)
            else:
                if rel is not None:
                    yield child, rel

    def update_folder_checkbox(item_id: str):
        """Set folder text to '☐ name' or '☑ name' depending on children."""
        is_dir, rel = node_info[item_id]
        if not is_dir:
            return

        # gather all descendant files
        files = list(iter_descendant_files(item_id))
        text = tree.item(item_id, "text") or ""

        # strip any existing checkbox prefix
        if text.startswith((UNCHECKED, CHECKED)):
            # remove leading symbol + optional space
            text = text[1:].lstrip()

        if not files:
            # no files below -> treat as unchecked
            symbol = UNCHECKED
        else:
            all_selected = all(f_rel in selected_paths for (_cid, f_rel) in files)
            symbol = CHECKED if all_selected else UNCHECKED

        tree.item(item_id, text=f"{symbol} {text}")

    def update_folder_and_ancestors(item_id: str):
        """Update checkbox for this folder and all parents."""
        current = item_id
        while current:
            is_dir, _rel = node_info[current]
            if is_dir:
                update_folder_checkbox(current)
            current = tree.parent(current)

    def toggle_folder_all(item_id: str):
        # If all files under this folder are selected -> deselect all
        # else select all
        files = list(iter_descendant_files(item_id))
        if not files:
            return
        all_selected = all(rel in selected_paths for (_cid, rel) in files)
        new_state = not all_selected
        for _, rel in files:
            set_file_selected(rel, new_state)
        for child_id, _ in files:
            refresh_file_node(child_id)

    # Single click:
    #   - on a file  -> toggle that file (anywhere on the row)
    #   - on a folder:
    #         * click on triangle icon => expand/collapse
    #         * click on name text     => do nothing
    def on_click(event):
        item_id = tree.identify_row(event.y)
        if not item_id:
            return

        element = tree.identify("element", event.x, event.y)
        is_dir, rel = node_info[item_id]

        if is_dir:
            # Only toggle open/close if the click was on the tree icon
            if element == "tree":
                is_open = tree.item(item_id, "open")
                tree.item(item_id, open=not is_open)
        else:
            # file: toggle selection regardless of where on the row we clicked
            toggle_file(item_id)

    tree.bind("<ButtonRelease-1>", on_click)

    # Double-click on folder *name* toggles all files in its subtree
    def on_double_click(event):
        item_id = tree.identify_row(event.y)
        if not item_id:
            return

        element = tree.identify("element", event.x, event.y)
        is_dir, _ = node_info[item_id]

        # Only react if:
        #   - it's a folder
        #   - the double-click was on the text (name), not on the icon
        if not is_dir or element != "text":
            return

        toggle_folder_all(item_id)

        # ensure folder is open so you can see what changed
        tree.item(item_id, open=True)

    tree.bind("<Double-1>", on_double_click)

    # ----- existing graph logic (unchanged except build_gui signature) ----- #

    if snapshots:
        current_index = tk.IntVar(value=len(snapshots) - 1)
    else:
        current_index = tk.IntVar(value=0)

    def update_graph(*_args):
        canvas.delete("all")

        if not snapshots:
            snapshot_info_label.config(text="No snapshots available.")
            canvas.create_text(
                10, 10, anchor="nw", text="No snapshots available."
            )
            canvas.config(scrollregion=(0, 0, 0, 0))
            return

        idx = current_index.get()
        idx = max(0, min(idx, len(snapshots) - 1))
        current_index.set(idx)

        current = snapshots[idx]
        if idx == 0:
            base_map = snapshot_to_map(current)
        else:
            prev = snapshots[idx - 1]
            base_map = snapshot_to_map(prev)

        curr_map = snapshot_to_map(current)

        snapshot_info_label.config(
            text=(
                f"Showing snapshot {idx + 1} of {len(snapshots)} "
                f"(timestamp {current['timestamp']})"
            )
        )

        filenames = sorted(set(base_map.keys()) | set(curr_map.keys()))
        if not filenames:
            canvas.create_text(10, 10, anchor="nw", text="No file data.")
            canvas.config(scrollregion=(0, 0, 0, 0))
            return

        max_total = 0
        for fn in filenames:
            prev_total = base_map.get(fn, 0)
            curr_total = curr_map.get(fn, 0)
            max_total = max(max_total, prev_total, curr_total)

        if max_total == 0:
            canvas.create_text(10, 10, anchor="nw", text="All totals are zero.")
            canvas.config(scrollregion=(0, 0, 0, 0))
            return

        w = canvas.winfo_width() or 900

        margin_left = 220
        margin_right = 40
        margin_top = 140
        margin_bottom = 40

        graph_width = max(200, w - margin_left - margin_right)

        bar_height = 22
        bar_gap = 8
        total_bar_height = len(filenames) * (bar_height + bar_gap)

        total_all = sum(total for _n, total, _ne in current["files"])
        total_non_empty_all = sum(ne for _n, _t, ne in current["files"])

        canvas.create_text(
            margin_left,
            10,
            anchor="nw",
            text=f"Total lines (including empty): {total_all}",
            font=("TkDefaultFont", 10, "bold"),
        )
        canvas.create_text(
            margin_left,
            28,
            anchor="nw",
            text=f"Total non-empty lines:        {total_non_empty_all}",
            font=("TkDefaultFont", 10, "bold"),
        )

        legend_y = 60
        legend_x = margin_left

        canvas.create_rectangle(
            legend_x, legend_y, legend_x + 20, legend_y + 15,
            fill="#4a90e2", outline="black"
        )
        canvas.create_text(
            legend_x + 25, legend_y + 8,
            text="Baseline lines (prev snapshot or current for first)",
            anchor="w",
            font=("TkDefaultFont", 9),
        )

        canvas.create_rectangle(
            legend_x, legend_y + 22, legend_x + 20, legend_y + 37,
            fill="#e94d4d", outline="black"
        )
        canvas.create_text(
            legend_x + 25, legend_y + 30,
            text="New lines in this snapshot",
            anchor="w",
            font=("TkDefaultFont", 9),
        )

        canvas.create_rectangle(
            legend_x, legend_y + 44, legend_x + 20, legend_y + 59,
            fill="#7cd67c", outline="black"
        )
        canvas.create_text(
            legend_x + 25, legend_y + 52,
            text="Removed lines vs previous",
            anchor="w",
            font=("TkDefaultFont", 9),
        )

        scale = graph_width / max_total if max_total else 0

        for i, fn in enumerate(filenames):
            y_top = margin_top + i * (bar_height + bar_gap)
            y_bottom = y_top + bar_height

            prev_total = base_map.get(fn, 0)
            curr_total = curr_map.get(fn, 0)

            x_start = margin_left

            if idx == 0:
                base_value = curr_total
                base_width = base_value * scale
                x_curr_end = x_start + base_width

                canvas.create_rectangle(
                    x_start, y_top, x_curr_end, y_bottom,
                    fill="#4a90e2", outline="black"
                )
            else:
                diff = curr_total - prev_total

                if diff > 0:
                    base_value = prev_total
                    added_value = diff
                    base_width = base_value * scale
                    added_width = added_value * scale

                    x_prev_end = x_start + base_width
                    x_curr_end = x_prev_end + added_width

                    canvas.create_rectangle(
                        x_start, y_top, x_prev_end, y_bottom,
                        fill="#4a90e2", outline="black"
                    )
                    canvas.create_rectangle(
                        x_prev_end, y_top, x_curr_end, y_bottom,
                        fill="#e94d4d", outline="black"
                    )
                elif diff < 0:
                    removed_value = -diff
                    base_value = curr_total
                    base_width = base_value * scale
                    removed_width = removed_value * scale

                    x_curr_end = x_start + base_width
                    x_prev_end = x_curr_end + removed_width

                    canvas.create_rectangle(
                        x_start, y_top, x_curr_end, y_bottom,
                        fill="#4a90e2", outline="black"
                    )
                    canvas.create_rectangle(
                        x_curr_end, y_top, x_prev_end, y_bottom,
                        fill="#7cd67c", outline="black"
                    )
                else:
                    base_value = curr_total
                    base_width = base_value * scale
                    x_curr_end = x_start + base_width

                    canvas.create_rectangle(
                        x_start, y_top, x_curr_end, y_bottom,
                        fill="#4a90e2", outline="black"
                    )

            x_label = x_start + curr_total * scale + 5
            canvas.create_text(
                x_label, (y_top + y_bottom) / 2,
                text=str(curr_total),
                anchor="w",
                font=("TkDefaultFont", 8),
            )

            canvas.create_text(
                margin_left - 10, (y_top + y_bottom) / 2,
                text=fn,
                anchor="e",
                font=("TkDefaultFont", 8),
            )

        total_height = margin_top + total_bar_height + margin_bottom
        canvas.config(scrollregion=(0, 0, w, total_height))

    def go_prev():
        if not snapshots:
            return
        if notebook.index(notebook.select()) != 1:
            return
        current_index.set(max(0, current_index.get() - 1))
        update_graph()

    def go_next():
        if not snapshots:
            return
        if notebook.index(notebook.select()) != 1:
            return
        current_index.set(min(len(snapshots) - 1, current_index.get() + 1))
        update_graph()

    btn_prev.config(command=go_next)
    btn_next.config(command=go_prev)

    canvas.bind("<Configure>", lambda event: update_graph())

    def delete_selected_snapshots():
        nonlocal snapshots

        items = snapshot_tree.selection()
        if not items:
            return

        ids_to_delete: list[int] = []
        for iid in items:
            snap_id = snapshot_item_to_id.get(iid)
            if snap_id is not None:
                ids_to_delete.append(snap_id)

        if not ids_to_delete:
            return

        # 1) delete from DB
        delete_snapshots_from_db(db_path, ids_to_delete)

        # 2) update in-memory list
        snapshots = [s for s in snapshots if s["id"] not in ids_to_delete]

        # 3) adjust current index for graph
        if snapshots:
            if current_index.get() >= len(snapshots):
                current_index.set(len(snapshots) - 1)
        else:
            current_index.set(0)

        # 4) refresh Snapshots tab + graph
        refresh_snapshots_text_and_tree()
        update_graph()

    btn_delete_snapshots.config(command=delete_selected_snapshots)

    # Tab switching with F1/F2/F3/F4
    def select_snapshots(_event=None):
        notebook.select(0)

    def select_graph(_event=None):
        notebook.select(1)

    def select_functions(_event=None):
        notebook.select(2)

    def select_choose(_event=None):
        notebook.select(3)

    root.bind("<F1>", select_snapshots)
    root.bind("<F2>", select_graph)
    root.bind("<F3>", select_functions)
    root.bind("<F4>", select_choose)

    root.bind("<Up>", lambda event: go_next())
    root.bind("<Down>", lambda event: go_prev())

    status = ttk.Label(
        root,
        text=(
            "F1: Snapshots | F2: Graph | F3: Functions | F4: Choose files | "
            "▲/Up: newer snapshot (Graph) | ▼/Down: older snapshot (Graph)"
        ),
        anchor="w",
    )
    status.pack(fill="x", side="bottom")

    update_graph()
    root.mainloop()


# ------------------ main ------------------ #

def main():
    script_path = Path(__file__).resolve()
    script_dir = script_path.parent
    # ROOT is *one level above* our parent (grandparent)
    root_dir = script_dir.parent

    db_path = script_dir / DB_NAME
    script_name = script_path.name  # still used by load_snapshots filter

    init_db(db_path)

    # 1) discover all candidate files under root_dir
    candidate_paths = discover_candidate_files(root_dir, script_path)

    # 2) load user selection (or default: everything), from DB
    selected_paths = load_selected_paths(db_path, candidate_paths)

    # 3) count only selected files
    file_stats, total_lines, total_non_empty = collect_stats_for_selection(
        root_dir,
        selected_paths,
    )
    snapshots = load_snapshots(db_path, script_name)

    # 4) decide whether to create new snapshot (same logic as before)
    create_new = True
    if snapshots:
        last_files = snapshots[-1]["files"]
        if len(last_files) == len(file_stats) and all(
            lf == fs for lf, fs in zip(last_files, file_stats)
        ):
            create_new = False

    if create_new:
        save_snapshot(db_path, file_stats)
        snapshots = load_snapshots(db_path, script_name)

    # 5) function info for *selected* files
    functions_by_file = collect_functions(root_dir, script_path, selected_paths)

    # 6) GUI needs snapshots, functions, and selection info
    build_gui(
        snapshots,
        functions_by_file,
        root_dir,
        candidate_paths,
        selected_paths,
        db_path,   # <- pass db_path instead of config_path
    )

if __name__ == "__main__":
    main()
