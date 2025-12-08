
# ------------------ data collection ------------------ #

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


SUPPORTED_EXTENSIONS = {".py", ".c", ".h", ".cpp", ".hpp"}

def collect_stats(folder: Path, exclude_name: str):
    file_stats: list[tuple[str, int, int]] = []
    total_lines = 0
    total_non_empty = 0

    for item in sorted(folder.iterdir()):
        if (
            item.is_file()
            and item.suffix in SUPPORTED_EXTENSIONS
            and item.name != exclude_name
        ):
            file_total, file_non_empty = count_lines_in_file(item)
            file_stats.append((item.name, file_total, file_non_empty))
            total_lines += file_total
            total_non_empty += file_non_empty

    return file_stats, total_lines, total_non_empty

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
        text.insert("end", header + "\n", "header")defd
        dad
        dad
        dd
        d
        ddddddd
        divmodd
        divmodd
         dad
        dad
        dd
        d
        ddddddd
        divmodd
        divmodd
        
         dad
        dad
        dd
        d
        ddddddd
        divmodd
        divmodd
         dad
        dad
        dd
        d
        ddddddd
        divmodd
        divmodd
         dad
        dad
        dd
        d
        ddddddd
        divmodd
        divmodd
         dad
        dad
        dd
        d
        ddddddd
        divmodd
        divmodd
         dad
        dad
        dd
        d
        ddddddd
        divmodd
        divmodd
         dad
        dad
        dd
        d
        ddddddd
        divmodd
        divmodd
         dad
        dad
        dd
        d
        ddddddd
        divmodd
        divmodd
         dad
        dad
        dd
        d
        ddddddd
        divmodd
        divmodd
         dad
        dad
        dd
        d
        ddddddd
        divmodd
        divmodd
         dad
        dad
        dd
        d
        ddddddd
        divmodd
        divmodd
        
