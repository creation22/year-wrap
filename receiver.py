#!/usr/bin/env python3
"""
The other side: a reference server that takes shared wraps and serves them.

    python receiver.py                 # http://127.0.0.1:8900
    python receiver.py --port 80 --host 0.0.0.0 --base https://your-domain

Point a Year Wrap at it and sharing starts working:

    YEARWRAP_SHARE_URL=http://127.0.0.1:8900/api/wrap python serve.py

Three routes:

    POST /api/wrap          store a wrap, answer {id, url, key}
    POST /api/wrap/delete   take one down again  {id, key}
    GET  /w/<id>            the wrap, as a read-only deck

Wraps are written to ./wraps as plain JSON, one file each, so there is nothing
to install and nothing to migrate. That is also the limit of it: this is a
reference, not a production service. Before putting it on the open internet
you want a rate limit per address, a size cap at the proxy, a real store, and
a retention policy, because anything you keep you are then responsible for.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import secrets
import threading
from http.server import HTTPServer, SimpleHTTPRequestHandler
from socketserver import ThreadingMixIn

HERE = os.path.dirname(os.path.abspath(__file__))
APP = os.path.join(HERE, "app")
STORE = os.path.join(HERE, "wraps")
MAX_BODY = 512 * 1024          # a wrap is ~25 KB; this is room, not an invitation
ID = re.compile(r"^[0-9a-hjkmnp-tv-z]{6,24}$")   # no vowels, no lookalikes
BASE = ""                       # set from --base; what the returned link starts with

write_lock = threading.Lock()


def new_id():
    """Short, unguessable, and free of characters that get misread aloud."""
    alphabet = "0123456789abcdefghjkmnpqrstvwxyz"
    return "".join(secrets.choice(alphabet) for _ in range(7))


def path_for(wrap_id):
    if not ID.match(wrap_id or ""):
        return None
    return os.path.join(STORE, wrap_id + ".json")


def store(payload):
    os.makedirs(STORE, exist_ok=True)
    with write_lock:
        for _ in range(8):
            wrap_id = new_id()
            dest = path_for(wrap_id)
            if not os.path.exists(dest):
                break
        else:
            raise RuntimeError("could not find a free id")
        record = {
            "id": wrap_id,
            "key": secrets.token_urlsafe(18),
            "received_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
            "payload": payload,
        }
        with open(dest, "w", encoding="utf-8") as fh:
            json.dump(record, fh)
    return record


def load(wrap_id):
    dest = path_for(wrap_id)
    if not dest or not os.path.exists(dest):
        return None
    try:
        with open(dest, encoding="utf-8") as fh:
            return json.load(fh)
    except Exception:
        return None


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *a, **kw):
        super().__init__(*a, directory=APP, **kw)

    def log_message(self, fmt, *args):
        # The default logs the full path of every request. A wrap id in a
        # server log is a link to somebody's year sitting in plaintext, so
        # only the method and the status go in.
        pass

    def send_json(self, obj, code=200):
        body = json.dumps(obj).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def send_page(self, html):
        body = html.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        # A shared wrap is somebody's data on somebody else's screen: no
        # framing, no sniffing, and referrers stop at this origin.
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "same-origin")
        self.end_headers()
        self.wfile.write(body)

    # ------------------------------------------------------------- GET
    def do_GET(self):
        path = self.path.split("?", 1)[0]
        if path.startswith("/w/"):
            record = load(path[3:].strip("/"))
            if not record:
                return self.send_error(404, "No such wrap")
            with open(os.path.join(APP, "index.html"), encoding="utf-8") as fh:
                page = fh.read()
            # The deck renders from window.WRAP_DATA. Handing it the payload
            # and a shared flag is the whole of it: one page, two modes, so a
            # shared wrap can never drift from the real one.
            boot = (
                "<script>window.WRAP_DATA=%s;window.WRAP_SHARED=true;</script>"
                % json.dumps(record["payload"]).replace("</", "<\\/")
            )
            return self.send_page(page.replace("</head>", boot + "</head>", 1))
        if path in ("/", "/index.html"):
            return self.send_page(
                "<!DOCTYPE html><meta charset=utf-8><title>Year Wrap</title>"
                "<p style='font:15px system-ui;margin:60px auto;max-width:40ch'>"
                "This is the Year Wrap receiver. A shared wrap lives at /w/&lt;id&gt;."
            )
        return self.send_error(404, "Not found")

    # ------------------------------------------------------------- POST
    def do_POST(self):
        path = self.path.split("?", 1)[0]
        length = int(self.headers.get("Content-Length") or 0)
        if length > MAX_BODY:
            return self.send_json({"ok": False, "error": "too large"}, 413)
        try:
            body = json.loads(self.rfile.read(length) or b"{}")
        except Exception:
            return self.send_json({"ok": False, "error": "bad JSON"}, 400)
        if not isinstance(body, dict):
            return self.send_json({"ok": False, "error": "bad request"}, 400)

        if path.startswith("/api/wrap/delete"):
            record = load(str(body.get("id") or ""))
            if not record:
                return self.send_json({"ok": False, "error": "no such wrap"}, 404)
            # compare_digest so a wrong key cannot be found one character at a time
            if not secrets.compare_digest(str(body.get("key") or ""), record.get("key", "")):
                return self.send_json({"ok": False, "error": "wrong key"}, 403)
            try:
                os.remove(path_for(record["id"]))
            except OSError as exc:
                return self.send_json({"ok": False, "error": str(exc)}, 500)
            return self.send_json({"ok": True})

        if path.startswith("/api/wrap"):
            if body.get("version") != 1 or "totals" not in body:
                return self.send_json({"ok": False, "error": "not a wrap payload"}, 400)
            record = store(body)
            return self.send_json({
                "ok": True,
                "id": record["id"],
                "key": record["key"],
                "url": f"{BASE}/w/{record['id']}",
            })

        return self.send_json({"ok": False, "error": "unknown endpoint"}, 404)


class Server(ThreadingMixIn, HTTPServer):
    daemon_threads = True
    allow_reuse_address = os.name != "nt"


def main():
    global BASE
    ap = argparse.ArgumentParser(description="Receive and serve shared wraps.")
    ap.add_argument("--port", type=int, default=8900)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--base", default="", help="public origin for returned links")
    args = ap.parse_args()

    BASE = args.base.rstrip("/") or f"http://{args.host}:{args.port}"
    os.makedirs(STORE, exist_ok=True)
    print(f"\n  Year Wrap receiver   {BASE}")
    print(f"  wraps stored in      {STORE}")
    print(f"  point a wrap at it   YEARWRAP_SHARE_URL={BASE}/api/wrap")
    print("  stop                 ctrl-c\n")
    try:
        Server((args.host, args.port), Handler).serve_forever()
    except KeyboardInterrupt:
        print("\n  stopped")


if __name__ == "__main__":
    main()
