#!/usr/bin/env python3
"""
Stellar Theory Studio — Unified Desktop Application
====================================================
Launches all Stellar Theory tools inside a single native desktop window via
pywebview (using macOS WebKit / Windows Edge WebView2), with an optional
`--browser` dev mode when pywebview is not installed.

Usage:
    python3 stellar_studio/main.py
    python3 stellar_studio/main.py --browser
"""

from __future__ import annotations

import argparse
import functools
import http.server
import json
import sys
import threading
import webbrowser
from pathlib import Path

# Ensure sibling stellar_common and stellar_studio are importable when run directly
_STUDIO_DIR = Path(__file__).resolve().parent
_ROOT_DIR = _STUDIO_DIR.parent
for _p in (str(_ROOT_DIR), str(_STUDIO_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from api.bridge import StudioBridge  # noqa: E402

# A packaged app keeps the folder layout of the repo inside its bundle (see packaging/).
_BUNDLE_DIR = Path(getattr(sys, "_MEIPASS", "")) if getattr(sys, "frozen", False) else None
UI_DIR = (_BUNDLE_DIR / "stellar_studio" / "ui") if _BUNDLE_DIR else (_STUDIO_DIR / "ui")


def _make_browser_handler(bridge: StudioBridge, ui_dir: Path):
    class StudioRequestHandler(http.server.SimpleHTTPRequestHandler):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, directory=str(ui_dir), **kwargs)

        def log_message(self, format, *args):  # noqa: A002
            pass

        def _is_same_origin_json(self) -> bool:
            """
            Accept only JSON calls made by our own page. The Host check stops DNS rebinding, the
            Origin check stops other sites, and requiring JSON forces browsers to ask permission
            (a CORS preflight, which this server never grants) before any cross-site request.
            """
            port = self.server.server_address[1]
            host = (self.headers.get("Host") or "").lower()
            if host not in (f"127.0.0.1:{port}", f"localhost:{port}"):
                return False
            origin = self.headers.get("Origin")
            if origin is not None and origin.lower() != f"http://{host}":
                return False
            content_type = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
            return content_type == "application/json"

        def do_POST(self):
            if not self._is_same_origin_json():
                self.send_error(403, "Forbidden")
                return
            if not self.path.startswith("/api/"):
                self.send_error(404, "Unknown endpoint")
                return
            method_name = self.path[len("/api/") :].strip("/")
            if method_name.startswith("_") or not hasattr(bridge, method_name):
                self.send_error(404, f"Unknown API method: {method_name}")
                return
            length = int(self.headers.get("Content-Length", "0") or "0")
            raw = self.rfile.read(length) if length > 0 else b"{}"
            try:
                body = json.loads(raw.decode("utf-8"))
                args = body.get("args", [])
                if not isinstance(args, list):
                    args = [args]
                result = getattr(bridge, method_name)(*args)
                payload = json.dumps({"ok": True, "result": result}).encode("utf-8")
                self.send_response(200)
            except Exception as exc:
                payload = json.dumps({"ok": False, "error": str(exc)}).encode("utf-8")
                self.send_response(500)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

    return StudioRequestHandler


def run_browser_mode(bridge: StudioBridge, port: int = 0, open_browser: bool = True) -> None:
    handler_cls = _make_browser_handler(bridge, UI_DIR)
    server = http.server.ThreadingHTTPServer(("127.0.0.1", port), handler_cls)
    actual_port = server.server_address[1]
    url = f"http://127.0.0.1:{actual_port}/index.html"
    print(f"Stellar Theory Studio (browser mode): {url}")
    print("Press Ctrl+C to stop.")
    if open_browser:
        threading.Timer(0.25, functools.partial(webbrowser.open, url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


def run_desktop_mode(bridge: StudioBridge, debug: bool = False) -> None:
    try:
        import webview
    except ImportError:
        print(
            "pywebview is not installed yet.\n"
            "Install it with:  pip install pywebview\n"
            "Or preview in your browser right now with:  python3 stellar_studio/main.py --browser"
        )
        sys.exit(1)

    window = webview.create_window(
        title="Stellar Theory Studio",
        url=str(UI_DIR / "index.html"),
        js_api=bridge,
        width=1180,
        height=780,
        min_size=(940, 620),
        background_color="#1E2025",
    )
    bridge.attach_window(window)
    # Private mode (pywebview's default) forgets saved settings, such as the Guitar Tools
    # layout and the MIDI Transcriber composer name, every time the app closes.
    from stellar_common import user_data_dir

    webview.start(debug=debug, private_mode=False, storage_path=str(user_data_dir() / "webview"))


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Launch Stellar Theory Studio.")
    parser.add_argument(
        "--browser",
        action="store_true",
        help="Run a local server and open the UI in your default web browser instead of pywebview.",
    )
    parser.add_argument("--port", type=int, default=0, help="Port for --browser mode (default: auto).")
    parser.add_argument("--debug", action="store_true", help="Enable webview developer tools.")
    parser.add_argument("--no-open", action="store_true", help="With --browser, start the server without opening a browser.")
    args = parser.parse_args(argv)

    bridge = StudioBridge()
    if args.browser:
        run_browser_mode(bridge, port=args.port, open_browser=not args.no_open)
    else:
        run_desktop_mode(bridge, debug=args.debug)


if __name__ == "__main__":
    main()
