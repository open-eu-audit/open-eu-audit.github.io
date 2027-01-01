#!/usr/bin/env python3
"""
1-Click Local Website Preview for open-eu-audit collaborators.

Rebuilds the latest Community Notes consensus & site data, starts a local
static web server serving site/ (identical to GitHub Pages), and opens your browser.
"""

from __future__ import annotations

import argparse
import functools
import http.server
import socketserver
import sys
import threading
import webbrowser
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
SITE_DIR = ROOT_DIR / "site"
sys.path.insert(0, str(ROOT_DIR / "scripts"))

from build_consensus import rebuild_all  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="Preview the open-eu-audit GitHub Pages website locally.")
    parser.add_argument("--port", type=int, default=8080, help="Local port (default: 8080).")
    parser.add_argument("--no-browser", action="store_true", help="Do not auto-open the web browser.")
    args = parser.parse_args()

    print("Rebuilding latest consensus and website data...")
    rebuild_all()

    class QuietStaticHandler(http.server.SimpleHTTPRequestHandler):
        def __init__(self, *h_args, **h_kwargs):
            super().__init__(*h_args, directory=str(SITE_DIR), **h_kwargs)

        def log_message(self, format: str, *args) -> None:
            return  # keep local server fast under heavy concurrent traffic

    class ThreadedHTTPServer(http.server.ThreadingHTTPServer):
        allow_reuse_address = sys.platform != "win32"
        daemon_threads = True
        request_queue_size = 256

    with ThreadedHTTPServer(("127.0.0.1", args.port), QuietStaticHandler) as httpd:
        url = f"http://127.0.0.1:{args.port}/"
        print(f"\nopen-eu-audit local preview running at: {url}")
        print("Press Ctrl+C to stop.\n")
        if not args.no_browser:
            threading.Timer(0.6, lambda: webbrowser.open(url)).start()
        try:
            httpd.serve_forever()
        except KeyboardInterrupt:
            print("\nStopped local preview.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
