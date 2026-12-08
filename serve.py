#!/usr/bin/env python3
"""
Year Wrap, served locally so the scan runs from the page.

    python serve.py              # http://127.0.0.1:8787
    python serve.py --port 9000
    python serve.py --no-open    # don't open a browser

Serves the deck and four endpoints the page uses:

    GET  /api/status    is there data yet, and what are the defaults
    POST /api/scan      start a scan   {year, redact, subs:{id:usd}}
    GET  /api/progress  how far along  {state, phase, done, total}
    GET  /api/data      the finished payload

Binds to localhost only. The scan reads local session files and makes no
network calls of its own.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import threading
import traceback
import urllib.error
import urllib.request
import webbrowser
from http.server import HTTPServer, SimpleHTTPRequestHandler
from socketserver import ThreadingMixIn

import wrap as scanner

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(HERE, "wrap-data.json")
MAX_BODY = 64 * 1024

# One scan at a time; the page polls /api/progress while it runs.
state = {"state": "idle", "phase": "", "done": 0, "total": 0, "error": None, "finished_at": None}
lock = threading.Lock()


def available_years():
    """Years the page can offer, from this year back to the oldest on disk."""
    now = dt.date.today().year
    oldest = now
    codex = os.path.expanduser("~/.codex/sessions")
    if os.path.isdir(codex):
        for name in os.listdir(codex):
            if name.isdigit():
                oldest = min(oldest, int(name))
    return list(range(now, min(oldest, now - 2) - 1, -1))


def do_scan(years, redact, subs):
    def progress(phase, done, total):
        state.update(phase=phase, done=done, total=total)

    try:
        state.update(state="running", phase="starting", done=0, total=0, error=None)
        data = scanner.run(years=years, redact=redact, subs=subs, progress=progress)
        scanner.write(data, DATA)
        state.update(state="done", phase="done", finished_at=dt.datetime.now().isoformat(timespec="seconds"))
    except Exception as exc:
        traceback.print_exc()
        state.update(state="error", error=f"{type(exc).__name__}: {exc}")
    finally:
        lock.release()


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *a, **kw):
        super().__init__(*a, directory=HERE, **kw)

    def log_message(self, fmt, *args):
        if "/api/progress" not in (self.path or ""):
            super().log_message(fmt, *args)

    def send_json(self, obj, code=200):
        body = json.dumps(obj).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path.startswith("/api/status"):
            has = os.path.exists(DATA)
            return self.send_json({
                "ok": True,
                "has_data": has,
                "generated_at": (
                    dt.datetime.fromtimestamp(os.path.getmtime(DATA)).isoformat(timespec="seconds")
                    if has else None
                ),
                "years": available_years(),
                "providers": [
                    {"id": pid, "label": meta["label"], "default_sub": meta["default_sub"]}
                    for pid, meta in scanner.PROVIDERS.items()
                ],
                "scanning": state["state"] == "running",
            })
        if self.path.startswith("/api/progress"):
            return self.send_json(state)
        if self.path.startswith("/api/data"):
            if not os.path.exists(DATA):
                return self.send_json({"ok": False, "error": "no data yet"}, 404)
            with open(DATA, encoding="utf-8") as fh:
                return self.send_json(json.load(fh))
        if self.path.startswith("/api/"):
            return self.send_json({"ok": False, "error": "unknown endpoint"}, 404)
        if self.path.startswith("/wrap-data.js") and not os.path.exists(DATA):
            # A fresh clone has no scan yet; answer with a stub so the page
            # loads its example year instead of logging a 404.
            body = b"/* no scan yet: press 'run the scan' on the first card */\n"
            self.send_response(200)
            self.send_header("Content-Type", "application/javascript")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            return self.wfile.write(body)
        return super().do_GET()

    def do_POST(self):
        if not self.path.startswith("/api/scan"):
            return self.send_json({"ok": False, "error": "unknown endpoint"}, 404)

        length = int(self.headers.get("Content-Length") or 0)
        if length > MAX_BODY:
            return self.send_json({"ok": False, "error": "request too large"}, 413)
        try:
            req = json.loads(self.rfile.read(length) or b"{}")
        except Exception:
            return self.send_json({"ok": False, "error": "bad JSON"}, 400)
        if not isinstance(req, dict):
            return self.send_json({"ok": False, "error": "bad request"}, 400)

        # Everything below is parsed into typed values; nothing from the
        # request reaches a shell or a path.
        year = req.get("year")
        if year in (None, "", "all"):
            years = None
        else:
            try:
                years = {int(year)}
            except (TypeError, ValueError):
                return self.send_json({"ok": False, "error": "year must be a number or 'all'"}, 400)

        subs = {}
        for pid, value in (req.get("subs") or {}).items():
            if pid in scanner.PROVIDERS:
                try:
                    subs[pid] = max(0.0, float(value))
                except (TypeError, ValueError):
                    pass

        if not lock.acquire(blocking=False):
            return self.send_json({"ok": False, "error": "a scan is already running"}, 409)

        threading.Thread(
            target=do_scan, args=(years, bool(req.get("redact")), subs), daemon=True
        ).start()
        return self.send_json({"ok": True})


class Server(ThreadingMixIn, HTTPServer):
    daemon_threads = True
    # Windows reads SO_REUSEADDR as permission to share a live port rather
    # than as TIME_WAIT cleanup, so a second copy would bind alongside the
    # first and serve nothing. Taking a held port has to fail there.
    allow_reuse_address = os.name != "nt"


def ours(host, port):
    """Is a Year Wrap server already answering here?"""
    try:
        with urllib.request.urlopen(
            "http://%s:%d/api/status" % (host, port), timeout=1.5
        ) as r:
            return "has_data" in json.loads(r.read().decode("utf-8"))
    except Exception:
        return False


def bind(host, port):
    """The port asked for, or the next one free. Something else holding 8787
    is not a reason to show somebody a stack trace and ask them for a number."""
    err = None
    for p in range(port, port + 12):
        try:
            return Server((host, p), Handler), p
        except OSError as exc:
            err = exc
    raise SystemExit("  No free port in %d-%d: %s" % (port, port + 11, err))


def main():
    ap = argparse.ArgumentParser(description="Serve Year Wrap on localhost.")
    ap.add_argument("--port", type=int, default=8787)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--no-open", action="store_true")
    args = ap.parse_args()

    # Already serving: show that page instead of starting a rival that cannot
    # bind. Double-clicking the launcher twice should open the deck, not an
    # error about an address in use.
    if ours(args.host, args.port):
        url = f"http://{args.host}:{args.port}/"
        print()
        print(f"  Year Wrap is already running at {url}")
        print("  Opening it. You can close this window; the other one serves.")
        print()
        if not args.no_open:
            webbrowser.open(url)
        return

    srv, port = bind(args.host, args.port)
    url = f"http://{args.host}:{port}/"
    if port != args.port:
        print()
        print(f"  Port {args.port} was busy, so this is on {port} instead.")
    print(f"\n  Year Wrap   {url}")
    print(f"  serving     {HERE}")
    print(f"  data        {'ready' if os.path.exists(DATA) else 'none yet, the page scans by itself'}")
    print("  stop        ctrl-c, or just close this window\n")
    if not args.no_open:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\n  stopped")


if __name__ == "__main__":
    main()
