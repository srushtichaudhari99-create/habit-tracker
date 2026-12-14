import csv
import json
import sqlite3
import sys
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Dict, List, Optional, Tuple


DEFAULT_DB_PATH = Path("habit_tracker.db")


@dataclass
class HabitStats:
    habit_id: int
    name: str
    category: str
    target_per_week: int
    completed_today: bool
    weekly_completions: int
    weekly_percentage: float
    current_streak: int
    best_streak: int
    total_completions: int


class HabitTrackerDB:
    def __init__(self, db_path: Path = DEFAULT_DB_PATH) -> None:
        self.db_path = Path(db_path)
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON;")
        return conn

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS habits (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL UNIQUE,
                    category TEXT NOT NULL DEFAULT 'General',
                    target_per_week INTEGER NOT NULL DEFAULT 7 CHECK (target_per_week BETWEEN 1 AND 7),
                    created_at TEXT NOT NULL
                );
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS habit_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    habit_id INTEGER NOT NULL,
                    log_date TEXT NOT NULL,
                    completed INTEGER NOT NULL DEFAULT 1 CHECK (completed IN (0, 1)),
                    note TEXT DEFAULT '',
                    UNIQUE(habit_id, log_date),
                    FOREIGN KEY (habit_id) REFERENCES habits(id) ON DELETE CASCADE
                );
                """
            )

    @staticmethod
    def _parse_date(value: Optional[str]) -> str:
        if not value or not value.strip():
            return date.today().isoformat()
        cleaned = value.strip()
        try:
            return date.fromisoformat(cleaned).isoformat()
        except ValueError as exc:
            raise ValueError(f"Invalid date '{value}'. Use YYYY-MM-DD format.") from exc

    @staticmethod
    def _validate_habit_fields(name: str, category: str, target_per_week: int) -> Tuple[str, str, int]:
        clean_name = name.strip()
        if not clean_name:
            raise ValueError("Habit name cannot be empty.")
        clean_cat = category.strip() or "General"
        if isinstance(target_per_week, bool) or not isinstance(target_per_week, int):
            raise ValueError("Weekly target must be a whole number.")
        if not (1 <= target_per_week <= 7):
            raise ValueError("Weekly target must be between 1 and 7 days.")
        return clean_name, clean_cat, target_per_week

    def add_habit(self, name: str, category: str = "General", target_per_week: int = 7) -> int:
        clean_name, clean_cat, clean_target = self._validate_habit_fields(name, category, target_per_week)
        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        try:
            with self._connect() as conn:
                cur = conn.execute(
                    """
                    INSERT INTO habits (name, category, target_per_week, created_at)
                    VALUES (?, ?, ?, ?);
                    """,
                    (clean_name, clean_cat, clean_target, now_str),
                )
                return int(cur.lastrowid)
        except sqlite3.IntegrityError as exc:
            raise ValueError(f"A habit named '{clean_name}' already exists.") from exc

    def list_habits(self) -> List[sqlite3.Row]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT id, name, category, target_per_week, created_at FROM habits ORDER BY id ASC;"
            ).fetchall()
            return list(rows)

    def update_habit(
        self,
        habit_id: int,
        name: Optional[str] = None,
        category: Optional[str] = None,
        target_per_week: Optional[int] = None,
    ) -> None:
        with self._connect() as conn:
            existing = conn.execute(
                "SELECT id, name, category, target_per_week FROM habits WHERE id = ?;",
                (habit_id,),
            ).fetchone()
            if not existing:
                raise ValueError(f"Habit with ID {habit_id} not found.")

            new_name = name if name is not None and name.strip() else existing["name"]
            new_cat = category if category is not None and category.strip() else existing["category"]
            new_target = target_per_week if target_per_week is not None else int(existing["target_per_week"])

            clean_name, clean_cat, clean_target = self._validate_habit_fields(new_name, new_cat, new_target)
            try:
                conn.execute(
                    """
                    UPDATE habits
                    SET name = ?, category = ?, target_per_week = ?
                    WHERE id = ?;
                    """,
                    (clean_name, clean_cat, clean_target, habit_id),
                )
            except sqlite3.IntegrityError as exc:
                raise ValueError(f"Another habit already uses the name '{clean_name}'.") from exc

    def delete_habit(self, habit_id: int) -> None:
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM habits WHERE id = ?;", (habit_id,))
            if cur.rowcount == 0:
                raise ValueError(f"Habit with ID {habit_id} not found.")

    def set_completion(
        self,
        habit_id: int,
        completed: bool = True,
        log_date: Optional[str] = None,
        note: str = "",
    ) -> str:
        iso_date = self._parse_date(log_date)
        flag = 1 if completed else 0
        clean_note = note.strip()

        with self._connect() as conn:
            habit = conn.execute("SELECT id FROM habits WHERE id = ?;", (habit_id,)).fetchone()
            if not habit:
                raise ValueError(f"Habit with ID {habit_id} not found.")

            conn.execute(
                """
                INSERT INTO habit_logs (habit_id, log_date, completed, note)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(habit_id, log_date) DO UPDATE SET
                    completed = excluded.completed,
                    note = CASE
                        WHEN excluded.note != '' THEN excluded.note
                        ELSE habit_logs.note
                    END;
                """,
                (habit_id, iso_date, flag, clean_note),
            )
        return iso_date

    def get_habit_stats(self, habit_id: int, ref_date: Optional[date] = None) -> HabitStats:
        today = ref_date or date.today()
        week_start = today - timedelta(days=today.weekday())  # Monday of current week
        week_end = week_start + timedelta(days=6)

        with self._connect() as conn:
            habit = conn.execute(
                "SELECT id, name, category, target_per_week FROM habits WHERE id = ?;",
                (habit_id,),
            ).fetchone()
            if not habit:
                raise ValueError(f"Habit with ID {habit_id} not found.")

            log_rows = conn.execute(
                """
                SELECT log_date, completed
                FROM habit_logs
                WHERE habit_id = ? AND completed = 1
                ORDER BY log_date ASC;
                """,
                (habit_id,),
            ).fetchall()

        completed_dates = sorted({date.fromisoformat(r["log_date"]) for r in log_rows})
        completed_set = set(completed_dates)

        completed_today = today in completed_set
        weekly_completions = sum(1 for d in completed_dates if week_start <= d <= week_end)
        target = int(habit["target_per_week"])
        weekly_pct = round(min(100.0, (weekly_completions / target) * 100.0), 1) if target > 0 else 0.0

        # Current streak ending today or yesterday
        current_streak = 0
        cursor = today if today in completed_set else (today - timedelta(days=1) if (today - timedelta(days=1)) in completed_set else None)
        while cursor is not None and cursor in completed_set:
            current_streak += 1
            cursor -= timedelta(days=1)

        # Best streak across full history
        best_streak = 0
        run = 0
        prev_day: Optional[date] = None
        for d in completed_dates:
            if prev_day is not None and (d - prev_day).days == 1:
                run += 1
            else:
                run = 1
            if run > best_streak:
                best_streak = run
            prev_day = d

        return HabitStats(
            habit_id=int(habit["id"]),
            name=str(habit["name"]),
            category=str(habit["category"]),
            target_per_week=target,
            completed_today=completed_today,
            weekly_completions=weekly_completions,
            weekly_percentage=weekly_pct,
            current_streak=current_streak,
            best_streak=best_streak,
            total_completions=len(completed_dates),
        )

    def get_all_stats(self, ref_date: Optional[date] = None) -> List[HabitStats]:
        habits = self.list_habits()
        return [self.get_habit_stats(int(h["id"]), ref_date=ref_date) for h in habits]

    def export_json(self, filepath: str) -> Path:
        path = Path(filepath)
        habits_data = []
        with self._connect() as conn:
            habits = conn.execute("SELECT * FROM habits ORDER BY id ASC;").fetchall()
            for h in habits:
                logs = conn.execute(
                    "SELECT log_date, completed, note FROM habit_logs WHERE habit_id = ? ORDER BY log_date ASC;",
                    (h["id"],),
                ).fetchall()
                stats = self.get_habit_stats(int(h["id"]))
                habits_data.append(
                    {
                        "id": h["id"],
                        "name": h["name"],
                        "category": h["category"],
                        "target_per_week": h["target_per_week"],
                        "created_at": h["created_at"],
                        "stats": {
                            "completed_today": stats.completed_today,
                            "weekly_completions": stats.weekly_completions,
                            "weekly_percentage": stats.weekly_percentage,
                            "current_streak": stats.current_streak,
                            "best_streak": stats.best_streak,
                            "total_completions": stats.total_completions,
                        },
                        "logs": [
                            {"date": l["log_date"], "completed": bool(l["completed"]), "note": l["note"]}
                            for l in logs
                        ],
                    }
                )

        payload = {
            "exported_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "habits": habits_data,
        }
        path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        return path

    def export_weekly_csv(self, filepath: str) -> Path:
        path = Path(filepath)
        stats_list = self.get_all_stats()
        headers = [
            "ID",
            "Habit",
            "Category",
            "Completed Today",
            "Weekly Done",
            "Weekly Target",
            "Completion %",
            "Current Streak",
            "Best Streak",
            "Total Completions",
        ]
        with path.open("w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=headers)
            writer.writeheader()
            for s in stats_list:
                writer.writerow(
                    {
                        "ID": s.habit_id,
                        "Habit": s.name,
                        "Category": s.category,
                        "Completed Today": "Yes" if s.completed_today else "No",
                        "Weekly Done": s.weekly_completions,
                        "Weekly Target": s.target_per_week,
                        "Completion %": f"{s.weekly_percentage:.1f}%",
                        "Current Streak": s.current_streak,
                        "Best Streak": s.best_streak,
                        "Total Completions": s.total_completions,
                    }
                )
        return path


def format_dashboard(stats_list: List[HabitStats], ref_date: Optional[date] = None) -> str:
    today = ref_date or date.today()
    week_start = today - timedelta(days=today.weekday())
    week_end = week_start + timedelta(days=6)

    lines: List[str] = [
        "=" * 78,
        f"HABIT TRACKER DASHBOARD | Week: {week_start.isoformat()} to {week_end.isoformat()}",
        "=" * 78,
    ]
    if not stats_list:
        lines.append("No habits added yet. Add a habit to start tracking streaks and weekly progress.")
        lines.append("=" * 78)
        return "\n".join(lines)

    for s in stats_list:
        status_mark = "[DONE]" if s.completed_today else "[    ]"
        lines.append(
            f"#{s.habit_id:<2} {status_mark} {s.name} ({s.category}) | "
            f"Week: {s.weekly_completions}/{s.target_per_week} ({s.weekly_percentage:.1f}%) | "
            f"Streak: {s.current_streak}d (Best: {s.best_streak}d) | Total: {s.total_completions}"
        )

    avg_pct = sum(s.weekly_percentage for s in stats_list) / len(stats_list)
    done_today = sum(1 for s in stats_list if s.completed_today)
    lines.append("-" * 78)
    lines.append(
        f"Summary: {done_today}/{len(stats_list)} completed today | Average Weekly Goal Completion: {avg_pct:.1f}%"
    )
    lines.append("=" * 78)
    return "\n".join(lines)


def _prompt_int(prompt: str, min_val: Optional[int] = None, max_val: Optional[int] = None) -> int:
    while True:
        raw = input(prompt).strip()
        try:
            val = int(raw)
            if min_val is not None and val < min_val:
                print(f"  [Error] Enter a number >= {min_val}.")
                continue
            if max_val is not None and val > max_val:
                print(f"  [Error] Enter a number <= {max_val}.")
                continue
            return val
        except ValueError:
            print("  [Error] Enter a valid whole number.")


def run_cli(db_path: Path = DEFAULT_DB_PATH) -> None:
    db = HabitTrackerDB(db_path)
    while True:
        print("\n=== Daily Habit Tracker ===")
        print("1. View Dashboard & Weekly Stats")
        print("2. Add Habit")
        print("3. Update Habit")
        print("4. Mark Complete / Unmark")
        print("5. Delete Habit")
        print("6. Export Progress (JSON / CSV)")
        print("7. Exit")

        choice = input("Choose an option (1-7): ").strip()
        try:
            if choice == "1":
                print("\n" + format_dashboard(db.get_all_stats()))
            elif choice == "2":
                name = input("Habit name: ").strip()
                category = input("Category [General]: ").strip() or "General"
                target = _prompt_int("Weekly target days (1-7) [7]: ", min_val=1, max_val=7) if False else (
                    int(input("Weekly target days (1-7) [7]: ").strip() or "7")
                )
                hid = db.add_habit(name=name, category=category, target_per_week=target)
                print(f"Added habit '{name}' (ID #{hid}).")
            elif choice == "3":
                stats = db.get_all_stats()
                if not stats:
                    print("No habits available to update.")
                    continue
                print("\n" + format_dashboard(stats))
                hid = _prompt_int("Enter Habit ID to update: ", min_val=1)
                new_name = input("New name (leave blank to keep): ").strip()
                new_cat = input("New category (leave blank to keep): ").strip()
                target_raw = input("New weekly target 1-7 (leave blank to keep): ").strip()
                new_target = int(target_raw) if target_raw else None
                db.update_habit(
                    habit_id=hid,
                    name=new_name or None,
                    category=new_cat or None,
                    target_per_week=new_target,
                )
                print("Habit updated.")
            elif choice == "4":
                stats = db.get_all_stats()
                if not stats:
                    print("No habits available.")
                    continue
                print("\n" + format_dashboard(stats))
                hid = _prompt_int("Enter Habit ID: ", min_val=1)
                log_date = input(f"Date (YYYY-MM-DD) [{date.today().isoformat()}]: ").strip() or None
                state_ans = input("Mark completed? (y/n) [y]: ").strip().lower() or "y"
                note = input("Optional note: ").strip()
                saved_date = db.set_completion(
                    habit_id=hid,
                    completed=(state_ans != "n"),
                    log_date=log_date,
                    note=note,
                )
                print(f"Updated completion for Habit #{hid} on {saved_date}.")
            elif choice == "5":
                stats = db.get_all_stats()
                if not stats:
                    print("No habits available to delete.")
                    continue
                print("\n" + format_dashboard(stats))
                hid = _prompt_int("Enter Habit ID to delete: ", min_val=1)
                confirm = input(f"Delete Habit #{hid} and its history? (y/n): ").strip().lower()
                if confirm == "y":
                    db.delete_habit(hid)
                    print("Habit deleted.")
                else:
                    print("Deletion cancelled.")
            elif choice == "6":
                fmt = input("Export format (json / csv / both) [json]: ").strip().lower() or "json"
                if fmt in ("json", "both"):
                    print("Saved:", db.export_json("habit_history.json"))
                if fmt in ("csv", "both"):
                    print("Saved:", db.export_weekly_csv("habit_weekly_stats.csv"))
            elif choice == "7":
                print("Goodbye! Keep up your streaks.")
                break
            else:
                print("  [Error] Select a valid option between 1 and 7.")
        except ValueError as err:
            print(f"  [Error] {err}")


def run_gui(db_path: Path = DEFAULT_DB_PATH) -> None:
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk

    db = HabitTrackerDB(db_path)

    root = tk.Tk()
    root.title("Habit Tracker")
    root.geometry("920x600")

    main = ttk.Frame(root, padding=12)
    main.pack(fill="both", expand=True)

    # Top input bar for adding a habit
    add_frame = ttk.LabelFrame(main, text="Add New Habit", padding=8)
    add_frame.pack(fill="x", pady=(0, 8))

    name_var = tk.StringVar(value="")
    cat_var = tk.StringVar(value="")
    target_var = tk.StringVar(value="")
    date_var = tk.StringVar(value=date.today().isoformat())

    ttk.Label(add_frame, text="Habit Name:").grid(row=0, column=0, sticky="w")
    ttk.Entry(add_frame, textvariable=name_var, width=22).grid(row=0, column=1, padx=(4, 10))

    ttk.Label(add_frame, text="Category:").grid(row=0, column=2, sticky="w")
    ttk.Entry(add_frame, textvariable=cat_var, width=14).grid(row=0, column=3, padx=(4, 10))

    ttk.Label(add_frame, text="Weekly Target (1-7):").grid(row=0, column=4, sticky="w")
    ttk.Entry(add_frame, textvariable=target_var, width=6).grid(row=0, column=5, padx=(4, 10))

    def on_add_habit() -> None:
        try:
            target_raw = target_var.get().strip()
            target_val = int(target_raw) if target_raw else 7
            db.add_habit(
                name=name_var.get(),
                category=cat_var.get().strip() or "General",
                target_per_week=target_val,
            )
            name_var.set("")
            cat_var.set("")
            target_var.set("")
            refresh_table()
        except Exception as exc:
            messagebox.showerror("Input Error", str(exc))

    ttk.Button(add_frame, text="Add Habit", command=on_add_habit).grid(row=0, column=6, padx=4)

    # Habits & Stats table
    columns = ("id", "name", "category", "today", "weekly", "pct", "streak", "best", "total")
    tree = ttk.Treeview(main, columns=columns, show="headings", height=16)
    headings = {
        "id": "ID",
        "name": "Habit",
        "category": "Category",
        "today": "Today",
        "weekly": "Weekly",
        "pct": "Completion %",
        "streak": "Current Streak",
        "best": "Best Streak",
        "total": "Total Done",
    }
    widths = {
        "id": 45,
        "name": 220,
        "category": 110,
        "today": 75,
        "weekly": 85,
        "pct": 105,
        "streak": 110,
        "best": 95,
        "total": 85,
    }
    for col in columns:
        tree.heading(col, text=headings[col])
        tree.column(col, width=widths[col], anchor="center" if col != "name" else "w")

    tree.pack(fill="both", expand=True, pady=(0, 8))

    def refresh_table() -> None:
        for row_id in tree.get_children():
            tree.delete(row_id)
        for s in db.get_all_stats():
            tree.insert(
                "",
                "end",
                iid=str(s.habit_id),
                values=(
                    s.habit_id,
                    s.name,
                    s.category,
                    "Yes" if s.completed_today else "No",
                    f"{s.weekly_completions}/{s.target_per_week}",
                    f"{s.weekly_percentage:.1f}%",
                    f"{s.current_streak}d",
                    f"{s.best_streak}d",
                    s.total_completions,
                ),
            )

    def _selected_habit_id() -> Optional[int]:
        sel = tree.selection()
        if not sel:
            messagebox.showwarning("Selection Required", "Please select a habit row first.")
            return None
        return int(sel[0])

    # Action controls
    actions = ttk.Frame(main)
    actions.pack(fill="x")

    ttk.Label(actions, text="Log Date (YYYY-MM-DD):").pack(side="left")
    ttk.Entry(actions, textvariable=date_var, width=12).pack(side="left", padx=(4, 10))

    def on_mark(completed: bool) -> None:
        hid = _selected_habit_id()
        if hid is None:
            return
        try:
            db.set_completion(habit_id=hid, completed=completed, log_date=date_var.get())
            refresh_table()
        except Exception as exc:
            messagebox.showerror("Error", str(exc))

    def on_edit() -> None:
        hid = _selected_habit_id()
        if hid is None:
            return
        current_vals = tree.item(str(hid), "values")
        win = tk.Toplevel(root)
        win.title(f"Update Habit #{hid}")
        win.geometry("320x180")

        e_name = tk.StringVar(value=str(current_vals[1]))
        e_cat = tk.StringVar(value=str(current_vals[2]))
        e_target = tk.StringVar(value=str(current_vals[4]).split("/")[1])

        frm = ttk.Frame(win, padding=12)
        frm.pack(fill="both", expand=True)

        ttk.Label(frm, text="Name:").grid(row=0, column=0, sticky="w", pady=4)
        ttk.Entry(frm, textvariable=e_name, width=24).grid(row=0, column=1, pady=4)

        ttk.Label(frm, text="Category:").grid(row=1, column=0, sticky="w", pady=4)
        ttk.Entry(frm, textvariable=e_cat, width=24).grid(row=1, column=1, pady=4)

        ttk.Label(frm, text="Weekly Target (1-7):").grid(row=2, column=0, sticky="w", pady=4)
        ttk.Entry(frm, textvariable=e_target, width=10).grid(row=2, column=1, sticky="w", pady=4)

        def save_changes() -> None:
            try:
                db.update_habit(
                    habit_id=hid,
                    name=e_name.get(),
                    category=e_cat.get(),
                    target_per_week=int(e_target.get().strip()),
                )
                refresh_table()
                win.destroy()
            except Exception as exc:
                messagebox.showerror("Update Error", str(exc), parent=win)

        ttk.Button(frm, text="Save", command=save_changes).grid(row=3, column=1, sticky="e", pady=10)

    def on_delete() -> None:
        hid = _selected_habit_id()
        if hid is None:
            return
        if messagebox.askyesno("Confirm Delete", f"Delete Habit #{hid} and its history?"):
            try:
                db.delete_habit(hid)
                refresh_table()
            except Exception as exc:
                messagebox.showerror("Delete Error", str(exc))

    def on_export() -> None:
        path = filedialog.asksaveasfilename(
            defaultextension=".json",
            filetypes=[("JSON History", "*.json"), ("CSV Weekly Stats", "*.csv")],
        )
        if not path:
            return
        try:
            if path.lower().endswith(".csv"):
                saved = db.export_weekly_csv(path)
            else:
                saved = db.export_json(path)
            messagebox.showinfo("Exported", f"Saved to:\n{saved}")
        except Exception as exc:
            messagebox.showerror("Export Error", str(exc))

    ttk.Button(actions, text="Mark Complete", command=lambda: on_mark(True)).pack(side="left", padx=(0, 6))
    ttk.Button(actions, text="Unmark", command=lambda: on_mark(False)).pack(side="left", padx=(0, 6))
    ttk.Button(actions, text="Edit Habit", command=on_edit).pack(side="left", padx=(0, 6))
    ttk.Button(actions, text="Delete", command=on_delete).pack(side="left", padx=(0, 6))
    ttk.Button(actions, text="Export", command=on_export).pack(side="right")

    refresh_table()
    root.mainloop()


if __name__ == "__main__":
    if "--gui" in sys.argv:
        run_gui()
    else:
        run_cli()