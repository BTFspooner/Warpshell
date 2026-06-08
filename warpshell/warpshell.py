# warpshell.py
from __future__ import annotations
import os, sys, time, subprocess as sp, threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, Any, TextIO

try:
    from session_store import SessionStore
except ImportError:
    sys.path.append(str(Path(__file__).parent.resolve()))
    from session_store import SessionStore


def iso_now() -> str:
    return datetime.now(timezone.utc).isoformat()


# Keep environment small & reproducible in the log
ENV_WHITELIST_PREFIXES = (
    "PATH", "HOME", "USER", "SHELL", "COMSPEC", "TMP", "TEMP", "PYTHONPATH"
)


def filtered_env(env: Dict[str, str]) -> Dict[str, str]:
    keep: Dict[str, str] = {}
    for k, v in env.items():
        if k in ENV_WHITELIST_PREFIXES or k.startswith(("LC_", "LANG")):
            keep[k] = v
    keep["PWD"] = os.getcwd()
    return keep


def next_tick_number(ticks: list[Dict[str, Any]]) -> int:
    if not ticks:
        return 1
    return max(int(t.get("tick", 0)) for t in ticks) + 1


def _tee_stream(src: TextIO, dst: TextIO, chunks: list[str]) -> None:
    while True:
        chunk = src.read(1)
        if not chunk:
            break
        chunks.append(chunk)
        dst.write(chunk)
        dst.flush()


def run_command(cmd: str) -> Dict[str, Any]:
    """Run a shell command, streaming output live while also capturing it."""
    t0 = time.time()
    proc = sp.Popen(
        cmd,
        shell=True,
        stdout=sp.PIPE,
        stderr=sp.PIPE,
        text=True,
        errors="replace",
        bufsize=1,
        cwd=os.getcwd(),  # remain in current working dir
    )
    stdout_chunks: list[str] = []
    stderr_chunks: list[str] = []
    assert proc.stdout is not None
    assert proc.stderr is not None

    stdout_thread = threading.Thread(
        target=_tee_stream,
        args=(proc.stdout, sys.stdout, stdout_chunks),
        daemon=True,
    )
    stderr_thread = threading.Thread(
        target=_tee_stream,
        args=(proc.stderr, sys.stderr, stderr_chunks),
        daemon=True,
    )
    stdout_thread.start()
    stderr_thread.start()

    return_code = proc.wait()
    stdout_thread.join()
    stderr_thread.join()

    dt = time.time() - t0
    return {
        "stdout": "".join(stdout_chunks),
        "stderr": "".join(stderr_chunks),
        "exit_code": return_code,
        "duration_sec": round(dt, 6),
    }


def main():
    store = SessionStore()
    argv = sys.argv[1:]
    if len(argv) >= 2 and argv[0] in ("--append", "-a"):
        session_path = Path(argv[1])
        if not session_path.exists():
            print(f"[WarpShell] Cannot append: {session_path} not found.")
            return
        data = store.load(session_path)
        tick_idx = next_tick_number(data.get("ticks", []))
        print(f"[WarpShell] Resuming session - {session_path} (starting at tick {tick_idx})")
    else:
        prefix = os.getenv("WARPSHELL_SESSION_PREFIX", "")
        session_path = store.start(prefix=prefix)
        tick_idx = 1
        print(f"[WarpShell] Recording session - {session_path}")

    try:
        while True:
            cmd = input("> ").strip()
            if not cmd:
                continue
            if cmd in ("exit", "quit", ":q"):
                print("[WarpShell] Bye.")
                break

            # Built-in: cd
            if cmd.lower().startswith("cd "):
                requested = cmd[3:].strip().strip('"')
                before = os.getcwd()
                stdout_msg = ""
                stderr_msg = ""
                exit_code = 0
                try:
                    os.chdir(requested)
                    after = os.getcwd()
                    stdout_msg = f"[WarpShell] Changed directory:\n  from: {before}\n    to: {after}\n"
                    print(f"[WarpShell] Changed directory to: {after}")
                except Exception as e:
                    stderr_msg = f"[WarpShell] cd failed: {e}\n"
                    print(f"[WarpShell] cd failed: {e}")
                    exit_code = 1

                tick = {
                    "tick": tick_idx,
                    "timestamp": iso_now(),
                    "cwd": os.getcwd(),
                    "env": filtered_env(dict(os.environ)),
                    "command": cmd,
                    "stdout": stdout_msg,
                    "stderr": stderr_msg,
                    "exit_code": exit_code,
                    "duration_sec": 0.0,
                }
                store.append_tick(session_path, tick)
                tick_idx += 1
                continue

            # Normal commands
            tick = {
                "tick": tick_idx,
                "timestamp": iso_now(),
                "cwd": os.getcwd(),
                "env": filtered_env(dict(os.environ)),
                "command": cmd,
            }

            result = run_command(cmd)
            tick.update(result)
            store.append_tick(session_path, tick)

            tick_idx += 1

    except KeyboardInterrupt:
        print("\n[WarpShell] Interrupted - session saved.")


if __name__ == "__main__":
    main()
