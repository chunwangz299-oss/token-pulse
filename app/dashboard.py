"""Offline Codex usage dashboard. Runs only on IPv4 loopback, without third-party modules."""
import sys

sys.dont_write_bytecode = True

import json
import secrets
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import usage_reader


PAGE = Path(__file__).resolve().parents[1] / "Token.html"
MARKER = '<script type="application/json" id="stats">'


def json_bytes(stats):
    # The same payload can be used inline or in a JSON response.
    return json.dumps(stats, ensure_ascii=True, allow_nan=False,
                      separators=(",", ":")).replace("<", r"\u003c").encode("ascii")


def render(template, stats):
    before, rest = template.split(MARKER, 1)
    after = rest[rest.index("</script>"):]
    return (before + MARKER).encode("utf-8") + json_bytes(stats) + after.encode("utf-8")


class LocalView(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        root = self.server.base
        if (self.headers.get("Host") != self.server.address or
                self.path not in (root, root + "stats", root + "snapshot") or
                self.headers.get("Sec-Fetch-Site") not in (None, "none", "same-origin")):
            self.send_error(404)
            return
        self.server.active = time.monotonic()
        is_data = self.path.endswith("/stats")
        try:
            result = usage_reader.collect()
            body = json_bytes(result) if is_data else render(self.server.template, result)
        except Exception:
            self.send_error(500, "Could not refresh local usage")
            return
        self.send_response(200)
        self.send_header("Content-Type", ("application/json" if is_data else "text/html") + "; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        if self.path.endswith("/snapshot"):
            name = time.strftime("Token-%Y%m%d-%H%M.html")
            self.send_header("Content-Disposition", f'attachment; filename="{name}"')
        self.end_headers()
        try:
            self.wfile.write(body)
        except (ConnectionError, TimeoutError):
            pass


class LocalServer(HTTPServer):
    allow_reuse_address = False

    def get_request(self):
        client, addr = super().get_request()
        client.settimeout(4)
        return client, addr


def serve(launch=True):
    with LocalServer(("127.0.0.1", 0), LocalView) as server:
        server.timeout = 2
        server.template = PAGE.read_text(encoding="utf-8")
        server.address = "127.0.0.1:" + str(server.server_port)
        server.base = "/" + secrets.token_urlsafe(18) + "/"
        url = "http://" + server.address + server.base
        print(url, flush=True)
        if launch:
            print("Keep this window open while viewing. Close it to stop.\n"
                  "The local viewer stops after 5 minutes without a connection.", flush=True)
            webbrowser.open(url)
        server.active = time.monotonic()
        while time.monotonic() - server.active < 300:
            server.handle_request()


if __name__ == "__main__":
    try:
        serve("--no-open" not in sys.argv)
    except KeyboardInterrupt:
        pass

