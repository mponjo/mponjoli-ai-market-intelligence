"""Entry point used by START.bat:  python -m app.run

- Binds to 127.0.0.1 by default.
- Writes run/app.pid and a random run/app.token so STOP.bat can shut down
  exactly this process (graceful, via a token-protected local endpoint).
- Refuses to start a second instance on the same port.
"""
from __future__ import annotations

import os
import secrets
import socket
import sys

import uvicorn

from app.config import RUN_DIR, settings
from app.main import create_app


def port_in_use(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.5)
        return s.connect_ex(("127.0.0.1", port)) == 0


def main() -> int:
    host = settings.host
    if host not in ("127.0.0.1", "localhost"):
        print(f"WARNING: APP_HOST={host} exposes the dashboard beyond this computer. Use 127.0.0.1.")
    if port_in_use(settings.port):
        print(f"Port {settings.port} is already in use - the application is probably already running.")
        return 2
    RUN_DIR.mkdir(exist_ok=True)
    pid_file, token_file = RUN_DIR / "app.pid", RUN_DIR / "app.token"
    token = secrets.token_urlsafe(24)
    pid_file.write_text(str(os.getpid()))
    token_file.write_text(token)
    app = create_app()
    app.state.shutdown_token = token
    server = uvicorn.Server(uvicorn.Config(app, host=host, port=settings.port, log_level="warning", access_log=False))
    app.state.server = server
    print(f"MPONJOLI AI Market Intelligence running at http://127.0.0.1:{settings.port}/  (close this window or run STOP.bat to stop)")
    try:
        server.run()
    finally:
        for f in (pid_file, token_file):
            try:
                f.unlink()
            except OSError:
                pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
