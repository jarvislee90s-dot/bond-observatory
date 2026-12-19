from __future__ import annotations

import os
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

def main() -> int:
    if len(sys.argv) > 1 and sys.argv[1] == "mcp":
        from backend.app.mcp_server import main as mcp_main
        return mcp_main()
    import uvicorn

    from backend.app.db.bootstrap import bootstrap_cold_start
    from backend.app.main import create_app

    port = int(os.environ.get("BOND_OBS_PORT", "8765"))
    token = os.environ.get("BOND_OBS_TOKEN", "")
    if not 1024 < port <= 65535:
        raise ValueError("BOND_OBS_PORT must be an unprivileged valid TCP port")
    if len(token) < 32:
        raise ValueError("BOND_OBS_TOKEN must be injected with at least 32 characters")
    db_path = bootstrap_cold_start()
    holder = {}

    def shutdown():
        if holder.get("server"):
            holder["server"].should_exit = True

    app = create_app(db_path=db_path, local_token=token, on_shutdown=shutdown)
    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning", access_log=False, lifespan="off")
    server = uvicorn.Server(config)
    holder["server"] = server

    def watch_desktop_parent():
        parent = int(os.environ.get("BOND_OBS_PARENT_PID", "0"))
        if parent <= 0 or sys.platform == "win32":
            # Windows has no signal-0 probe: os.kill(parent, 0) would call
            # TerminateProcess instead of checking liveness. Parent exit there is
            # handled by the kill-on-close Job Objects created by the desktop shell.
            return
        while True:
            try:
                os.kill(parent, 0)
            except ProcessLookupError:
                server.should_exit = True
                # The desktop parent no longer exists. Give uvicorn a brief graceful-drain window,
                # then guarantee that a frozen extraction child cannot survive and lock the DB.
                time.sleep(0.5)
                os._exit(0)
            except PermissionError:
                pass
            time.sleep(0.1)

    threading.Thread(target=watch_desktop_parent, name="desktop-parent-watchdog", daemon=True).start()
    server.run()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
