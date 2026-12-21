"""
Check that a packaged Stellar Theory Studio starts and can load its engines and bundled files.

Starts the app's local server (--browser --no-open), calls a few endpoints that import
every heavy engine and read bundled data, then stops it. Needs nothing installed beyond
Python itself, so it runs on the release build machines.

Usage:  python packaging/smoke_test.py "<path to the app executable>"
"""

from __future__ import annotations

import json
import socket
import subprocess
import sys
import time
import urllib.request


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def main() -> int:
    exe = sys.argv[1]
    port = free_port()
    base = f"http://127.0.0.1:{port}"

    def call(method: str, *args):
        req = urllib.request.Request(
            f"{base}/api/{method}",
            data=json.dumps({"args": list(args)}).encode(),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=120) as r:
            body = json.loads(r.read())
        if not body.get("ok"):
            raise RuntimeError(body)
        return body["result"]

    proc = subprocess.Popen([exe, "--browser", "--no-open", "--port", str(port)],
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    failures = 0
    try:
        deadline = time.time() + 120
        while True:
            try:
                urllib.request.urlopen(f"{base}/index.html", timeout=2).read()
                break
            except OSError:
                if proc.poll() is not None or time.time() > deadline:
                    print(proc.stdout.read() if proc.stdout else "")
                    print("FAIL  app did not start")
                    return 1
                time.sleep(0.5)

        checks = {
            "version": lambda: call("get_environment")["app_version"],
            "interface": lambda: len(urllib.request.urlopen(f"{base}/app.js", timeout=10).read()) > 0,
            "catalog example": lambda: bool(call("catalog_load_csv", "")["text"]),
            "rough mix (pedalboard)": lambda: bool(call("rough_mix_defaults")["factory_template"]),
            "audio to midi (librosa)": lambda: [b["id"] for b in call("a2m_capabilities")["backends"] if b["available"]],
            "parallax scenes": lambda: [p["id"] for p in call("parallax_get_presets")["presets"]],
            "midi transcriber": lambda: len(call("midi_list_instruments")["instruments"]),
            "pack generator": lambda: "ok" in call("pack_scan_catalog", ""),
            "midi out": lambda: "ports" in call("midi_out_list_ports"),
        }
        for name, check in checks.items():
            try:
                value = check()
                ok = bool(value)
            except Exception as exc:  # noqa: BLE001 - report every failure
                value, ok = exc, False
            failures += not ok
            print(f"{'PASS' if ok else 'FAIL'}  {name}: {value}")
    finally:
        proc.terminate()
        try:
            proc.wait(15)
        except subprocess.TimeoutExpired:
            proc.kill()
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
