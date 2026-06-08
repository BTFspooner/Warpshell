# replay.py
# WarpShell v0.7.7 — adds halt-on-error for live replay + clean cd handling + cwd restoration

from __future__ import annotations
import argparse, os, sys, time, json, subprocess as sp
from pathlib import Path
from typing import Dict, Any, List

try:
    from session_store import SessionStore
except ImportError:
    sys.path.append(str(Path(__file__).parent.resolve()))
    from session_store import SessionStore


# ---------------------------------------------------------------------
def human_session_title(path: Path) -> str:
    n = path.name.replace(".warp.json", "")
    if "_branch_tick" in n:
        base, rest = n.split("_branch_tick", 1)
        tick = rest.split("_", 1)[0]
        label = rest.split("_", 1)[1] if "_" in rest else "unnamed"
        return f"{base}  [BRANCH '{label}' @ tick {tick}]"
    return n


# ---------------------------------------------------------------------
def cmd_list(args):
    store = SessionStore()
    sessions = sorted(store.list_sessions())
    if not sessions:
        print("No sessions found in ~/.warp/sessions")
        return
    for p in sessions:
        data = store.load(p)
        ticks = len(data.get("ticks", []))
        meta = data.get("meta", {})
        start = meta.get("start_time", "?")
        print(f"{human_session_title(p)}  ticks={ticks}  started={start}")


# ---------------------------------------------------------------------
def cmd_replay(args):
    """Replay a recorded session showing logs OR re-executing commands."""
    store = SessionStore()
    session_path = resolve_session(args.session)
    print(f"[warp] Replaying session: {session_path}")
    data = store.load(session_path)
    ticks = data.get("ticks", [])
    if args.until is not None:
        ticks = [t for t in ticks if t["tick"] <= args.until]

    # --- Live execute mode ---
    if args.execute:
        print("[warp] (live replay mode — re-executing commands)")

        # Restore cwd from first tick if possible
        if ticks:
            first_cwd = ticks[0].get("cwd", os.getcwd())
            try:
                os.makedirs(first_cwd, exist_ok=True)
                os.chdir(first_cwd)
                print(f"[warp] Restored working directory - {first_cwd}")
            except Exception as e:
                print(f"[warp] Warning: could not restore starting cwd: {e}")

        for t in ticks:
            i = t["tick"]
            cmd = t["command"]
            print(f"\n[tick {i:02}] $ {cmd}")
            try:
                if cmd.lower().startswith("cd "):
                    new_dir = cmd[3:].strip().strip('"')
                    if not os.path.isabs(new_dir):
                        new_dir = os.path.join(os.getcwd(), new_dir)
                    os.makedirs(new_dir, exist_ok=True)
                    os.chdir(new_dir)
                    print(f"[warp] Changed directory to: {os.getcwd()}")
                else:
                    proc = sp.run(cmd, shell=True)
                    if proc.returncode != 0:
                        print(f"[warp] ERROR: command exited {proc.returncode} at tick {i}")
                        print("[warp] Halting live replay.")
                        return
            except Exception as e:
                print(f"[warp] ERROR running tick {i}: {e}")
                print("[warp] Halting live replay.")
                return

        print("\n[warp] Live replay completed successfully.")
        return

    # --- Historical (safe) replay ---
    print("[warp] (historical playback mode — showing saved logs)")
    for t in ticks:
        i = t["tick"]
        cmd = t["command"]
        out = t.get("stdout", "")
        err = t.get("stderr", "")
        dur = t.get("duration_sec", 0)
        print(f"\n[tick {i:02}] $ {cmd}")
        if out:
            print(out, end="")
        if err:
            print(err, end="", file=sys.stderr)
        if args.play and dur and args.speed > 0:
            time.sleep(min(2.0, max(0.0, dur / args.speed)))


# ---------------------------------------------------------------------
def cmd_rewind(args):
    """Rewind to a specific tick; optionally resume or branch."""
    store = SessionStore()
    session_path = resolve_session(args.session)
    data = store.load(session_path)
    ticks: List[Dict[str, Any]] = data.get("ticks", [])
    if not ticks:
        print("Session has no ticks.")
        return

    target = next((t for t in ticks if t["tick"] == args.tick), None)
    if target is None:
        print(f"No such tick: {args.tick}")
        return

    print(f"[warp] Rewinding to tick {args.tick} ({target['command']})")

    if args.branch:
        print("[warp] Preparing branch (commands only, historical output suppressed)")
        for t in ticks:
            if t["tick"] > args.tick:
                break
            print(f"[tick {t['tick']:02}] $ {t['command']}")
        print("[warp] Note: entering live branch — previous output hidden to avoid stale context]")
    else:
        print(f"[warp] Showing all commands up to tick {args.tick} (historical logs)")
        for t in ticks:
            if t["tick"] > args.tick:
                break
            print(f"[tick {t['tick']:02}] $ {t['command']}")
            if t.get("stdout"):
                print(t["stdout"], end="")
            if t.get("stderr"):
                print(t["stderr"], end="", file=sys.stderr)

    cwd = target.get("cwd", os.getcwd())
    env = os.environ.copy()
    env.update(target.get("env", {}))

    if args.branch:
        branch_name = args.branch or f"branch_{args.tick}"
        clean_stem = session_path.stem
        while clean_stem.endswith(".warp"):
            clean_stem = clean_stem[:-5]
        new_name = f"{clean_stem}_branch_tick{args.tick}_{branch_name}.warp.json"
        new_path = session_path.parent / new_name
        new_data = {"meta": data.get("meta", {}), "ticks": [t for t in ticks if t["tick"] <= args.tick]}
        new_path.write_text(json.dumps(new_data, indent=2))
        print(f"[warp] Forked new branch - {new_path}")

        warpshell_path = Path(__file__).parent / "warpshell.py"
        if not warpshell_path.exists():
            print(f"[warp] ERROR: warpshell.py not found at {warpshell_path}")
            return
        print(f"[warp] Launching new WarpShell on branch '{branch_name}'...")
        sp.call(["python", str(warpshell_path), "--append", str(new_path)], env=env, cwd=cwd)
        return

    if args.resume:
        warpshell_path = Path(__file__).parent / "warpshell.py"
        if not warpshell_path.exists():
            print(f"[warp] ERROR: warpshell.py not found at {warpshell_path}")
            return
        print(f"[warp] Resuming recording into same session after tick {args.tick}...")
        sp.call(["python", str(warpshell_path), "--append", str(session_path)], env=env, cwd=cwd)
        return

    print(f"[warp] CWD: {cwd}")
    shell = env.get("COMSPEC") or env.get("SHELL") or "cmd.exe"
    sp.call(shell, env=env, cwd=cwd)


# ---------------------------------------------------------------------
def resolve_session(name_or_path: str) -> Path:
    p = Path(name_or_path)
    if p.exists():
        return p
    base = name_or_path
    for suffix in [".warp.json", ".json", ".warp"]:
        while base.endswith(suffix):
            base = base[:-len(suffix)]
    normalized = base + ".warp.json"

    store = SessionStore()
    sessions = store.list_sessions()
    exact = [s for s in sessions if s.name == normalized or s.stem == base]
    if exact:
        return exact[-1]
    partial = [s for s in sessions if base in s.stem or base in s.name]
    if partial:
        return sorted(partial)[-1]
    raise SystemExit(f"Session not found: {name_or_path}")


# ---------------------------------------------------------------------
def build_parser():
    ap = argparse.ArgumentParser(prog="warp", description="WarpShell replay/rewind tools")
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub_list = sub.add_parser("list", help="List recorded sessions")
    sub_list.set_defaults(func=cmd_list)

    sub_replay = sub.add_parser("replay", help="Play back or execute a session")
    sub_replay.add_argument("session", help="Session file path or prefix")
    sub_replay.add_argument("--until", type=int, default=None)
    sub_replay.add_argument("--play", action="store_true")
    sub_replay.add_argument("--speed", type=float, default=1.0)
    sub_replay.add_argument("--execute", action="store_true", help="Actually re-execute the recorded commands live")
    sub_replay.set_defaults(func=cmd_replay)

    sub_rewind = sub.add_parser("rewind", help="Replay to tick, optionally resume or branch")
    sub_rewind.add_argument("session")
    sub_rewind.add_argument("tick", type=int)
    sub_rewind.add_argument("--resume", action="store_true")
    sub_rewind.add_argument("--branch", nargs="?", const="new")
    sub_rewind.set_defaults(func=cmd_rewind)

    return ap


# ---------------------------------------------------------------------
def main(argv=None):
    argv = argv or sys.argv[1:]
    ap = build_parser()
    args = ap.parse_args(argv)
    args.func(args)


if __name__ == "__main__":
    main()
