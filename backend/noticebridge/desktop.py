"""Single-origin, unprivileged launcher for a reviewed live desktop build."""

import argparse
import secrets
import socket
import sys
import threading
import webbrowser
from pathlib import Path

from .desktop_policy import DesktopApp


def desktop_socket():
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        if sys.platform == "win32":
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        listener.bind(("127.0.0.1", 0))
        listener.listen(128)
        return listener
    except BaseException:
        listener.close()
        raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--frontend-dist", type=Path, required=True,
                        help="Explicit trusted desktop Vite output directory")
    args = parser.parse_args()
    return run_desktop(args.frontend_dist)


def run_desktop(frontend_dist: Path) -> int:
    import uvicorn
    from starlette.exceptions import HTTPException
    from starlette.staticfiles import StaticFiles

    from .api import app

    def make_static(root):
        static = StaticFiles(directory=root, html=True, follow_symlink=False)

        async def response(scope, receive, send):
            try:
                await static(scope, receive, send)
            except HTTPException as exc:
                if exc.status_code != 404:
                    raise
                await send({"type": "http.response.start", "status": 404, "headers": []})
                await send({"type": "http.response.body", "body": b""})

        return response
    with desktop_socket() as listener:
        port = listener.getsockname()[1]
        token = secrets.token_urlsafe(32)
        try:
            runtime = DesktopApp(frontend_dist, port, token, app, make_static)
        except (OSError, ValueError):
            print("Build and select a complete trusted desktop frontend directory.", file=sys.stderr)
            return 2
        server = uvicorn.Server(uvicorn.Config(
            runtime, host="127.0.0.1", port=port, access_log=False, proxy_headers=False,
            server_header=False, ws="none", limit_concurrency=32,
            loop="asyncio", http="h11", lifespan="on",
        ))

        # Fragment is not transmitted in HTTP URL or Referer. Do not log it.
        return _serve_with_browser_handoff(
            server, listener, f"http://127.0.0.1:{port}/#nb-session={token}",
        )


def _serve_with_browser_handoff(server, listener, launch_url: str) -> int:
    """Serve one session and require the browser handoff to succeed."""
    startup_done = threading.Event()
    browser_opened = threading.Event()

    def open_after_start():
        while not server.started:
            if startup_done.wait(0.05) or server.should_exit:
                return
        if startup_done.is_set() or server.should_exit:
            return
        try:
            opened = webbrowser.open(launch_url, new=1)
        except (OSError, webbrowser.Error):
            opened = False
        if opened:
            browser_opened.set()
        else:
            print("Could not open the system browser; desktop session stopped.", file=sys.stderr)
            server.should_exit = True

    handoff = threading.Thread(target=open_after_start, daemon=True)
    handoff.start()
    try:
        server.run(sockets=[listener])
    finally:
        startup_done.set()
        # A system opener may hang. Keep app shutdown bounded and do not turn
        # an unfinished handoff into a successful exit status.
        handoff.join(timeout=0.25)
    return 0 if server.started and browser_opened.is_set() else 2


if __name__ == "__main__":
    raise SystemExit(main())