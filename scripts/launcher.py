"""Helper used by START.bat / STOP.bat (keeps the batch files simple and safe).

    python scripts/launcher.py running          exit 0 if OUR app answers on the port
    python scripts/launcher.py wait [seconds]   wait until /api/health answers
    python scripts/launcher.py stop             graceful shutdown of THIS app only
    python scripts/launcher.py mt5              report whether the MT5 terminal process is running
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from app.config import RUN_DIR, load_settings  # noqa: E402

settings = load_settings()
BASE = f"http://127.0.0.1:{settings.port}"
# never route local requests through a system proxy
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _get(path: str, timeout: float = 2.0):
    with _OPENER.open(BASE + path, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def running() -> bool:
    try:
        return bool(_get("/api/health").get("ok"))
    except Exception:
        return False


def wait(seconds: float) -> bool:
    end = time.time() + seconds
    while time.time() < end:
        if running():
            return True
        time.sleep(1)
    return False


def _pid_alive(pid: int) -> bool:
    if os.name == "nt":
        out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"], capture_output=True, text=True).stdout
        return str(pid) in out and "python" in out.lower()
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def stop() -> int:
    pid_file = RUN_DIR / "app.pid"
    token_file = RUN_DIR / "app.token"
    if not pid_file.exists():
        print("MPONJOLI AI is not running (no run/app.pid).")
        return 0
    pid = int(pid_file.read_text().strip() or 0)
    token = token_file.read_text().strip() if token_file.exists() else ""
    try:
        req = urllib.request.Request(BASE + "/api/shutdown", data=b"{}", method="POST",
                                     headers={"Content-Type": "application/json", "X-Shutdown-Token": token})
        _OPENER.open(req, timeout=5).read()
        print("Shutdown requested...")
    except Exception as exc:
        print(f"Graceful shutdown request failed ({exc}).")
    for _ in range(15):
        if not _pid_alive(pid):
            break
        time.sleep(1)
    if _pid_alive(pid):
        # only ever kill the exact PID this application recorded (a python process)
        print(f"Forcing stop of process {pid}.")
        if os.name == "nt":
            subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True)
        else:
            os.kill(pid, 9)
    for f in (pid_file, token_file):
        try:
            f.unlink()
        except OSError:
            pass
    print("MPONJOLI AI stopped.")
    return 0


def mt5_running() -> bool:
    if os.name != "nt":
        return False
    out = subprocess.run(["tasklist", "/FI", "IMAGENAME eq terminal64.exe", "/NH"], capture_output=True, text=True).stdout
    return "terminal64.exe" in out.lower()


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "running":
        sys.exit(0 if running() else 1)
    if cmd == "wait":
        sys.exit(0 if wait(float(sys.argv[2]) if len(sys.argv) > 2 else 40) else 1)
    if cmd == "stop":
        sys.exit(stop())
    if cmd == "mt5":
        ok = mt5_running()
        print("MT5 terminal is running" if ok else "MT5 terminal (terminal64.exe) is not running")
        sys.exit(0 if ok else 1)
    if cmd == "port":
        print(settings.port)
        sys.exit(0)
    print(__doc__)
    sys.exit(2)
