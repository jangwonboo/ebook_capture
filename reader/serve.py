"""Serve the reader on this PC only: `python reader/serve.py` -> http://localhost:8765

Google sign-in (Export > To Kindle / To Google Drive sending directly) needs a web origin; a page opened
as a file (file://) has none. The address must be one of the OAuth client's authorised JavaScript origins,
which is why the port is fixed. The server listens on 127.0.0.1 only, so the books in reader/library and
config.local.js are not reachable from other machines. Standard library only.
"""
from __future__ import annotations

import functools
import json
import socket
import ssl
import sys
import urllib.error
import urllib.request
import webbrowser
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

READER = Path(__file__).resolve().parent
PORT = 8765
ORIGINS = {f"http://localhost:{PORT}", f"http://127.0.0.1:{PORT}"}
GMAIL_UPLOAD = "https://gmail.googleapis.com/upload/gmail/v1/users/me/messages/send?uploadType=media"
MAX_MAIL = 36 * 1024 * 1024  # Gmail takes messages up to 35MB
# Certificates are checked as usual. Only the extra RFC 5280 strictness that Python 3.13 turned on is
# switched off, because company proxies often re-sign traffic with a root that fails it.
TLS = ssl.create_default_context()
TLS.verify_flags &= ~getattr(ssl, "VERIFY_X509_STRICT", 0)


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

    def do_POST(self) -> None:
        """POST /api/gmail-send: pass a ready-made mail (message/rfc822) on to Gmail's upload address.

        A page cannot read that address's error replies (no CORS header on them), so big mails go
        through here. Nothing is stored; the Google token comes from the page with each request.
        """
        if self.path.split("?")[0] != "/api/gmail-send":
            self.send_error(404)
            return
        origin = self.headers.get("Origin", "")
        token = self.headers.get("Authorization", "")
        length = int(self.headers.get("Content-Length") or 0)
        if origin not in ORIGINS or not token.startswith("Bearer ") or not 0 < length <= MAX_MAIL:
            self.reply(400, {"error": {"message": "bad request to the local relay"}})
            return
        request = urllib.request.Request(GMAIL_UPLOAD, data=self.rfile.read(length), method="POST",
                                         headers={"Authorization": token, "Content-Type": "message/rfc822"})
        try:
            with urllib.request.urlopen(request, timeout=120, context=TLS) as response:
                self.reply(response.status, json.loads(response.read() or b"{}"))
        except urllib.error.HTTPError as error:
            try:
                body = json.loads(error.read() or b"{}")
            except ValueError:
                body = {"error": {"message": f"Gmail {error.code}"}}
            self.reply(error.code, body)
        except (urllib.error.URLError, OSError) as error:
            self.reply(502, {"error": {"message": f"local relay could not reach Gmail: {error}"}})

    def reply(self, status: int, body: dict) -> None:
        data = json.dumps(body).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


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
