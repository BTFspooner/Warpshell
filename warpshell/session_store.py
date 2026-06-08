# session_store.py
# Lightweight JSON-backed session storage for WarpShell.
# Stores sessions at ~/.warp/sessions by default.

from __future__ import annotations
import json
import os
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Any, Optional

DEFAULT_HOME = Path(os.path.expandvars(os.getenv("WARPSHELL_HOME", "~/.warp"))).expanduser()
DEFAULT_ROOT = DEFAULT_HOME / "sessions"
DEFAULT_ROOT.mkdir(parents=True, exist_ok=True)

def iso_now() -> str:
    return datetime.now(timezone.utc).isoformat()

def new_session_filename(prefix: str = "", root: Path = DEFAULT_ROOT) -> Path:
    ts = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
    name = f"{prefix + '-' if prefix else ''}{ts}.warp.json"
    return root / name

@dataclass
class SessionMeta:
    shell: str = "WarpShell V2 Alpha"
    start_time: str = field(default_factory=iso_now)
    platform: str = field(default_factory=lambda: os.name)

@dataclass
class Session:
    meta: SessionMeta
    ticks: List[Dict[str, Any]] = field(default_factory=list)

class SessionStore:
    def __init__(self, root: Optional[Path] = None):
        self.root = Path(root) if root else DEFAULT_ROOT
        self.root.mkdir(parents=True, exist_ok=True)

    def start(self, prefix: str = "") -> Path:
        """Create a new empty session file and return its path."""
        path = new_session_filename(prefix, self.root)
        sess = Session(meta=SessionMeta(), ticks=[])
        self._write(path, sess)
        return path

    def append_tick(self, session_path: Path | str, tick: Dict[str, Any]) -> None:
        session_path = Path(session_path)
        data = self._read(session_path)
        data["ticks"].append(tick)
        self._raw_write(session_path, data)

    def list_sessions(self) -> List[Path]:
        return sorted(self.root.glob("*.warp.json"))

    def load(self, session_path: Path | str) -> Dict[str, Any]:
        return self._read(Path(session_path))

    # ---- internals ----
    def _write(self, path: Path, session: Session) -> None:
        obj = {"meta": session.meta.__dict__, "ticks": session.ticks}
        self._raw_write(path, obj)

    def _read(self, path: Path) -> Dict[str, Any]:
        with open(path, "r", encoding="utf-8-sig") as f:
            return json.load(f)

    def _raw_write(self, path: Path, obj: Dict[str, Any]) -> None:
        tmp = path.with_suffix(".tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(obj, f, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
