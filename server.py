#!/usr/bin/env python3
"""PDF → ChordPro importer provider (Chordrrific provider protocol v0, see Provider2.md).

Wraps the bundled PDF-only copy of the convert-doc-chord pipeline:
extract() -> align() -> song_to_chordpro(). Any uploaded file is saved to a
temporary directory (never under its original name), converted, and the
temporary storage is removed on every path.

Environment variables:
  PROVIDER_TOKEN   bearer token (required)
  HOST             bind address (default 127.0.0.1)
  PORT             bind port (default 8099)
  BASE_PATH        optional path prefix for the base URL (default empty)
"""

from __future__ import annotations

import hmac
import json
import os
import re
import sys
import tempfile
from email.message import Message
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from converter import align, extract, song_to_chordpro

HOST = os.environ.get("HOST", "127.0.0.1")
PORT = int(os.environ.get("PORT", "8099"))
TOKEN = os.environ.get("PROVIDER_TOKEN", "")
BASE_PATH = os.environ.get("BASE_PATH", "").rstrip("/")
MAX_BODY_BYTES = 20 * 1024 * 1024
MAX_CONTENT_CHARS = 200_000

DISCOVERY = {
    "name": "PDF ChordPro Converter",
    "auth": {"versions": [0]},
    "types": {"importer": {"versions": [0], "file": {"versions": [0]}}},
}
FORMATS = {"formats": [{"id": "pdf", "extensions": [".pdf"], "mediaTypes": ["application/pdf"]}]}


class ConvertError(Exception):
    """Conversion failed; carries the HTTP status and plain-text message."""

    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.message = message


def match_route(path: str) -> tuple[str | None, set[str]]:
    routes = {
        f"{BASE_PATH}/api": ("discovery", {"GET"}),
        f"{BASE_PATH}/api/auth/v0": ("auth", {"GET"}),
        f"{BASE_PATH}/api/health/v0": ("health", {"GET"}),
        f"{BASE_PATH}/api/importer/file/v0/formats": ("formats", {"GET"}),
        f"{BASE_PATH}/api/importer/file/v0/convert": ("convert", {"POST"}),
    }
    return routes.get(path, (None, set()))


def parse_multipart(body: bytes, content_type: str) -> list[tuple[str, bytes]]:
    """Return (field_name, payload) for every part of a multipart/form-data body."""
    message = Message()
    message["content-type"] = content_type
    boundary = message.get_param("boundary")
    if not boundary:
        return []
    if isinstance(boundary, tuple):
        boundary = boundary[2]
    delimiter = b"--" + boundary.encode("latin-1", "replace")
    parts: list[tuple[str, bytes]] = []
    for chunk in body.split(delimiter)[1:]:
        if chunk.startswith(b"--"):
            break
        if chunk.startswith(b"\r\n"):
            chunk = chunk[2:]
        elif chunk.startswith(b"\n"):
            chunk = chunk[1:]
        else:
            continue
        if b"\r\n\r\n" in chunk:
            raw_headers, payload = chunk.split(b"\r\n\r\n", 1)
        elif b"\n\n" in chunk:
            raw_headers, payload = chunk.split(b"\n\n", 1)
        else:
            continue
        if payload.endswith(b"\r\n"):
            payload = payload[:-2]
        elif payload.endswith(b"\n"):
            payload = payload[:-1]
        disposition = ""
        for line in raw_headers.split(b"\n"):
            line = line.rstrip(b"\r")
            if line.lower().startswith(b"content-disposition:"):
                disposition = line.split(b":", 1)[1].decode("latin-1").strip()
        name = re.search(r'name="([^"]*)"', disposition, re.IGNORECASE)
        if name is None:
            name = re.search(r"name=([^;]+)", disposition, re.IGNORECASE)
        if name is None:
            continue
        parts.append((name.group(1).strip(), payload))
    return parts


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "PdfImporter/1.0"
    sys_version = ""

    def do_GET(self) -> None:
        self._dispatch("GET")

    def do_POST(self) -> None:
        self._dispatch("POST")

    def do_PUT(self) -> None:
        self._dispatch("PUT")

    def do_DELETE(self) -> None:
        self._dispatch("DELETE")

    def do_PATCH(self) -> None:
        self._dispatch("PATCH")

    def _dispatch(self, method: str) -> None:
        route, methods = match_route(self.path.split("?", 1)[0])
        if route is None:
            return self._text(404, "Not found")
        if method not in methods:
            return self._text(405, "Method not allowed", {"Allow": ", ".join(sorted(methods))})
        if route in {"auth", "health", "formats", "convert"} and not self._authorized():
            headers = {"WWW-Authenticate": "Bearer"}
            close = method == "POST"
            if close:
                headers["Connection"] = "close"
            return self._text(401, "Unauthorized", headers, close=close)
        if route == "discovery":
            return self._json(200, DISCOVERY)
        if route == "auth":
            return self._send(204)
        if route == "health":
            return self._send(204)
        if route == "formats":
            return self._json(200, FORMATS)
        if route == "convert":
            return self._convert()

    def _convert(self) -> None:
        content_type = self.headers.get("Content-Type", "")
        if "multipart/form-data" not in content_type.lower():
            return self._text(400, "Content-Type must be multipart/form-data", close=True)
        body, error = self._read_body()
        if error is not None:
            status, message = error
            return self._text(status, message, close=True)
        files = [payload for name, payload in parse_multipart(body, content_type) if name == "file"]
        if not files:
            return self._text(400, "Missing file field 'file'")
        if len(files) > 1:
            return self._text(400, "Expected exactly one file field 'file'")
        if not files[0]:
            return self._text(400, "Empty file")
        if not files[0].startswith(b"%PDF-"):
            return self._text(415, "Not a PDF file")

        try:
            content, warnings = self._convert_pdf(files[0])
        except ConvertError as exc:
            return self._text(exc.status, exc.message)
        return self._json(200, {"content": content, "warnings": warnings})

    def _convert_pdf(self, data: bytes) -> tuple[str, list[str]]:
        """Convert PDF bytes to (content, warnings); raise ConvertError on failure."""
        with tempfile.TemporaryDirectory(prefix="pdf-import-") as tmp:
            path = os.path.join(tmp, "upload.pdf")
            with open(path, "wb") as handle:
                handle.write(data)
            try:
                layout = extract(path)
            except Exception as exc:  # corrupt, encrypted, unreadable...
                raise ConvertError(422, f"Unreadable PDF ({type(exc).__name__})") from exc
            if not any(line.tokens for line in layout.lines):
                raise ConvertError(422, "No extractable text in PDF")
            try:
                song = align(layout)
                content = song_to_chordpro(song)
            except Exception as exc:
                raise ConvertError(422, f"Cannot convert PDF ({type(exc).__name__})") from exc
        if not content.strip():
            raise ConvertError(502, "Converter produced empty output")
        if len(content) > MAX_CONTENT_CHARS:
            raise ConvertError(502, "Converter produced oversized output")
        if re.search(r"\{new_song", content, re.IGNORECASE):
            raise ConvertError(502, "Converter produced multiple songs")
        return content, list(song.warnings)

    def _read_body(self) -> tuple[bytes, tuple[int, str] | None]:
        if self.headers.get("Content-Length") is None:
            if self.headers.get("Transfer-Encoding", "").lower() == "chunked":
                return b"", (411, "Content-Length required")
            return b"", None
        try:
            length = int(self.headers.get("Content-Length", ""))
        except ValueError:
            return b"", (400, "Invalid Content-Length")
        if length < 0:
            return b"", (400, "Invalid Content-Length")
        if length > MAX_BODY_BYTES:
            return b"", (413, "File too large")
        return self.rfile.read(length), None

    def _authorized(self) -> bool:
        parts = self.headers.get("Authorization", "").split(None, 1)
        if len(parts) != 2 or parts[0].lower() != "bearer":
            return False
        return hmac.compare_digest(parts[1].encode("utf-8"), TOKEN.encode("utf-8"))

    def _send(
        self,
        status: int,
        body: bytes = b"",
        content_type: str | None = None,
        extra: dict[str, str] | None = None,
        close: bool = False,
    ) -> None:
        if close:
            self.close_connection = True
        self.send_response(status)
        if content_type is not None:
            self.send_header("Content-Type", content_type)
        if status != 204:
            self.send_header("Content-Length", str(len(body)))
        if close:
            self.send_header("Connection", "close")
        for key, value in (extra or {}).items():
            self.send_header(key, value)
        self.end_headers()
        if body:
            self.wfile.write(body)

    def _json(self, status: int, payload: object) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self._send(status, body, "application/json; charset=utf-8")

    def _text(
        self,
        status: int,
        message: str,
        extra: dict[str, str] | None = None,
        close: bool = False,
    ) -> None:
        self._send(
            status, (message + "\n").encode("utf-8"), "text/plain; charset=utf-8", extra, close
        )


def main() -> None:
    if not TOKEN:
        sys.exit("PROVIDER_TOKEN is required")
    server = ThreadingHTTPServer((HOST, PORT), Handler)
    prefix = BASE_PATH or ""
    print(f"PDF ChordPro importer listening on http://{HOST}:{PORT}{prefix}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
