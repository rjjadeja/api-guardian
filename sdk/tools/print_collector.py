"""Print every batch an SDK sends, to see exactly what leaves an application.

    python print_collector.py [--port 8083]

It accepts any ingestion key and stores nothing.
"""

from __future__ import annotations

import argparse
import gzip
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class Handler(BaseHTTPRequestHandler):
    def do_POST(self) -> None:
        body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        if self.headers.get("Content-Encoding") == "gzip":
            body = gzip.decompress(body)
        batch = json.loads(body)
        print(json.dumps(batch, indent=2), flush=True)
        answer = {
            "batch_id": batch["batch_id"],
            "accepted": len(batch["events"]),
            "rejected": 0,
            "ignored_fields": 0,
            "errors": [],
        }
        payload = json.dumps(answer).encode()
        self.send_response(202)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, *_: object) -> None:
        pass


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8083)
    port = parser.parse_args().port
    print(f"Listening on http://localhost:{port}", flush=True)
    ThreadingHTTPServer(("127.0.0.1", port), Handler).serve_forever()
