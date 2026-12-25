"""Check a review sample in the browser: one text at a time, OK or Not OK, with a note.

Serves a page on this computer only and writes each answer straight to the sample file from
``review_descriptions select-sample``, so it can be stopped and started again at any time.
"""

import argparse
import json
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

from .review_descriptions import VERDICTS, ReviewError, read_sample

PAGE = Path(__file__).with_name("review_sample_page.html")


def save_answer(path: Path, name: str, verdict: str | None, note: str | None) -> None:
    """Set one name's verdict and note, leaving everything else in the file as it is."""
    if verdict not in (None, *VERDICTS):
        raise ReviewError(f"Unknown verdict {verdict!r}")
    sample = read_sample(path)  # read again, so edits made in an editor meanwhile are kept
    entry = next((r for r in sample if r["name"] == name), None)
    if entry is None:
        raise ReviewError(f"{name} is not in {path}")
    entry["verdict"], entry["note"] = verdict, (note or "").strip() or None
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(sample, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temp.replace(path)


def make_server(path: Path, port: int) -> HTTPServer:
    class Handler(BaseHTTPRequestHandler):
        def _send(self, status: int, content_type: str, body: str) -> None:
            data = body.encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", f"{content_type}; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)

        def _from_this_page(self) -> bool:
            """Other websites open in the browser must not be able to read or change the file."""
            host = self.headers.get("Host", "")
            # Any port: a port forwarded over SSH may have another number on the other side.
            return host.partition(":")[0] in ("127.0.0.1", "localhost") and (
                self.headers.get("Origin", f"http://{host}") == f"http://{host}"
            )

        def _answer(self, action) -> None:
            if not self._from_this_page():
                self._send(403, "text/plain", "Forbidden")
                return
            try:
                self._send(200, "application/json", json.dumps(action()))
            except (ReviewError, OSError, ValueError, KeyError) as e:
                self._send(400, "text/plain", str(e))

        def do_GET(self) -> None:
            if self.path == "/":
                self._send(200, "text/html", PAGE.read_text(encoding="utf-8"))
            elif self.path == "/sample":
                self._answer(lambda: read_sample(path))
            else:
                self._send(404, "text/plain", "Not found")

        def do_POST(self) -> None:
            body = self.rfile.read(int(self.headers.get("Content-Length", 0)))

            def save():
                answer = json.loads(body)
                save_answer(path, answer["name"], answer["verdict"], answer["note"])

            self._answer(save)

        def log_message(self, *args) -> None:
            pass

    return HTTPServer(("127.0.0.1", port), Handler)


def main() -> None:
    parser = argparse.ArgumentParser(description="Check a review sample in the browser")
    parser.add_argument("--sample", type=Path, required=True, help="File written by select-sample")
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    try:
        read_sample(args.sample)
        server = make_server(args.sample, args.port)
    except (ReviewError, OSError) as e:
        parser.exit(1, f"{e}\n")
    url = f"http://127.0.0.1:{args.port}/"
    print(f"Open {url} to check {args.sample}. Press Ctrl+C to stop.", flush=True)
    webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
