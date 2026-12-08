#!/usr/bin/env python3
"""Local web UI for svg_creator: drop/choose a screenshot, tweak, download SVG.

Usage: python server.py [--port 8000]   then open http://127.0.0.1:8000

Security model: binds to 127.0.0.1 only. The trace endpoint takes a raw
image body with a non-form Content-Type, so cross-site pages cannot post to
it without a CORS preflight (which is never granted); the Host header is
checked to block DNS-rebinding. Uploads are size-, format- and pixel-bounded
and never written to disk.
"""
import argparse
import io
import json
import re
import threading
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from PIL import Image

from svg_creator import HEX_COLOR, trace

MAX_UPLOAD_BYTES = 15 * 1024 * 1024
ALLOWED_FORMATS = {"PNG", "JPEG", "WEBP", "GIF", "BMP"}
Image.MAX_IMAGE_PIXELS = 30_000_000  # Pillow raises on anything ~2x larger: decompression-bomb guard
TRACE_SLOTS = threading.BoundedSemaphore(2)  # tracing is CPU-bound; shed load beyond this

STATIC_DIR = Path(__file__).with_name("static")
STATIC = {  # fixed allow-list: no path handling, so no traversal
    "/": ("index.html", "text/html; charset=utf-8"),
    "/app.css": ("app.css", "text/css; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
}
SECURITY_HEADERS = {
    "Content-Security-Policy": "default-src 'self'; img-src 'self' blob: data:; "
                               "object-src 'none'; base-uri 'none'; frame-ancestors 'none'",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-store",
}


class BadRequest(ValueError):
    pass


def parse_options(query: str) -> dict:
    q = {k: v[-1] for k, v in parse_qs(query).items()}

    def int_in(name, lo, hi, default):
        raw = q.get(name, "")
        if raw == "":
            return default
        if not re.fullmatch(r"\d{1,4}", raw) or not lo <= int(raw) <= hi:
            raise BadRequest(f"{name} must be {lo}-{hi}")
        return int(raw)

    invert = {"auto": None, "true": True, "false": False}.get(q.get("invert", "auto"), "bad")
    if invert == "bad":
        raise BadRequest("invert must be auto, true or false")
    color = q.get("color") or None
    if color is not None and not HEX_COLOR.match(color):
        raise BadRequest("color must look like #1a2b3c")
    label = q.get("label", "Logo")[:100] or "Logo"
    return {
        "threshold": int_in("threshold", 0, 255, None),
        "invert": invert,
        "color": color,
        "colors": int_in("colors", 1, 8, 1),
        "scale": int_in("scale", 1, 8, 4),
        "speckle": int_in("speckle", 0, 1000, 20),
        "crop": q.get("crop", "true") != "false",
        "label": label,
    }


class Handler(BaseHTTPRequestHandler):
    server_version = "svg_creator"
    sys_version = ""

    def _send(self, status, body: bytes, ctype: str, extra=None):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        for k, v in {**SECURITY_HEADERS, **(extra or {})}.items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _error(self, status, msg):
        self._send(status, json.dumps({"error": msg}).encode(), "application/json")

    def _host_ok(self):
        port = self.server.server_address[1]
        if self.headers.get("Host") in {f"127.0.0.1:{port}", f"localhost:{port}"}:
            return True
        self._error(HTTPStatus.MISDIRECTED_REQUEST, "unexpected Host header")
        return False

    def do_GET(self):
        if not self._host_ok():
            return
        entry = STATIC.get(urlsplit(self.path).path)
        if entry is None:
            return self._error(HTTPStatus.NOT_FOUND, "not found")
        self._send(HTTPStatus.OK, (STATIC_DIR / entry[0]).read_bytes(), entry[1])

    def do_POST(self):
        if not self._host_ok():
            return
        url = urlsplit(self.path)
        if url.path != "/api/trace":
            return self._error(HTTPStatus.NOT_FOUND, "not found")
        if self.headers.get("Content-Type") != "application/octet-stream":
            return self._error(HTTPStatus.UNSUPPORTED_MEDIA_TYPE, "send the image as application/octet-stream")
        try:
            length = int(self.headers.get("Content-Length", ""))
        except ValueError:
            return self._error(HTTPStatus.LENGTH_REQUIRED, "Content-Length required")
        if not 0 < length <= MAX_UPLOAD_BYTES:
            self.close_connection = True  # don't read an oversized body
            return self._error(HTTPStatus.REQUEST_ENTITY_TOO_LARGE,
                               f"image must be under {MAX_UPLOAD_BYTES // 1024 // 1024} MB")
        try:
            opts = parse_options(url.query)
        except BadRequest as e:
            return self._error(HTTPStatus.BAD_REQUEST, str(e))
        body = self.rfile.read(length)

        if not TRACE_SLOTS.acquire(blocking=False):
            return self._error(HTTPStatus.SERVICE_UNAVAILABLE, "busy, try again in a moment")
        try:
            with Image.open(io.BytesIO(body)) as img:
                if img.format not in ALLOWED_FORMATS:
                    return self._error(HTTPStatus.UNSUPPORTED_MEDIA_TYPE,
                                       "use a PNG, JPEG, WebP, GIF or BMP image")
                svg = trace(img, **opts)
        except ValueError as e:  # includes our "no foreground found" hint
            return self._error(HTTPStatus.UNPROCESSABLE_ENTITY, str(e))
        except (OSError, Image.DecompressionBombError):
            return self._error(HTTPStatus.UNPROCESSABLE_ENTITY, "unsupported, corrupt or too large image")
        finally:
            TRACE_SLOTS.release()
        self._send(HTTPStatus.OK, svg.encode(), "image/svg+xml")


def make_server(port: int) -> ThreadingHTTPServer:
    return ThreadingHTTPServer(("127.0.0.1", port), Handler)


def main():
    ap = argparse.ArgumentParser(description="Local web UI for svg_creator")
    ap.add_argument("--port", type=int, default=8000)
    srv = make_server(ap.parse_args().port)
    print(f"svg_creator UI on http://127.0.0.1:{srv.server_address[1]}  (Ctrl+C to stop)")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()


if __name__ == "__main__":
    main()
