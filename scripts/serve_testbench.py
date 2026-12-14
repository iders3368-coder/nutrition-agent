"""Serve the local testbench without browser caching.

This is a development-only static server. Front-end fixes must be visible after a
normal refresh, even when the browser still has the old 127.0.0.1:8080 URL.
"""

from __future__ import annotations

import argparse
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


NO_CACHE_HEADERS = (
    ("Cache-Control", "no-store, max-age=0"),
    ("Pragma", "no-cache"),
    ("Expires", "0"),
)


class NoCacheHandler(SimpleHTTPRequestHandler):
    def end_headers(self) -> None:
        for name, value in NO_CACHE_HEADERS:
            self.send_header(name, value)
        super().end_headers()


def main() -> int:
    parser = argparse.ArgumentParser(description="Serve testbench with caching disabled")
    parser.add_argument("--bind", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8080)
    parser.add_argument("--directory", type=Path, default=Path("testbench"))
    args = parser.parse_args()

    handler = partial(NoCacheHandler, directory=str(args.directory.resolve()))
    server = ThreadingHTTPServer((args.bind, args.port), handler)
    print(f"Serving {args.directory.resolve()} on http://{args.bind}:{server.server_port}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
