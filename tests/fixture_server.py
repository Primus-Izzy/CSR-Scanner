"""A local web site with known rendering behaviour, for tests and experiments.

Serves ``tests/fixtures/site`` plus a few dynamic routes on 127.0.0.1. Run it
standalone to look at the fixtures in a browser::

    python tests/fixture_server.py --port 8000
"""

from __future__ import annotations

import argparse
import datetime
import ipaddress
import json
import mimetypes
import ssl
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Dict, List, Optional
from urllib.parse import parse_qs, urlsplit

SITE_ROOT = Path(__file__).parent / "fixtures" / "site"

#: Paths whose HTML is sent without a charset in the Content-Type header.
NO_CHARSET_PATHS = ("/ssr-utf8/",)

CONSENT_PAGE = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><title>Before you continue</title></head>
<body><main><h1>Before you continue</h1>
<p>We use cookies and data to deliver and maintain our services, measure audience engagement and show
personalised advertising. Select Accept all to agree, or Reject all to decline.</p>
<form method="post" action="/consent-wall-server/"><button name="consent" value="1">Accept all</button>
<button name="consent" value="0">Reject all</button></form></main></body></html>"""

ERROR_PAGE = """<!DOCTYPE html><html><head><title>{code}</title></head>
<body><h1>Error {code}</h1><p>The fixture server returned HTTP {code} on purpose.</p></body></html>"""

DEPARTURES = {
    "title": "Departures from Central Station",
    "intro": "Live departures for the next hour, updated every minute by the station control room.",
    "departures": [
        {"time": "10:02", "destination": "Brighton", "platform": 4},
        {"time": "10:09", "destination": "Cambridge", "platform": 9},
        {"time": "10:15", "destination": "Oxford via Reading", "platform": 2},
        {"time": "10:21", "destination": "Gatwick Airport", "platform": 5},
        {"time": "10:34", "destination": "Canterbury West", "platform": 7},
        {"time": "10:47", "destination": "Portsmouth Harbour", "platform": 1},
    ],
    "note": "Please allow extra time to reach platforms nine to twelve while the lifts are being repaired.",
}

_WORDS = (
    "harbour garden library market river station bakery museum orchard bridge valley meadow lantern "
    "castle festival workshop village coastline mountain forest journal teacher painter engineer"
).split()


def generated_page(number: int) -> str:
    """Pages for batch tests: SSR, CSR shell or hydrated SSR, by number."""
    words = " ".join(_WORDS[(number + i) % len(_WORDS)] for i in range(60))
    title = f"Generated page {number}"
    kind = number % 3
    if kind == 0:
        body = f"<main><h1>{title}</h1><p>{words}</p><p>Reference number {number}.</p></main>"
        return f"<!DOCTYPE html><html><head><title>{title}</title></head><body>{body}</body></html>"
    if kind == 1:
        script = (
            "document.getElementById('root').innerHTML = '<h1>" + title + "</h1><p>" + words +
            "</p><p>Reference number " + str(number) + ".</p>';"
        )
        return (
            f"<!DOCTYPE html><html><head><title>{title}</title></head><body><div id=\"root\"></div>"
            f"<script>{script}</script></body></html>"
        )
    data = json.dumps({"props": {"pageProps": {"n": number}}, "page": "/many", "buildId": "gen"})
    return (
        f"<!DOCTYPE html><html><head><title>{title}</title></head><body><div id=\"__next\"><main>"
        f"<h1>{title}</h1><p>{words}</p><p>Reference number {number}.</p></main></div>"
        f"<script id=\"__NEXT_DATA__\" type=\"application/json\">{data}</script></body></html>"
    )


class FixtureServer:
    """Threaded HTTP(S) server for the fixture site."""

    def __init__(
        self,
        host: str = "127.0.0.1",
        port: int = 0,
        certfile: Optional[str] = None,
        keyfile: Optional[str] = None,
    ) -> None:
        self.requests: List[Dict[str, object]] = []
        self.robots_txt: Optional[str] = None
        self.robots_status = 200
        self.counters: Dict[str, int] = {}
        self._lock = threading.Lock()
        self._stop = threading.Event()
        handler = _make_handler(self)
        self.httpd = ThreadingHTTPServer((host, port), handler)
        self.httpd.daemon_threads = True
        self.scheme = "http"
        if certfile:
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            context.load_cert_chain(certfile, keyfile)
            self.httpd.socket = context.wrap_socket(self.httpd.socket, server_side=True)
            self.scheme = "https"
        self.host, self.port = self.httpd.server_address[:2]
        self._thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    def start(self) -> "FixtureServer":
        self._thread.start()
        return self

    def stop(self) -> None:
        self._stop.set()
        self.httpd.shutdown()
        self.httpd.server_close()

    def url(self, path: str = "/", host: Optional[str] = None) -> str:
        return f"{self.scheme}://{host or self.host}:{self.port}{path}"

    def log(self, entry: Dict[str, object]) -> None:
        with self._lock:
            self.requests.append(entry)

    def hits(self, path: str) -> List[Dict[str, object]]:
        with self._lock:
            return [r for r in self.requests if r["path"] == path]

    def count(self, key: str) -> int:
        with self._lock:
            self.counters[key] = self.counters.get(key, 0) + 1
            return self.counters[key]

    def sleep(self, seconds: float) -> None:
        self._stop.wait(seconds)


def _make_handler(server: FixtureServer):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *args: object) -> None:  # keep test output quiet
            pass

        def _send(self, status: int, body: bytes, content_type: str, headers: Optional[Dict[str, str]] = None) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            for name, value in (headers or {}).items():
                self.send_header(name, value)
            self.end_headers()
            if self.command != "HEAD":
                try:
                    self.wfile.write(body)
                except (BrokenPipeError, ConnectionResetError):
                    pass

        def _html(self, status: int, html: str, headers: Optional[Dict[str, str]] = None) -> None:
            self._send(status, html.encode("utf-8"), "text/html; charset=utf-8", headers)

        def do_HEAD(self) -> None:
            self.do_GET()

        def do_GET(self) -> None:  # noqa: C901 - a router
            parts = urlsplit(self.path)
            path, query = parts.path, parse_qs(parts.query)
            server.log(
                {
                    "time": time.monotonic(),
                    "path": path,
                    "query": parts.query,
                    "host": self.headers.get("Host", ""),
                    "user_agent": self.headers.get("User-Agent", ""),
                }
            )
            if path == "/robots.txt" and server.robots_txt is not None:
                return self._send(server.robots_status, server.robots_txt.encode(), "text/plain")
            if path == "/robots.txt" and server.robots_status != 200:
                return self._send(server.robots_status, b"", "text/plain")
            if path.startswith("/status/"):
                code = int(path.rsplit("/", 1)[-1])
                return self._html(code, ERROR_PAGE.format(code=code))
            if path == "/slow":
                server.sleep(float(query.get("s", ["5"])[0]))
                return self._serve_file("/ssr/")
            if path in ("/hang.js", "/hang.png"):
                server.sleep(60)
                return self._send(200, b"", "application/javascript")
            if path == "/flaky":
                key = query.get("key", ["default"])[0]
                fail = int(query.get("fail", ["1"])[0])
                if server.count(f"flaky:{key}") <= fail:
                    return self._html(503, ERROR_PAGE.format(code=503))
                return self._serve_file("/ssr/")
            if path == "/throttled":
                key = query.get("key", ["default"])[0]
                if server.count(f"throttled:{key}") == 1:
                    return self._html(429, ERROR_PAGE.format(code=429), {"Retry-After": "1"})
                return self._serve_file("/ssr/")
            if path == "/redirect":
                return self._send(301, b"", "text/html", {"Location": "/ssr/"})
            if path == "/redirect-loop":
                return self._send(302, b"", "text/html", {"Location": "/redirect-loop"})
            if path == "/redirect-private":
                return self._send(302, b"", "text/html", {"Location": "/private/page.html"})
            if path == "/api/departures":
                server.sleep(0.8)
                return self._send(200, json.dumps(DEPARTURES).encode(), "application/json")
            if path == "/file.pdf":
                return self._send(200, b"%PDF-1.4\n%fixture\n", "application/pdf")
            if path == "/consent-wall-server/":
                return self._html(200, CONSENT_PAGE)
            if path.startswith("/many/"):
                return self._html(200, generated_page(int(path.rsplit("/", 1)[-1] or 0)))
            return self._serve_file(path)

        def _serve_file(self, path: str) -> None:
            target = (SITE_ROOT / path.lstrip("/")).resolve()
            if SITE_ROOT.resolve() not in target.parents and target != SITE_ROOT.resolve():
                return self._html(404, ERROR_PAGE.format(code=404))
            if target.is_dir():
                if not path.endswith("/"):
                    return self._send(301, b"", "text/html", {"Location": path + "/"})
                target = target / "index.html"
            if not target.is_file():
                return self._html(404, ERROR_PAGE.format(code=404))
            content_type = mimetypes.guess_type(str(target))[0] or "application/octet-stream"
            if target.suffix == ".js":
                content_type = "text/javascript"
            if content_type.startswith("text/") and not path.startswith(NO_CHARSET_PATHS):
                content_type += "; charset=utf-8"
            self._send(200, target.read_bytes(), content_type)

    return Handler


def make_self_signed_cert(directory: Path) -> tuple:
    """Write a throwaway self-signed certificate for 127.0.0.1 and localhost."""
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID

    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "csr-scanner test")])
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(minutes=5))
        .not_valid_after(now + datetime.timedelta(days=1))
        .add_extension(
            x509.SubjectAlternativeName(
                [x509.DNSName("localhost"), x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]
            ),
            critical=False,
        )
        .sign(key, hashes.SHA256())
    )
    certfile = directory / "cert.pem"
    keyfile = directory / "key.pem"
    certfile.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    keyfile.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    return str(certfile), str(keyfile)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()
    server = FixtureServer(port=args.port).start()
    print(f"Serving fixtures on {server.url('/')} (Ctrl-C to stop)")
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        server.stop()


if __name__ == "__main__":
    main()
