# warp_gui.py
# A visual wrapper for WarpShell sessions, branches, command recipes, and live runs.

from __future__ import annotations

import json
import os
import queue
import re
import subprocess as sp
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk

try:
    from session_store import DEFAULT_ROOT, SessionStore
except ImportError:
    sys.path.append(str(Path(__file__).parent.resolve()))
    from session_store import DEFAULT_ROOT, SessionStore


WARP_HOME = DEFAULT_ROOT.parent
PROFILE_PATH = WARP_HOME / "profiles.json"
DELETED_ROOT = WARP_HOME / "deleted"
ENV_WHITELIST_PREFIXES = (
    "PATH",
    "HOME",
    "USER",
    "SHELL",
    "COMSPEC",
    "TMP",
    "TEMP",
    "PYTHONPATH",
)


def iso_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def session_stem(path: Path) -> str:
    return path.name.removesuffix(".warp.json")


def safe_name(value: str, fallback: str = "profile") -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_.-]+", "_", value.strip())
    cleaned = cleaned.strip("._-")
    return (cleaned or fallback)[:80]


def expand_runtime_path(value: str) -> str:
    return str(Path(os.path.expandvars(value)).expanduser())


def filtered_env(env: Dict[str, str], cwd: str) -> Dict[str, str]:
    keep: Dict[str, str] = {}
    for key, value in env.items():
        if key in ENV_WHITELIST_PREFIXES or key.startswith(("LC_", "LANG")):
            keep[key] = value
    keep["PWD"] = cwd
    return keep


def branch_parts(path: Path) -> Dict[str, str]:
    stem = session_stem(path)
    if "_branch_tick" not in stem:
        return {"kind": "session", "base": stem, "tick": "", "label": stem}

    base, rest = stem.rsplit("_branch_tick", 1)
    if "_" in rest:
        tick, label = rest.split("_", 1)
    else:
        tick, label = rest, "unnamed"
    return {"kind": "branch", "base": base, "tick": tick, "label": label}


def is_cd_command(command: str) -> bool:
    lower = command.strip().lower()
    return lower == "cd" or lower.startswith("cd ")


def resolve_cd(command: str, cwd: str) -> str:
    requested = command.strip()[2:].strip()
    if requested.lower().startswith("/d "):
        requested = requested[3:].strip()
    requested = requested.strip('"')
    requested = os.path.expandvars(requested)
    target = Path.home() if not requested else Path(requested)
    if not target.is_absolute():
        target = Path(cwd) / target
    return str(target.resolve())


class ProfileStore:
    def __init__(self, path: Path = PROFILE_PATH):
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def load(self) -> Dict[str, Any]:
        if not self.path.exists():
            return {"profiles": {}}
        with open(self.path, "r", encoding="utf-8") as f:
            data = json.load(f)
        if "profiles" not in data:
            data = {"profiles": data}
        return data

    def save(self, data: Dict[str, Any]) -> None:
        tmp = self.path.with_suffix(".tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        os.replace(tmp, self.path)

    def names(self) -> List[str]:
        return sorted(self.load().get("profiles", {}).keys())

    def get(self, name: str) -> Optional[Dict[str, Any]]:
        return self.load().get("profiles", {}).get(name)

    def set(self, name: str, profile: Dict[str, Any]) -> None:
        data = self.load()
        data.setdefault("profiles", {})[name] = profile
        self.save(data)

    def delete(self, name: str) -> None:
        data = self.load()
        data.setdefault("profiles", {}).pop(name, None)
        self.save(data)


class TimelineForkDialog(simpledialog.Dialog):
    def __init__(self, parent: tk.Misc, tick_no: int, max_tick_no: int, command: str) -> None:
        self.tick_no = tick_no
        self.max_tick_no = max_tick_no
        self.command = command
        self.choice: Optional[str] = None
        super().__init__(parent, "Timeline Has Future Ticks")

    def body(self, master: tk.Frame) -> Optional[tk.Widget]:
        future_count = self.max_tick_no - self.tick_no
        ttk.Label(
            master,
            text=f"You are about to run after tick {self.tick_no}, but ticks {self.tick_no + 1}-{self.max_tick_no} already exist.",
            wraplength=440,
            justify=tk.LEFT,
        ).grid(row=0, column=0, sticky=tk.W, padx=10, pady=(10, 6))
        ttk.Label(
            master,
            text=(
                "Branch keeps the existing timeline and runs this command on a new branch.\n"
                f"Overwrite removes the {future_count} future tick(s) before running this command."
            ),
            wraplength=440,
            justify=tk.LEFT,
        ).grid(row=1, column=0, sticky=tk.W, padx=10, pady=(0, 6))
        ttk.Label(
            master,
            text=f"$ {self.command}",
            wraplength=440,
            justify=tk.LEFT,
            style="Muted.TLabel",
        ).grid(row=2, column=0, sticky=tk.W, padx=10, pady=(0, 10))
        return None

    def buttonbox(self) -> None:
        box = ttk.Frame(self)
        ttk.Button(box, text="Branch", command=lambda: self._choose("branch")).pack(side=tk.LEFT, padx=(0, 8))
        ttk.Button(box, text="Overwrite", command=lambda: self._choose("overwrite")).pack(side=tk.LEFT, padx=(0, 8))
        ttk.Button(box, text="Cancel", command=self.cancel).pack(side=tk.LEFT)
        box.pack(padx=10, pady=(0, 10))
        self.bind("<Escape>", self.cancel)

    def _choose(self, choice: str) -> None:
        self.choice = choice
        self.ok()


class WarpGui(tk.Tk):
    def __init__(self) -> None:
        super().__init__()
        self.title("WarpShell Workbench")
        self.geometry("1320x820")
        self.minsize(1080, 680)
        self.option_add("*Font", "{Segoe UI} 10")

        self.store = SessionStore()
        self.profiles = ProfileStore()
        self.output_queue: queue.Queue[tuple[Any, ...]] = queue.Queue()

        self.current_session_path: Optional[Path] = None
        self.current_session_data: Dict[str, Any] = {"meta": {}, "ticks": []}
        self.current_runtime_cwd = os.getcwd()
        self.editor_recipe_cwd = self.current_runtime_cwd
        self.current_code_file: Optional[Path] = None
        self.shell_history: List[str] = []
        self.shell_history_index: Optional[int] = None
        self.session_paths_by_iid: Dict[str, Path] = {}
        self.tick_by_iid: Dict[str, Dict[str, Any]] = {}
        self.profile_names_by_iid: Dict[str, str] = {}
        self.running = False
        self.replay_active = False
        self.suppress_session_select = False
        self.stop_event: Optional[threading.Event] = None
        self.replay_stop_event: Optional[threading.Event] = None
        self.active_proc: Optional[sp.Popen[str]] = None
        self.mode_indicator_canvas: Optional[tk.Canvas] = None
        self.mode_indicator_item: Optional[int] = None

        self.status_var = tk.StringVar(value="Ready")
        self.current_session_var = tk.StringVar(value="No session loaded")
        self.cwd_var = tk.StringVar(value=f"cwd: {self.current_runtime_cwd}")
        self.editor_title_var = tk.StringVar(value="Code / Recipe Editor")
        self.output_title_var = tk.StringVar(value="Output / Live Shell")
        self.halt_on_error_var = tk.BooleanVar(value=True)

        self._build_ui()
        self.refresh_sessions()
        self.refresh_profiles()
        self.after(100, self.shell_entry.focus_set)
        self.after(60, self._poll_output_queue)

    # ------------------------------------------------------------------
    # UI construction
    def _build_ui(self) -> None:
        self._configure_style()

        top = ttk.Frame(self, padding=(10, 8, 10, 4))
        top.pack(side=tk.TOP, fill=tk.X)
        ttk.Button(top, text="Refresh", command=self.refresh_all).pack(side=tk.LEFT)
        ttk.Button(top, text="New Session", command=self.new_session).pack(side=tk.LEFT, padx=(8, 0))
        ttk.Button(top, text="Stop", command=self.stop_run).pack(side=tk.LEFT, padx=(8, 0))
        ttk.Checkbutton(top, text="Halt on error", variable=self.halt_on_error_var).pack(
            side=tk.LEFT, padx=(14, 0)
        )
        ttk.Label(top, textvariable=self.status_var).pack(side=tk.RIGHT)

        paned = ttk.PanedWindow(self, orient=tk.HORIZONTAL)
        paned.pack(side=tk.TOP, fill=tk.BOTH, expand=True, padx=10, pady=(0, 10))

        left = ttk.Frame(paned, padding=(0, 0, 8, 0))
        center = ttk.Frame(paned, padding=(0, 0, 8, 0))
        right = ttk.Frame(paned)
        paned.add(left, weight=1)
        paned.add(center, weight=3)
        paned.add(right, weight=2)

        self._build_branch_panel(left)
        self._build_center_panel(center)
        self._build_right_panel(right)

    def _configure_style(self) -> None:
        style = ttk.Style(self)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        style.configure("Treeview", rowheight=24)
        style.configure("Treeview.Heading", font=("Segoe UI", 9, "bold"))
        style.configure("Muted.TLabel", foreground="#5f6b7a")

    def _build_branch_panel(self, parent: ttk.Frame) -> None:
        header = ttk.Frame(parent)
        header.pack(fill=tk.X)
        ttk.Label(header, text="Branch History", font=("Segoe UI", 11, "bold")).pack(side=tk.LEFT)
        ttk.Button(header, text="Delete", command=self.delete_selected_branch).pack(side=tk.RIGHT)

        cols = ("kind", "ticks", "modified")
        self.session_tree = ttk.Treeview(parent, columns=cols, show="tree headings", selectmode="browse")
        self.session_tree.heading("#0", text="Session / Branch")
        self.session_tree.heading("kind", text="Type")
        self.session_tree.heading("ticks", text="Ticks")
        self.session_tree.heading("modified", text="Modified")
        self.session_tree.column("#0", width=230, minwidth=180)
        self.session_tree.column("kind", width=70, anchor=tk.CENTER)
        self.session_tree.column("ticks", width=56, anchor=tk.CENTER)
        self.session_tree.column("modified", width=105)

        scroll = ttk.Scrollbar(parent, orient=tk.VERTICAL, command=self.session_tree.yview)
        self.session_tree.configure(yscrollcommand=scroll.set)
        self.session_tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, pady=(8, 0))
        scroll.pack(side=tk.RIGHT, fill=tk.Y, pady=(8, 0))

        self.session_tree.bind("<<TreeviewSelect>>", self.on_session_select)
        self.session_tree.bind("<Delete>", self.on_delete_branch_event)

    def _build_center_panel(self, parent: ttk.Frame) -> None:
        ttk.Label(parent, textvariable=self.current_session_var, style="Muted.TLabel").pack(
            anchor=tk.W, pady=(0, 6)
        )

        timeline_tools = ttk.Frame(parent)
        timeline_tools.pack(fill=tk.X)
        ttk.Button(timeline_tools, text="Rewind", command=self.rewind_to_selected_tick).pack(side=tk.LEFT)
        ttk.Button(timeline_tools, text="Replay Logs", command=self.replay_logs).pack(side=tk.LEFT, padx=(8, 0))
        ttk.Button(timeline_tools, text="Back", command=lambda: self.select_relative_tick(-1)).pack(
            side=tk.LEFT, padx=(8, 0)
        )
        ttk.Button(timeline_tools, text="Forward", command=lambda: self.select_relative_tick(1)).pack(
            side=tk.LEFT, padx=(8, 0)
        )
        ttk.Button(timeline_tools, text="Branch From Tick", command=self.branch_from_selected_tick).pack(
            side=tk.LEFT, padx=(8, 0)
        )
        ttk.Button(timeline_tools, text="Run Tick", command=self.run_selected_tick).pack(
            side=tk.LEFT, padx=(8, 0)
        )
        ttk.Button(timeline_tools, text="Run To Tick", command=self.run_to_selected_tick).pack(
            side=tk.LEFT, padx=(8, 0)
        )
        ttk.Button(timeline_tools, text="Delete Tick", command=self.delete_selected_tick).pack(
            side=tk.LEFT, padx=(8, 0)
        )

        timeline_box = ttk.Frame(parent)
        timeline_box.pack(side=tk.TOP, fill=tk.BOTH, expand=False, pady=(8, 8))

        cols = ("tick", "exit", "sec", "command")
        self.timeline = ttk.Treeview(timeline_box, columns=cols, show="headings", selectmode="browse", height=10)
        for col, text, width in [
            ("tick", "Tick", 54),
            ("exit", "Exit", 54),
            ("sec", "Sec", 72),
            ("command", "Command", 620),
        ]:
            self.timeline.heading(col, text=text)
            self.timeline.column(col, width=width, minwidth=width if col != "command" else 240)

        self.timeline.grid(row=0, column=0, sticky="nsew")
        timeline_scroll = ttk.Scrollbar(timeline_box, orient=tk.VERTICAL, command=self.timeline.yview)
        self.timeline.configure(yscrollcommand=timeline_scroll.set)
        timeline_scroll.grid(row=0, column=1, sticky="ns")
        timeline_box.columnconfigure(0, weight=1)
        timeline_box.rowconfigure(0, weight=1)
        self.timeline.bind("<<TreeviewSelect>>", self.on_tick_select)
        self.timeline.bind("<Delete>", self.on_delete_tick_event)

        editor_header = ttk.Frame(parent)
        editor_header.pack(fill=tk.X, pady=(4, 0))
        ttk.Label(editor_header, textvariable=self.editor_title_var, font=("Segoe UI", 11, "bold")).pack(
            side=tk.LEFT
        )
        ttk.Button(editor_header, text="Open File", command=self.open_code_file).pack(side=tk.RIGHT)
        ttk.Button(editor_header, text="Save File", command=self.save_code_file).pack(
            side=tk.RIGHT, padx=(0, 8)
        )
        ttk.Button(editor_header, text="Load Branch", command=self.load_branch_commands_to_editor).pack(
            side=tk.RIGHT, padx=(0, 8)
        )

        editor_box = ttk.Frame(parent)
        editor_box.pack(fill=tk.BOTH, expand=True, pady=(6, 0))
        self.editor = tk.Text(editor_box, wrap=tk.NONE, undo=True, height=14, font=("Consolas", 10))
        editor_y = ttk.Scrollbar(editor_box, orient=tk.VERTICAL, command=self.editor.yview)
        editor_x = ttk.Scrollbar(editor_box, orient=tk.HORIZONTAL, command=self.editor.xview)
        self.editor.configure(yscrollcommand=editor_y.set, xscrollcommand=editor_x.set)
        self.editor.grid(row=0, column=0, sticky="nsew")
        editor_y.grid(row=0, column=1, sticky="ns")
        editor_x.grid(row=1, column=0, sticky="ew")
        editor_box.columnconfigure(0, weight=1)
        editor_box.rowconfigure(0, weight=1)

        editor_tools = ttk.Frame(parent)
        editor_tools.pack(fill=tk.X, pady=(8, 0))
        ttk.Button(editor_tools, text="Run Recipe", command=self.run_editor_commands).pack(side=tk.LEFT)
        ttk.Button(editor_tools, text="Save Profile", command=self.save_editor_profile).pack(
            side=tk.LEFT, padx=(8, 0)
        )
        ttk.Button(editor_tools, text="Save Branch Profile", command=self.save_branch_profile).pack(
            side=tk.LEFT, padx=(8, 0)
        )

    def _build_right_panel(self, parent: ttk.Frame) -> None:
        profile_header = ttk.Frame(parent)
        profile_header.pack(fill=tk.X)
        ttk.Label(profile_header, text="Profiles", font=("Segoe UI", 11, "bold")).pack(side=tk.LEFT)
        ttk.Button(profile_header, text="Run", command=self.run_selected_profile).pack(side=tk.RIGHT)
        ttk.Button(profile_header, text="Delete", command=self.delete_selected_profile).pack(
            side=tk.RIGHT, padx=(0, 8)
        )

        cols = ("commands", "cwd")
        profile_box = ttk.Frame(parent)
        profile_box.pack(side=tk.TOP, fill=tk.X, pady=(8, 12))

        self.profile_tree = ttk.Treeview(profile_box, columns=cols, show="tree headings", selectmode="browse", height=7)
        self.profile_tree.heading("#0", text="Name")
        self.profile_tree.heading("commands", text="Cmds")
        self.profile_tree.heading("cwd", text="CWD")
        self.profile_tree.column("#0", width=170)
        self.profile_tree.column("commands", width=52, anchor=tk.CENTER)
        self.profile_tree.column("cwd", width=280)
        profile_scroll = ttk.Scrollbar(profile_box, orient=tk.VERTICAL, command=self.profile_tree.yview)
        self.profile_tree.configure(yscrollcommand=profile_scroll.set)
        self.profile_tree.grid(row=0, column=0, sticky="nsew")
        profile_scroll.grid(row=0, column=1, sticky="ns")
        profile_box.columnconfigure(0, weight=1)
        profile_box.rowconfigure(0, weight=1)
        self.profile_tree.bind("<<TreeviewSelect>>", self.on_profile_select)
        self.profile_tree.bind("<Double-1>", self.on_run_profile_event)

        output_header = ttk.Frame(parent)
        output_header.pack(fill=tk.X)
        self.mode_indicator_canvas = tk.Canvas(
            output_header,
            width=16,
            height=16,
            highlightthickness=0,
            background=self.cget("background"),
        )
        self.mode_indicator_item = self.mode_indicator_canvas.create_oval(
            3,
            3,
            13,
            13,
            fill="#d92d20",
            outline="",
            state=tk.HIDDEN,
        )
        self.mode_indicator_canvas.pack(side=tk.LEFT, padx=(0, 6))
        ttk.Label(output_header, textvariable=self.output_title_var, font=("Segoe UI", 11, "bold")).pack(side=tk.LEFT)
        ttk.Button(output_header, text="Replay", command=self.replay_logs).pack(side=tk.RIGHT, padx=(8, 0))
        ttk.Button(output_header, text="Clear", command=self.clear_output).pack(side=tk.RIGHT)

        output_box = ttk.Frame(parent)
        output_box.pack(fill=tk.BOTH, expand=True, pady=(6, 0))
        self.output = tk.Text(output_box, wrap=tk.WORD, state=tk.DISABLED, font=("Consolas", 10))
        output_y = ttk.Scrollbar(output_box, orient=tk.VERTICAL, command=self.output.yview)
        self.output.configure(yscrollcommand=output_y.set)
        self.output.grid(row=0, column=0, sticky="nsew")
        output_y.grid(row=0, column=1, sticky="ns")
        output_box.columnconfigure(0, weight=1)
        output_box.rowconfigure(0, weight=1)
        self.output.tag_configure("stdout", foreground="#111827")
        self.output.tag_configure("stderr", foreground="#b42318")
        self.output.tag_configure("status", foreground="#315a91")
        self.output.tag_configure("muted", foreground="#667085")

        shell_bar = ttk.Frame(parent)
        shell_bar.pack(fill=tk.X, pady=(8, 0))
        ttk.Label(shell_bar, textvariable=self.cwd_var, style="Muted.TLabel").pack(anchor=tk.W, pady=(0, 4))

        shell_input = ttk.Frame(shell_bar)
        shell_input.pack(fill=tk.X)
        ttk.Label(shell_input, text="$").pack(side=tk.LEFT, padx=(0, 6))
        self.shell_entry = ttk.Entry(shell_input)
        self.shell_entry.pack(side=tk.LEFT, fill=tk.X, expand=True)
        ttk.Button(shell_input, text="Enter", command=self.submit_shell_command).pack(side=tk.RIGHT, padx=(8, 0))
        self.shell_entry.bind("<Return>", self.submit_shell_command)
        self.shell_entry.bind("<Up>", self.recall_previous_shell_command)
        self.shell_entry.bind("<Down>", self.recall_next_shell_command)

    # ------------------------------------------------------------------
    # Session and profile loading
    def refresh_all(self) -> None:
        selected = self.current_session_path
        self.refresh_sessions(select_path=selected)
        self.refresh_profiles()

    def refresh_sessions(self, select_path: Optional[Path] = None) -> None:
        self.suppress_session_select = True
        self.session_tree.delete(*self.session_tree.get_children())
        self.session_paths_by_iid.clear()

        infos: List[Dict[str, Any]] = []
        for path in self.store.list_sessions():
            data: Dict[str, Any] = {"meta": {}, "ticks": []}
            try:
                data = self.store.load(path)
                tick_count = len(data.get("ticks", []))
            except Exception:
                tick_count = 0
            meta = data.get("meta", {})
            modified = datetime.fromtimestamp(path.stat().st_mtime).strftime("%m/%d %H:%M")
            parts = branch_parts(path)
            branch_tick = str(meta.get("branch_tick", parts["tick"]))
            branch_label = str(meta.get("branch_name", parts["label"]))
            infos.append(
                {
                    "path": path,
                    "key": str(path.resolve()),
                    "stem": session_stem(path),
                    "ticks": tick_count,
                    "modified": modified,
                    "parent_session": meta.get("parent_session"),
                    **parts,
                    "tick": branch_tick,
                    "label": branch_label,
                }
            )

        info_by_key = {info["key"]: info for info in infos}
        key_by_stem = {info["stem"]: info["key"] for info in infos}
        inserted_for_path: Dict[str, str] = {}
        placeholder_iids: Dict[str, str] = {}

        def parent_key_for(info: Dict[str, Any]) -> Optional[str]:
            if info["kind"] != "branch":
                return None

            parent_session = info.get("parent_session")
            if parent_session:
                parent_key = str(Path(os.path.expandvars(parent_session)).resolve())
                if parent_key in info_by_key and parent_key != info["key"]:
                    return parent_key

            fallback_key = key_by_stem.get(info["base"])
            if fallback_key and fallback_key != info["key"]:
                return fallback_key
            return None

        def insert_info(key: str, stack: Optional[set[str]] = None) -> str:
            if key in inserted_for_path:
                return inserted_for_path[key]
            stack = stack or set()
            info = info_by_key[key]
            if key in stack:
                parent_iid = ""
            else:
                parent_key = parent_key_for(info)
                if parent_key:
                    parent_iid = insert_info(parent_key, stack | {key})
                elif info["kind"] == "branch":
                    parent_label = info["base"]
                    parent_iid = placeholder_iids.get(parent_label)
                    if parent_iid is None:
                        parent_iid = self.session_tree.insert(
                            "",
                            tk.END,
                            text=parent_label,
                            values=("missing", "", ""),
                            open=True,
                        )
                        placeholder_iids[parent_label] = parent_iid
                else:
                    parent_iid = ""

            if info["kind"] == "branch":
                text = f"{info['label']} @ tick {info['tick']}"
            else:
                text = info["stem"]

            iid = self.session_tree.insert(
                parent_iid,
                tk.END,
                text=text,
                values=(info["kind"], info["ticks"], info["modified"]),
                open=True,
            )
            self.session_paths_by_iid[iid] = info["path"]
            inserted_for_path[key] = iid
            return iid

        for info in infos:
            insert_info(info["key"])

        target = select_path or self.current_session_path
        if target:
            iid = inserted_for_path.get(str(target.resolve()))
            if iid:
                self.session_tree.selection_set(iid)
                self.session_tree.focus(iid)
                self.session_tree.see(iid)
        self.after_idle(self._allow_session_select)

    def _allow_session_select(self) -> None:
        self.suppress_session_select = False

    def refresh_profiles(self) -> None:
        self.profile_tree.delete(*self.profile_tree.get_children())
        self.profile_names_by_iid.clear()
        data = self.profiles.load().get("profiles", {})
        for name in sorted(data):
            profile = data[name]
            commands = profile.get("commands", [])
            cwd = profile.get("cwd", "")
            iid = self.profile_tree.insert("", tk.END, text=name, values=(len(commands), cwd))
            self.profile_names_by_iid[iid] = name

    def new_session(self) -> None:
        name = simpledialog.askstring("New Session", "Session prefix:", initialvalue="papyrus")
        if name is None:
            return
        path = self.store.start(prefix=safe_name(name, "session"))
        self.load_session(path, load_commands=False)
        self.refresh_sessions(select_path=path)
        self.set_status(f"Created session: {path.name}")

    def load_session(self, path: Path, load_commands: bool = True, show_summary: bool = True) -> None:
        try:
            data = self.store.load(path)
        except Exception as exc:
            messagebox.showerror("WarpShell", f"Could not load session:\n{exc}")
            return

        self.current_session_path = path
        self.current_session_data = data
        ticks = data.get("ticks", [])
        if ticks:
            self.set_runtime_cwd(ticks[-1].get("cwd") or os.getcwd())
        else:
            self.set_runtime_cwd(os.getcwd())

        self.current_session_var.set(f"{path.name}  |  {len(ticks)} ticks  |  cwd: {self.current_runtime_cwd}")
        self.populate_timeline(ticks)
        if load_commands:
            self.load_branch_commands_to_editor()
        if show_summary:
            self.show_session_summary()

    def populate_timeline(self, ticks: List[Dict[str, Any]]) -> None:
        self.timeline.delete(*self.timeline.get_children())
        self.tick_by_iid.clear()
        for tick in ticks:
            tick_no = tick.get("tick", "")
            exit_code = tick.get("exit_code", "")
            duration = tick.get("duration_sec", "")
            command = tick.get("command", "")
            iid = self.timeline.insert(
                "",
                tk.END,
                values=(tick_no, exit_code, duration, command),
            )
            self.tick_by_iid[iid] = tick

    def on_session_select(self, _event: tk.Event) -> None:
        if self.suppress_session_select:
            return
        selection = self.session_tree.selection()
        if not selection:
            return
        path = self.session_paths_by_iid.get(selection[0])
        if path:
            self.load_session(path)

    def on_tick_select(self, _event: tk.Event) -> None:
        tick = self.selected_tick()
        if not tick:
            return
        self.clear_output()
        self.append_output(f"[tick {tick.get('tick')}] $ {tick.get('command', '')}\n", "status")
        if tick.get("stdout"):
            self.append_output(tick["stdout"], "stdout")
        if tick.get("stderr"):
            self.append_output(tick["stderr"], "stderr")
        if not tick.get("stdout") and not tick.get("stderr"):
            self.append_output("(no saved output)\n", "muted")
        self.set_status(f"Selected tick {tick.get('tick')}")

    def selected_tick(self) -> Optional[Dict[str, Any]]:
        selection = self.timeline.selection()
        if not selection:
            return None
        return self.tick_by_iid.get(selection[0])

    def selected_tick_number(self) -> Optional[int]:
        tick = self.selected_tick()
        if not tick:
            return None
        try:
            return int(tick.get("tick", -1))
        except (TypeError, ValueError):
            return None

    def max_tick_number(self) -> int:
        values: List[int] = []
        for tick in self.current_session_data.get("ticks", []):
            try:
                values.append(int(tick.get("tick", 0)))
            except (TypeError, ValueError):
                continue
        return max(values) if values else 0

    def selected_session_path(self) -> Optional[Path]:
        selection = self.session_tree.selection()
        if not selection:
            return None
        return self.session_paths_by_iid.get(selection[0])

    def selected_profile_name(self) -> Optional[str]:
        selection = self.profile_tree.selection()
        if not selection:
            return None
        return self.profile_names_by_iid.get(selection[0])

    def show_session_summary(self) -> None:
        self.clear_output()
        if not self.current_session_path:
            self.append_output("No session loaded.\n", "muted")
            return
        ticks = self.current_session_data.get("ticks", [])
        self.append_output(f"Loaded {self.current_session_path}\n", "status")
        self.append_output(f"{len(ticks)} ticks. Select a branch to inspect its timeline.\n", "muted")

    def clear_loaded_session(self) -> None:
        self.current_session_path = None
        self.current_session_data = {"meta": {}, "ticks": []}
        self.populate_timeline([])
        self.current_session_var.set("No session loaded")
        self.load_branch_commands_to_editor()
        self.show_session_summary()

    def write_current_session_data(self, data: Dict[str, Any]) -> None:
        if not self.current_session_path:
            return
        self.write_session_data(self.current_session_path, data)
        self.current_session_data = data

    def write_session_data(self, session_path: Path | str, data: Dict[str, Any]) -> None:
        session_path = Path(session_path)
        tmp = session_path.with_suffix(".tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        os.replace(tmp, session_path)

    def replace_session_tick(self, session_path: Path | str, updated_tick: Dict[str, Any]) -> None:
        tick_no = int(updated_tick.get("tick", 0))
        data = self.store.load(session_path)
        ticks = data.get("ticks", [])
        replaced = False
        for index, tick in enumerate(ticks):
            if int(tick.get("tick", -1)) == tick_no:
                ticks[index] = updated_tick
                replaced = True
                break
        if not replaced:
            ticks.append(updated_tick)
            ticks = self.renumber_ticks(ticks)
        data["ticks"] = ticks
        self.write_session_data(session_path, data)

    def renumber_ticks(self, ticks: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        renumbered = []
        for index, tick in enumerate(ticks, start=1):
            next_tick = dict(tick)
            next_tick["tick"] = index
            renumbered.append(next_tick)
        return renumbered

    def execution_cwd_for_tick(self, tick: Dict[str, Any]) -> str:
        command = tick.get("command", "")
        tick_no = int(tick.get("tick", 0))
        if is_cd_command(command) and tick_no > 1:
            previous = next(
                (t for t in self.current_session_data.get("ticks", []) if int(t.get("tick", -1)) == tick_no - 1),
                None,
            )
            if previous:
                return previous.get("cwd") or self.current_runtime_cwd
        return tick.get("cwd") or self.current_runtime_cwd

    # ------------------------------------------------------------------
    # Editor and file actions
    def editor_commands(self) -> List[str]:
        raw = self.editor.get("1.0", tk.END)
        commands = []
        for line in raw.splitlines():
            stripped = line.strip()
            if stripped and not stripped.startswith("#"):
                commands.append(stripped)
        return commands

    def load_branch_commands_to_editor(self) -> None:
        ticks = self.current_session_data.get("ticks", [])
        commands = [t.get("command", "") for t in ticks if t.get("command")]
        self.editor.delete("1.0", tk.END)
        self.editor.insert("1.0", "\n".join(commands))
        self.editor_recipe_cwd = ticks[0].get("cwd", self.current_runtime_cwd) if ticks else self.current_runtime_cwd
        self.editor_title_var.set("Code / Recipe Editor")
        self.current_code_file = None

    def open_code_file(self) -> None:
        path_str = filedialog.askopenfilename(
            title="Open script or command file",
            filetypes=[
                ("Papyrus scripts", "*.psc"),
                ("Command files", "*.cmd *.bat *.ps1 *.txt"),
                ("All files", "*.*"),
            ],
        )
        if not path_str:
            return
        path = Path(path_str)
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            text = path.read_text(encoding="utf-8", errors="replace")
        except Exception as exc:
            messagebox.showerror("WarpShell", f"Could not open file:\n{exc}")
            return
        self.editor.delete("1.0", tk.END)
        self.editor.insert("1.0", text)
        self.current_code_file = path
        self.editor_recipe_cwd = str(path.parent)
        self.editor_title_var.set(str(path))
        self.set_status(f"Opened {path.name}")

    def save_code_file(self) -> None:
        path = self.current_code_file
        if path is None:
            path_str = filedialog.asksaveasfilename(
                title="Save file",
                filetypes=[
                    ("Papyrus scripts", "*.psc"),
                    ("Command files", "*.cmd *.bat *.ps1 *.txt"),
                    ("All files", "*.*"),
                ],
            )
            if not path_str:
                return
            path = Path(path_str)
        try:
            path.write_text(self.editor.get("1.0", tk.END).rstrip() + "\n", encoding="utf-8")
        except Exception as exc:
            messagebox.showerror("WarpShell", f"Could not save file:\n{exc}")
            return
        self.current_code_file = path
        self.editor_title_var.set(str(path))
        self.set_status(f"Saved {path.name}")

    # ------------------------------------------------------------------
    # Branch and profile actions
    def delete_selected_tick(self) -> None:
        if self.running:
            messagebox.showinfo("WarpShell", "Stop the active run before deleting ticks.")
            return
        if not self.current_session_path:
            messagebox.showinfo("WarpShell", "Load a session first.")
            return

        tick_no = self.selected_tick_number()
        if tick_no is None:
            messagebox.showinfo("WarpShell", "Select a tick to delete.")
            return

        if not messagebox.askyesno(
            "Delete Tick",
            f"Delete tick {tick_no}?\n\nLater ticks will be renumbered, but not re-executed.",
        ):
            return

        data = dict(self.current_session_data)
        data["ticks"] = self.renumber_ticks(
            [t for t in data.get("ticks", []) if int(t.get("tick", -1)) != tick_no]
        )
        self.write_current_session_data(data)
        self.load_session(self.current_session_path, load_commands=False, show_summary=False)
        self.refresh_sessions(select_path=self.current_session_path)
        self.clear_output()
        self.append_output(f"[warp-gui] Deleted tick {tick_no}\n", "status")
        self.set_status(f"Deleted tick {tick_no}")

    def on_delete_tick_event(self, _event: tk.Event) -> str:
        self.delete_selected_tick()
        return "break"

    def delete_selected_branch(self) -> None:
        if self.running:
            messagebox.showinfo("WarpShell", "Stop the active run before deleting branch history.")
            return

        path = self.selected_session_path()
        if not path:
            messagebox.showinfo("WarpShell", "Select a real session or branch to delete.")
            return

        if not path.exists():
            self.refresh_sessions()
            messagebox.showinfo("WarpShell", "That branch file is already gone.")
            return

        label = session_stem(path)
        if not messagebox.askyesno(
            "Delete Branch History",
            f"Delete '{label}' from branch history?\n\nThe session file will be moved to {DELETED_ROOT}.",
        ):
            return

        DELETED_ROOT.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        target = DELETED_ROOT / f"{session_stem(path)}_deleted_{stamp}.warp.json"
        counter = 2
        while target.exists():
            target = DELETED_ROOT / f"{session_stem(path)}_deleted_{stamp}_{counter}.warp.json"
            counter += 1

        try:
            path.replace(target)
        except Exception as exc:
            messagebox.showerror("WarpShell", f"Could not delete branch history:\n{exc}")
            return

        deleted_current = (
            self.current_session_path is not None
            and path.resolve() == self.current_session_path.resolve()
        )
        if deleted_current:
            self.clear_loaded_session()

        self.refresh_sessions(select_path=None if deleted_current else self.current_session_path)
        self.set_status(f"Deleted {label}")

    def branch_from_selected_tick(self) -> None:
        if not self.current_session_path:
            messagebox.showinfo("WarpShell", "Load or create a session first.")
            return
        tick = self.selected_tick()
        if not tick:
            messagebox.showinfo("WarpShell", "Select a tick to branch from.")
            return

        label = simpledialog.askstring("Branch", "Branch name:", initialvalue="compile_profile")
        if label is None:
            return
        new_path = self.create_branch_from_tick(tick, label, show_summary=True)
        if new_path:
            self.set_status(f"Created branch {new_path.name}")

    def create_branch_from_tick(self, tick: Dict[str, Any], label: str, show_summary: bool = True) -> Optional[Path]:
        if not self.current_session_path:
            return None
        branch_name = safe_name(label, "branch")
        tick_no = int(tick.get("tick", 0))
        clean_stem = session_stem(self.current_session_path)
        new_name = f"{clean_stem}_branch_tick{tick_no}_{branch_name}.warp.json"
        new_path = self.current_session_path.parent / new_name
        if new_path.exists():
            stamp = datetime.now().strftime("%H%M%S")
            new_path = self.current_session_path.parent / f"{clean_stem}_branch_tick{tick_no}_{branch_name}_{stamp}.warp.json"

        ticks = [t for t in self.current_session_data.get("ticks", []) if int(t.get("tick", -1)) <= tick_no]
        meta = dict(self.current_session_data.get("meta", {}))
        meta.update(
            {
                "parent_session": str(self.current_session_path),
                "branch_tick": tick_no,
                "branch_name": branch_name,
                "branched_at": iso_now(),
            }
        )
        payload = {"meta": meta, "ticks": ticks}
        new_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        self.refresh_sessions(select_path=new_path)
        self.load_session(new_path, show_summary=show_summary)
        return new_path

    def truncate_current_session_after(self, tick_no: int) -> None:
        if not self.current_session_path:
            return
        data = dict(self.current_session_data)
        data["ticks"] = [
            tick for tick in data.get("ticks", []) if int(tick.get("tick", -1)) <= tick_no
        ]
        self.write_current_session_data(data)
        self.load_session(self.current_session_path, load_commands=False, show_summary=False)
        self.refresh_sessions(select_path=self.current_session_path)

    def save_editor_profile(self) -> None:
        commands = self.editor_commands()
        if not commands:
            messagebox.showinfo("WarpShell", "The recipe editor has no runnable lines.")
            return
        name = simpledialog.askstring("Save Profile", "Profile name:", initialvalue="compile_all")
        if name is None:
            return
        self.save_profile(name, commands, self.editor_recipe_cwd, "editor")

    def save_branch_profile(self) -> None:
        if not self.current_session_path:
            messagebox.showinfo("WarpShell", "Load a branch or session first.")
            return
        ticks = self.current_session_data.get("ticks", [])
        commands = [t.get("command", "") for t in ticks if t.get("command")]
        if not commands:
            messagebox.showinfo("WarpShell", "This branch has no commands to save.")
            return
        default = safe_name(session_stem(self.current_session_path), "branch_profile")
        name = simpledialog.askstring("Save Branch Profile", "Profile name:", initialvalue=default)
        if name is None:
            return
        cwd = ticks[0].get("cwd", self.current_runtime_cwd) if ticks else self.current_runtime_cwd
        self.save_profile(name, commands, cwd, str(self.current_session_path))

    def save_profile(self, name: str, commands: List[str], cwd: str, source: str) -> None:
        clean = safe_name(name, "profile")
        profile = {
            "created": iso_now(),
            "cwd": cwd,
            "commands": commands,
            "source": source,
        }
        self.profiles.set(clean, profile)
        self.refresh_profiles()
        self.set_status(f"Saved profile {clean}")

    def on_profile_select(self, _event: tk.Event) -> None:
        name = self.selected_profile_name()
        if not name:
            return
        profile = self.profiles.get(name)
        if not profile:
            return
        self.editor.delete("1.0", tk.END)
        self.editor.insert("1.0", "\n".join(profile.get("commands", [])))
        self.editor_recipe_cwd = profile.get("cwd") or self.current_runtime_cwd
        self.set_runtime_cwd(self.editor_recipe_cwd)
        self.editor_title_var.set(f"Profile: {name}")
        self.set_status(f"Loaded profile {name}")

    def delete_selected_profile(self) -> None:
        name = self.selected_profile_name()
        if not name:
            return
        if not messagebox.askyesno("Delete Profile", f"Delete profile '{name}'?"):
            return
        self.profiles.delete(name)
        self.refresh_profiles()
        self.set_status(f"Deleted profile {name}")

    # ------------------------------------------------------------------
    # Live shell
    def submit_shell_command(self, _event: Optional[tk.Event] = None) -> str:
        command = self.shell_entry.get().strip()
        if not command:
            return "break"
        if self.running:
            self.set_status("Shell is busy")
            return "break"
        if self.replay_active:
            self.set_status("Stop replay before running live commands")
            return "break"

        if command.lower() in ("clear", "cls"):
            self.shell_entry.delete(0, tk.END)
            self.shell_history.append(command)
            self.shell_history_index = None
            self.clear_output()
            return "break"

        session_path = self.ensure_current_session()
        start_cwd = self.current_runtime_cwd

        selected_tick = self.selected_tick()
        selected_tick_no = self.selected_tick_number()
        max_tick_no = self.max_tick_number()
        if selected_tick and selected_tick_no is not None:
            start_cwd = selected_tick.get("cwd") or start_cwd
            if selected_tick_no < max_tick_no:
                dialog = TimelineForkDialog(self, selected_tick_no, max_tick_no, command)
                if dialog.choice is None:
                    return "break"

                if dialog.choice == "branch":
                    default_name = safe_name(command.split()[0] if command.split() else "branch", "branch")
                    label = simpledialog.askstring(
                        "Branch From Tick",
                        "Branch name:",
                        initialvalue=f"{default_name}_from_tick_{selected_tick_no}",
                    )
                    if label is None:
                        return "break"
                    branch_path = self.create_branch_from_tick(selected_tick, label, show_summary=False)
                    if not branch_path:
                        return "break"
                    session_path = branch_path
                    self.append_output(
                        f"[warp-gui] Branched from tick {selected_tick_no}; running new command as tick {selected_tick_no + 1}\n",
                        "status",
                    )
                elif dialog.choice == "overwrite":
                    self.truncate_current_session_after(selected_tick_no)
                    session_path = self.current_session_path or session_path
                    self.append_output(
                        f"[warp-gui] Overwriting future ticks after tick {selected_tick_no}; running new command as tick {selected_tick_no + 1}\n",
                        "status",
                    )

        self.shell_entry.delete(0, tk.END)
        self.shell_history.append(command)
        self.shell_history_index = None
        self.start_sequence(session_path, [command], start_cwd, "shell command", clear_first=False)
        return "break"

    def recall_previous_shell_command(self, _event: Optional[tk.Event] = None) -> str:
        if not self.shell_history:
            return "break"
        if self.shell_history_index is None:
            self.shell_history_index = len(self.shell_history) - 1
        else:
            self.shell_history_index = max(0, self.shell_history_index - 1)
        self.shell_entry.delete(0, tk.END)
        self.shell_entry.insert(0, self.shell_history[self.shell_history_index])
        return "break"

    def recall_next_shell_command(self, _event: Optional[tk.Event] = None) -> str:
        if not self.shell_history:
            return "break"
        if self.shell_history_index is None:
            return "break"
        self.shell_history_index += 1
        self.shell_entry.delete(0, tk.END)
        if self.shell_history_index >= len(self.shell_history):
            self.shell_history_index = None
        else:
            self.shell_entry.insert(0, self.shell_history[self.shell_history_index])
        return "break"

    # ------------------------------------------------------------------
    # Running commands
    def run_editor_commands(self) -> None:
        if self.running:
            messagebox.showinfo("WarpShell", "Stop the active run before running a recipe.")
            return
        commands = self.editor_commands()
        if not commands:
            messagebox.showinfo("WarpShell", "The recipe editor has no runnable lines.")
            return
        prefix = "recipe-run"
        if self.editor_title_var.get().startswith("Profile: "):
            prefix = f"recipe-{safe_name(self.editor_title_var.get().removeprefix('Profile: '), 'profile')}"
        session_path = self.store.start(prefix=prefix)
        self.load_session(session_path, load_commands=False, show_summary=False)
        self.refresh_sessions(select_path=session_path)
        self.start_sequence(session_path, commands, self.editor_recipe_cwd, "recipe")

    def run_selected_tick(self) -> None:
        if self.running:
            messagebox.showinfo("WarpShell", "Stop the active run before running a timeline tick.")
            return
        if not self.current_session_path:
            messagebox.showinfo("WarpShell", "Load a session first.")
            return
        tick = self.selected_tick()
        if not tick:
            messagebox.showinfo("WarpShell", "Select a tick first.")
            return

        tick_no = int(tick.get("tick", 0))
        command = tick.get("command", "")
        cwd = self.execution_cwd_for_tick(tick)
        self.start_tick_rerun(self.current_session_path, tick, cwd, f"tick {tick_no}")

    def run_to_selected_tick(self) -> None:
        if self.running:
            messagebox.showinfo("WarpShell", "Stop the active run before running timeline ticks.")
            return
        if not self.current_session_path:
            messagebox.showinfo("WarpShell", "Load a session first.")
            return
        tick = self.selected_tick()
        if not tick:
            messagebox.showinfo("WarpShell", "Select a tick first.")
            return
        tick_no = int(tick.get("tick", 0))
        ticks = [t for t in self.current_session_data.get("ticks", []) if int(t.get("tick", -1)) <= tick_no]
        if not ticks:
            return
        cwd = ticks[0].get("cwd", os.getcwd()) if ticks else os.getcwd()
        first_tick_no = int(ticks[0].get("tick", 1))
        self.start_tick_range_rerun(self.current_session_path, ticks, cwd, f"ticks {first_tick_no}-{tick_no}")

    def on_delete_branch_event(self, _event: tk.Event) -> str:
        self.delete_selected_branch()
        return "break"

    def run_selected_profile(self) -> None:
        name = self.selected_profile_name()
        if not name:
            messagebox.showinfo("WarpShell", "Select a profile first.")
            return
        profile = self.profiles.get(name)
        if not profile:
            messagebox.showerror("WarpShell", f"Profile not found: {name}")
            return
        commands = [c for c in profile.get("commands", []) if c]
        if not commands:
            messagebox.showinfo("WarpShell", "This profile has no commands.")
            return
        cwd = profile.get("cwd") or os.getcwd()
        new_path = self.store.start(prefix=f"profile-{safe_name(name, 'profile')}")
        self.load_session(new_path, load_commands=False)
        self.refresh_sessions(select_path=new_path)
        self.start_sequence(new_path, commands, cwd, f"profile {name}")

    def on_run_profile_event(self, _event: tk.Event) -> None:
        self.run_selected_profile()

    def ensure_current_session(self) -> Path:
        if self.current_session_path:
            return self.current_session_path
        path = self.store.start(prefix="gui")
        self.load_session(path, load_commands=False)
        self.refresh_sessions(select_path=path)
        return path

    def start_sequence(
        self,
        session_path: Path,
        commands: List[str],
        cwd: str,
        label: str,
        clear_first: bool = True,
    ) -> None:
        if self.running:
            messagebox.showinfo("WarpShell", "A command run is already active.")
            return
        if self.replay_active:
            messagebox.showinfo("WarpShell", "Stop replay before running live commands.")
            return
        clean_commands = [cmd for cmd in commands if cmd.strip()]
        if not clean_commands:
            return
        if clear_first:
            self.clear_output()
        cwd = expand_runtime_path(cwd)
        self.running = True
        self.stop_event = threading.Event()
        halt_on_error = bool(self.halt_on_error_var.get())
        self.set_status(f"Running {label}...")
        thread = threading.Thread(
            target=self._run_sequence_worker,
            args=(session_path, clean_commands, cwd, os.environ.copy(), self.stop_event, halt_on_error, label),
            daemon=True,
        )
        thread.start()

    def start_tick_rerun(self, session_path: Path, tick: Dict[str, Any], cwd: str, label: str) -> None:
        if self.running:
            messagebox.showinfo("WarpShell", "A command run is already active.")
            return
        if self.replay_active:
            messagebox.showinfo("WarpShell", "Stop replay before running live commands.")
            return
        command = str(tick.get("command", "")).strip()
        if not command:
            return
        self.clear_output()
        self.running = True
        self.stop_event = threading.Event()
        halt_on_error = bool(self.halt_on_error_var.get())
        self.set_status(f"Running {label}...")
        thread = threading.Thread(
            target=self._rerun_tick_worker,
            args=(session_path, dict(tick), expand_runtime_path(cwd), os.environ.copy(), self.stop_event, halt_on_error),
            daemon=True,
        )
        thread.start()

    def start_tick_range_rerun(
        self,
        session_path: Path,
        ticks: List[Dict[str, Any]],
        cwd: str,
        label: str,
    ) -> None:
        if self.running:
            messagebox.showinfo("WarpShell", "A command run is already active.")
            return
        if self.replay_active:
            messagebox.showinfo("WarpShell", "Stop replay before running live commands.")
            return
        clean_ticks = [dict(tick) for tick in ticks if str(tick.get("command", "")).strip()]
        if not clean_ticks:
            return
        self.clear_output()
        self.running = True
        self.stop_event = threading.Event()
        halt_on_error = bool(self.halt_on_error_var.get())
        self.set_status(f"Running {label}...")
        thread = threading.Thread(
            target=self._rerun_tick_range_worker,
            args=(session_path, clean_ticks, expand_runtime_path(cwd), os.environ.copy(), self.stop_event, halt_on_error),
            daemon=True,
        )
        thread.start()

    def stop_run(self) -> None:
        if self.replay_active:
            if self.replay_stop_event:
                self.replay_stop_event.set()
            self.set_status("Stopping replay...")
            return
        if not self.running:
            self.set_status("No active run")
            return
        if self.stop_event:
            self.stop_event.set()
        proc = self.active_proc
        if proc and proc.poll() is None:
            try:
                proc.terminate()
            except Exception:
                pass
        self.set_status("Stopping...")

    def _run_sequence_worker(
        self,
        session_path: Path,
        commands: List[str],
        start_cwd: str,
        base_env: Dict[str, str],
        stop_event: threading.Event,
        halt_on_error: bool,
        label: str,
    ) -> None:
        cwd = start_cwd
        env = dict(base_env)
        self.output_queue.put(("running", True))
        self.output_queue.put(("status", f"Running {label}"))

        try:
            for command in commands:
                if stop_event.is_set():
                    self.output_queue.put(("output", "\n[warp-gui] stopped\n", "status"))
                    break
                command = command.strip()
                if not command:
                    continue

                tick_index = self._tick_count(session_path)
                tick = {
                    "tick": tick_index,
                    "timestamp": iso_now(),
                    "cwd": cwd,
                    "env": filtered_env(env, cwd),
                    "command": command,
                }
                self.output_queue.put(("output", f"\n[tick {tick_index:02}] $ {command}\n", "status"))

                if is_cd_command(command):
                    result = self._run_cd(command, cwd)
                    cwd = result.pop("cwd_after")
                    tick["cwd"] = cwd
                    tick.update(result)
                    self.store.append_tick(session_path, tick)
                    if halt_on_error and result.get("exit_code", 0) != 0:
                        self.output_queue.put(("output", "[warp-gui] halted on cd error\n", "stderr"))
                        break
                    continue

                result = self._run_process(command, cwd, env, stop_event)
                tick.update(result)
                self.store.append_tick(session_path, tick)

                if halt_on_error and result.get("exit_code", 0) != 0:
                    self.output_queue.put(
                        (
                            "output",
                            f"[warp-gui] halted on exit code {result.get('exit_code')}\n",
                            "stderr",
                        )
                    )
                    break
        finally:
            self.active_proc = None
            self.output_queue.put(("running", False))
            self.output_queue.put(("cwd", cwd))
            self.output_queue.put(("reload", str(session_path)))
            self.output_queue.put(("status", "Ready"))

    def _rerun_tick_worker(
        self,
        session_path: Path,
        original_tick: Dict[str, Any],
        cwd: str,
        base_env: Dict[str, str],
        stop_event: threading.Event,
        halt_on_error: bool,
    ) -> None:
        command = str(original_tick.get("command", "")).strip()
        tick_no = int(original_tick.get("tick", 0))
        env = dict(base_env)
        final_cwd = cwd
        self.output_queue.put(("running", True))
        self.output_queue.put(("status", f"Running tick {tick_no}"))
        self.output_queue.put(("output", f"\n[rerun tick {tick_no:02}] $ {command}\n", "status"))

        updated_tick = dict(original_tick)
        updated_tick.update(
            {
                "timestamp": iso_now(),
                "cwd": cwd,
                "env": filtered_env(env, cwd),
                "command": command,
            }
        )

        try:
            if is_cd_command(command):
                result = self._run_cd(command, cwd)
                final_cwd = result.pop("cwd_after")
                updated_tick["cwd"] = final_cwd
            else:
                result = self._run_process(command, cwd, env, stop_event)

            updated_tick.update(result)
            self.replace_session_tick(session_path, updated_tick)

            if halt_on_error and result.get("exit_code", 0) != 0:
                self.output_queue.put(
                    ("output", f"[warp-gui] tick rerun exited {result.get('exit_code')}\n", "stderr")
                )
        finally:
            self.active_proc = None
            self.output_queue.put(("running", False))
            self.output_queue.put(("cwd", final_cwd))
            self.output_queue.put(("reload", str(session_path)))
            self.output_queue.put(("status", "Ready"))

    def _rerun_tick_range_worker(
        self,
        session_path: Path,
        ticks_to_run: List[Dict[str, Any]],
        start_cwd: str,
        base_env: Dict[str, str],
        stop_event: threading.Event,
        halt_on_error: bool,
    ) -> None:
        cwd = start_cwd
        env = dict(base_env)
        self.output_queue.put(("running", True))
        self.output_queue.put(("status", "Running tick range"))

        try:
            for original_tick in ticks_to_run:
                if stop_event.is_set():
                    self.output_queue.put(("output", "\n[warp-gui] stopped\n", "status"))
                    break

                command = str(original_tick.get("command", "")).strip()
                tick_no = int(original_tick.get("tick", 0))
                self.output_queue.put(("output", f"\n[rerun tick {tick_no:02}] $ {command}\n", "status"))

                updated_tick = dict(original_tick)
                updated_tick.update(
                    {
                        "timestamp": iso_now(),
                        "cwd": cwd,
                        "env": filtered_env(env, cwd),
                        "command": command,
                    }
                )

                if is_cd_command(command):
                    result = self._run_cd(command, cwd)
                    cwd = result.pop("cwd_after")
                    updated_tick["cwd"] = cwd
                else:
                    result = self._run_process(command, cwd, env, stop_event)

                updated_tick.update(result)
                self.replace_session_tick(session_path, updated_tick)

                if halt_on_error and result.get("exit_code", 0) != 0:
                    self.output_queue.put(
                        ("output", f"[warp-gui] tick range halted on exit code {result.get('exit_code')}\n", "stderr")
                    )
                    break
        finally:
            self.active_proc = None
            self.output_queue.put(("running", False))
            self.output_queue.put(("cwd", cwd))
            self.output_queue.put(("reload", str(session_path)))
            self.output_queue.put(("status", "Ready"))

    def _run_cd(self, command: str, cwd: str) -> Dict[str, Any]:
        t0 = time.time()
        before = cwd
        try:
            after = resolve_cd(command, cwd)
            if not Path(after).exists():
                raise FileNotFoundError(after)
            stdout = f"[warp-gui] Changed directory:\n  from: {before}\n    to: {after}\n"
            self.output_queue.put(("output", stdout, "stdout"))
            return {
                "cwd_after": after,
                "stdout": stdout,
                "stderr": "",
                "exit_code": 0,
                "duration_sec": round(time.time() - t0, 6),
            }
        except Exception as exc:
            stderr = f"[warp-gui] cd failed: {exc}\n"
            self.output_queue.put(("output", stderr, "stderr"))
            return {
                "cwd_after": before,
                "stdout": "",
                "stderr": stderr,
                "exit_code": 1,
                "duration_sec": round(time.time() - t0, 6),
            }

    def _run_process(
        self,
        command: str,
        cwd: str,
        env: Dict[str, str],
        stop_event: threading.Event,
    ) -> Dict[str, Any]:
        t0 = time.time()
        stdout_chunks: List[str] = []
        stderr_chunks: List[str] = []

        try:
            proc = sp.Popen(
                command,
                shell=True,
                stdout=sp.PIPE,
                stderr=sp.PIPE,
                text=True,
                errors="replace",
                bufsize=1,
                cwd=cwd,
                env=env,
            )
        except Exception as exc:
            stderr = f"[warp-gui] failed to start: {exc}\n"
            self.output_queue.put(("output", stderr, "stderr"))
            return {
                "stdout": "",
                "stderr": stderr,
                "exit_code": 1,
                "duration_sec": round(time.time() - t0, 6),
            }

        self.active_proc = proc

        def reader(stream: Any, chunks: List[str], tag: str) -> None:
            while True:
                chunk = stream.read(1)
                if not chunk:
                    break
                chunks.append(chunk)
                self.output_queue.put(("output", chunk, tag))

        readers: List[threading.Thread] = []
        if proc.stdout:
            readers.append(threading.Thread(target=reader, args=(proc.stdout, stdout_chunks, "stdout"), daemon=True))
        if proc.stderr:
            readers.append(threading.Thread(target=reader, args=(proc.stderr, stderr_chunks, "stderr"), daemon=True))
        for reader_thread in readers:
            reader_thread.start()

        while proc.poll() is None:
            if stop_event.is_set():
                try:
                    proc.terminate()
                except Exception:
                    pass
                break
            time.sleep(0.05)

        exit_code = proc.wait()
        for reader_thread in readers:
            reader_thread.join(timeout=1.0)
        self.active_proc = None

        return {
            "stdout": "".join(stdout_chunks),
            "stderr": "".join(stderr_chunks),
            "exit_code": exit_code,
            "duration_sec": round(time.time() - t0, 6),
        }

    def _tick_count(self, session_path: Path) -> int:
        try:
            ticks = self.store.load(session_path).get("ticks", [])
            if not ticks:
                return 1
            return max(int(t.get("tick", 0)) for t in ticks) + 1
        except Exception:
            return 1

    # ------------------------------------------------------------------
    # Timeline navigation
    def replay_logs(self) -> None:
        if self.running:
            messagebox.showinfo("WarpShell", "Stop the active run before replaying saved logs.")
            return
        if self.replay_active:
            messagebox.showinfo("WarpShell", "A replay is already active.")
            return
        if not self.current_session_path:
            messagebox.showinfo("WarpShell", "Load a session first.")
            return

        ticks = list(self.current_session_data.get("ticks", []))
        if not ticks:
            messagebox.showinfo("WarpShell", "This session has no ticks to replay.")
            return

        selected = self.selected_tick()
        label = "session"
        if selected:
            selected_no = int(selected.get("tick", 0))
            ticks = [tick for tick in ticks if int(tick.get("tick", -1)) <= selected_no]
            label = f"through tick {selected_no}"

        self.clear_output()
        self.replay_active = True
        self.replay_stop_event = threading.Event()
        self.output_title_var.set("Replay Logs")
        self.set_activity_indicator("replay")
        self.set_status(f"Replaying saved logs {label}...")
        thread = threading.Thread(
            target=self._replay_logs_worker,
            args=(ticks, self.replay_stop_event, label),
            daemon=True,
        )
        thread.start()

    def _replay_logs_worker(
        self,
        ticks: List[Dict[str, Any]],
        stop_event: threading.Event,
        label: str,
    ) -> None:
        self.output_queue.put(("replay", True))
        self.output_queue.put(("output", f"[replay] Showing saved output only ({label}). No commands are executed.\n", "status"))
        try:
            for tick in ticks:
                if stop_event.is_set():
                    self.output_queue.put(("output", "\n[replay] stopped\n", "status"))
                    break
                tick_no = tick.get("tick", "")
                command = tick.get("command", "")
                try:
                    tick_label = f"{int(tick_no):02}"
                except (TypeError, ValueError):
                    tick_label = str(tick_no)
                self.output_queue.put(("output", f"\n[replay tick {tick_label}] $ {command}\n", "status"))
                if tick.get("stdout"):
                    self.output_queue.put(("output", tick["stdout"], "stdout"))
                if tick.get("stderr"):
                    self.output_queue.put(("output", tick["stderr"], "stderr"))
                if not tick.get("stdout") and not tick.get("stderr"):
                    self.output_queue.put(("output", "(no saved output)\n", "muted"))

                duration = tick.get("duration_sec") or 0
                delay = min(1.25, max(0.12, float(duration) if duration else 0.2))
                slept = 0.0
                while slept < delay:
                    if stop_event.is_set():
                        break
                    time.sleep(0.05)
                    slept += 0.05
        finally:
            self.output_queue.put(("replay", False))
            self.output_queue.put(("status", "Ready"))

    def select_relative_tick(self, delta: int) -> None:
        rows = list(self.timeline.get_children())
        if not rows:
            return
        selection = self.timeline.selection()
        if selection and selection[0] in rows:
            idx = rows.index(selection[0])
        else:
            idx = 0 if delta >= 0 else len(rows) - 1
        idx = max(0, min(len(rows) - 1, idx + delta))
        iid = rows[idx]
        self.timeline.selection_set(iid)
        self.timeline.focus(iid)
        self.timeline.see(iid)
        self.on_tick_select(tk.Event())

    def rewind_to_selected_tick(self) -> None:
        tick = self.selected_tick()
        if not tick:
            messagebox.showinfo("WarpShell", "Select a tick first.")
            return
        tick_no = int(tick.get("tick", 0))
        self.current_runtime_cwd = tick.get("cwd", self.current_runtime_cwd)
        self.clear_output()
        self.append_output(f"[warp-gui] Rewound view to tick {tick_no}\n", "status")
        for row in self.current_session_data.get("ticks", []):
            if int(row.get("tick", -1)) > tick_no:
                break
            self.append_output(f"[tick {row.get('tick'):02}] $ {row.get('command', '')}\n", "status")
            if row.get("stdout"):
                self.append_output(row["stdout"], "stdout")
            if row.get("stderr"):
                self.append_output(row["stderr"], "stderr")
        self.set_status(f"Rewound view to tick {tick_no}")

    # ------------------------------------------------------------------
    # Output plumbing
    def _poll_output_queue(self) -> None:
        try:
            while True:
                item = self.output_queue.get_nowait()
                kind = item[0]
                if kind == "output":
                    self.append_output(item[1], item[2])
                elif kind == "status":
                    self.set_status(item[1])
                elif kind == "running":
                    self.running = bool(item[1])
                    if self.running:
                        self.output_title_var.set("Live Execution")
                        self.set_activity_indicator("live")
                    elif not self.replay_active:
                        self.output_title_var.set("Output / Live Shell")
                        self.set_activity_indicator(None)
                elif kind == "replay":
                    self.replay_active = bool(item[1])
                    self.output_title_var.set("Replay Logs" if self.replay_active else "Output / Live Shell")
                    self.set_activity_indicator("replay" if self.replay_active else None)
                elif kind == "cwd":
                    self.set_runtime_cwd(item[1])
                elif kind == "reload":
                    path = Path(item[1])
                    if self.current_session_path and path.resolve() == self.current_session_path.resolve():
                        self.load_session(path, load_commands=False, show_summary=False)
                    self.refresh_sessions(select_path=path)
        except queue.Empty:
            pass
        self.after(60, self._poll_output_queue)

    def append_output(self, text: str, tag: str = "stdout") -> None:
        self.output.configure(state=tk.NORMAL)
        self.output.insert(tk.END, text, tag)
        self.output.see(tk.END)
        self.output.configure(state=tk.DISABLED)

    def clear_output(self) -> None:
        self.output.configure(state=tk.NORMAL)
        self.output.delete("1.0", tk.END)
        self.output.configure(state=tk.DISABLED)

    def set_status(self, text: str) -> None:
        self.status_var.set(text)

    def set_activity_indicator(self, mode: Optional[str]) -> None:
        if self.mode_indicator_canvas is None or self.mode_indicator_item is None:
            return
        if mode == "live":
            self.mode_indicator_canvas.itemconfigure(
                self.mode_indicator_item,
                fill="#d92d20",
                state=tk.NORMAL,
            )
        elif mode == "replay":
            self.mode_indicator_canvas.itemconfigure(
                self.mode_indicator_item,
                fill="#16a34a",
                state=tk.NORMAL,
            )
        else:
            self.mode_indicator_canvas.itemconfigure(self.mode_indicator_item, state=tk.HIDDEN)

    def set_runtime_cwd(self, cwd: str) -> None:
        self.current_runtime_cwd = str(cwd)
        self.cwd_var.set(f"cwd: {self.current_runtime_cwd}")
        if self.current_session_path:
            ticks = len(self.current_session_data.get("ticks", []))
            self.current_session_var.set(
                f"{self.current_session_path.name}  |  {ticks} ticks  |  cwd: {self.current_runtime_cwd}"
            )


def main() -> None:
    app = WarpGui()
    app.mainloop()


if __name__ == "__main__":
    main()
