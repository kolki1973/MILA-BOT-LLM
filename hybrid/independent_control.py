"""Bounded local cockpit commands and snapshots of already-written save files."""
import fcntl
import json
import os
import re
import secrets
import shutil
import stat
import tempfile
import time
from pathlib import Path

RUN = re.compile(r"[0-9a-f]{16}")
ACTIONS = {"pause", "resume", "stop"}


def highest_backup(root):
    return max((int(m[1]) for p in root.iterdir()
                if (m := re.fullmatch(r"BAK([0-9]+)", p.name))), default=0)


def backup_latest(root, game, guard=lambda: True):
    """Copy only the native save, never request an autosave or touch the source."""
    with (root / ".backup.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        for _ in range(5):
            candidates = [p for p in game.glob("*.cs") if p.is_file() and not p.is_symlink()]
            if len(candidates) != 1:
                raise ValueError("Kein eindeutiger gespeicherter Spielstand vorhanden.")
            source = candidates[0]
            try:
                before = source.stat()
                data = source.read_bytes()
                second = source.read_bytes()
                after = source.stat()
            except FileNotFoundError:
                continue
            if (data and data == second and (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns)
                    == (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns)):
                break
            time.sleep(.06)
        else:
            raise ValueError("Spielstand wird gerade geschrieben. Bitte erneut versuchen.")
        if not guard():
            raise ValueError("Spiel wurde gewechselt. Bitte erneut versuchen.")
        while True:
            dest = root / f"BAK{highest_backup(root)+1}"
            try:
                dest.mkdir(mode=0o700)
                break
            except FileExistsError:
                continue
        try:
            with (dest/source.name).open("xb") as out:
                out.write(data)
                out.flush()
                os.fsync(out.fileno())
        except BaseException:
            shutil.rmtree(dest)
            raise
        return {"backup": dest.name, "bytes": len(data), "saved_at": before.st_mtime}


def queue_command(game, run, action):
    if not isinstance(run, str) or not RUN.fullmatch(run) or not isinstance(action,str) or action not in ACTIONS:
        raise ValueError("Ungültiger Steuerbefehl.")
    directory = game / ("mila_bridge_" + run)
    st = directory.lstat()
    if not stat.S_ISDIR(st.st_mode) or st.st_uid != os.getuid() or stat.S_IMODE(st.st_mode) != 0o700:
        raise ValueError("Spiel nicht steuerbar.")
    request = {"id": secrets.token_hex(8), "action": action, "run": run}
    fd, path = tempfile.mkstemp(prefix=".ui-", dir=directory)
    try:
        with os.fdopen(fd,"w") as out:
            json.dump(request,out)
        # Atomic publication without replacing a pending command.
        os.link(path, directory/"ui-command.json")
    finally:
        Path(path).unlink(missing_ok=True)
    return request


def take_command(directory, run):
    path = directory/"ui-command.json"
    try:
        obj = json.loads(path.read_text())
    except FileNotFoundError:
        return None
    except (OSError,ValueError):
        path.unlink(missing_ok=True)
        return None
    path.unlink(missing_ok=True)
    if (isinstance(obj,dict) and obj.get("run")==run and isinstance(obj.get("action"),str) and obj["action"] in ACTIONS
            and isinstance(obj.get("id"),str) and RUN.fullmatch(obj["id"])):
        return obj
    return None
