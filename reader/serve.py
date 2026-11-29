"""Serve the reader on this PC only: `python reader/serve.py` -> http://localhost:8765

Google sign-in (Export > To Kindle / To Google Drive sending directly) needs a web origin; a page opened
as a file (file://) has none. The address must be one of the OAuth client's authorised JavaScript origins,
which is why the port is fixed. The server listens on 127.0.0.1 only, so the books in reader/library and
config.local.js are not reachable from other machines. Standard library only.
"""
from __future__ import annotations

import functools
import socket
import sys
import webbrowser
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

READER = Path(__file__).resolve().parent
PORT = 8765


class Handler(SimpleHTTPRequestHandler):
    extensions_map = {
        **SimpleHTTPRequestHandler.extensions_map,
        ".js": "text/javascript; charset=utf-8",
        ".css": "text/css; charset=utf-8",
        ".html": "text/html; charset=utf-8",
        ".json": "application/json; charset=utf-8",
        ".md": "text/markdown; charset=utf-8",
    }

    def end_headers(self) -> None:
        self.send_header("Cache-Control", "no-store")  # edits to the reader show up on reload
        super().end_headers()

    def log_message(self, fmt: str, *args) -> None:  # keep the console quiet
        pass


def main() -> None:
    url = f"http://localhost:{PORT}/"
    # Windows lets a second server bind the same port, so ask the port instead of relying on bind failing.
    try:
        socket.create_connection(("127.0.0.1", PORT), timeout=0.5).close()
        running = True
    except OSError:
        running = False
    if running:
        print(f"이미 켜져 있습니다: {url}")
        if "--no-open" not in sys.argv:
            webbrowser.open(url)
        return
    server = ThreadingHTTPServer(("127.0.0.1", PORT), functools.partial(Handler, directory=str(READER)))
    print(f"Markdown Reader: {url}  (Ctrl+C로 종료)")
    if "--no-open" not in sys.argv:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("종료")


if __name__ == "__main__":
    main()
