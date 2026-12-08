#!/usr/bin/env python3
"""
Year Wrap - scan local AI coding assistant history and compute your token year.

Reads only files already on this machine:

  Claude Code   ~/.claude/projects/**/*.jsonl          (per-request `usage`)
  Codex         ~/.codex/**/rollout-*.jsonl.zst        (`token_usage_record`)

Nothing is uploaded. Output is a single wrap-data.json next to index.html.

    python wrap.py                  # current year
    python wrap.py --year 2025
    python wrap.py --all            # every year on disk
    python wrap.py --redact         # replace project names with Project A, B, ...
    python wrap.py --sub claude=100 --sub codex=20   # monthly subscription $

Run `python wrap.py --help` for the rest.
"""

from __future__ import annotations

import argparse
import datetime as dt
import glob
import hashlib
import json
import os
import re
import sys
from collections import Counter, defaultdict

# --------------------------------------------------------------------------
# Pricing: public list prices per 1M tokens, used to value what the
# subscriptions covered. (in, out, cache_read, cache_write)
# Anthropic figures are first-party API rates. Non-Anthropic rows are
# public list rates and flagged as estimates in the output.
# --------------------------------------------------------------------------
PRICES = {
    # Anthropic
    "claude-fable-5-2":   (8.00, 40.00, 0.20, 10.00),
    "claude-fable-5-1":   (10.00, 50.00, 0.20, 12.50),
    "claude-fable-5":     (10.00, 50.00, 1.00, 12.50),
    "claude-opus-5-5":    (4.00, 20.00, 0.20, 5.00),
    "claude-opus-5":      (5.00, 25.00, 0.50, 6.25),
    "claude-opus-4-8":    (5.00, 25.00, 0.50, 6.25),
    "claude-opus-4-7":    (5.00, 25.00, 0.50, 6.25),
    "claude-opus-4-6":    (5.00, 25.00, 0.50, 6.25),
    "claude-opus-4-5":    (5.00, 25.00, 0.50, 6.25),
    "claude-sonnet-5-5":  (2.00, 10.00, 0.10, 2.50),
    "claude-sonnet-5":    (2.00, 10.00, 0.20, 2.50),
    "claude-sonnet-4-6":  (3.00, 15.00, 0.30, 3.75),
    "claude-sonnet-4-5":  (3.00, 15.00, 0.30, 3.75),
    "claude-haiku-5-5":   (0.10, 0.50, 0.01, 0.125),
    "claude-haiku-4-5":   (1.00, 5.00, 0.10, 1.25),
    # OpenAI / Codex (public list rates, estimates)
    "gpt-6.1-sol":        (1.25, 10.00, 0.125, 1.25),
    "gpt-6":              (1.25, 10.00, 0.125, 1.25),
    "codex-auto-review":  (0.25, 2.00, 0.025, 0.25),
    "gpt-5.3-codex":      (1.25, 10.00, 0.125, 1.25),
    "gpt-5.2-codex":      (1.25, 10.00, 0.125, 1.25),
    "gpt-5.1-codex":      (1.25, 10.00, 0.125, 1.25),
    "gpt-5-codex":        (1.25, 10.00, 0.125, 1.25),
    "gpt-5":              (1.25, 10.00, 0.125, 1.25),
    "codex-mini":         (0.25, 2.00, 0.025, 0.25),
    # Open-weight models served through OpenCode. Rates are OpenRouter list,
    # but OpenCode reports the real per-request cost, so these are only a
    # fallback for a request that arrives without one.
    "glm-5.3":            (1.40, 4.40, 0.14, 1.75),
    "glm-5.2":            (1.10, 4.10, 0.11, 1.38),
    "glm-4.7":            (0.60, 1.75, 0.06, 0.75),
    "qwen-3.8-flash":     (0.15, 0.47, 0.02, 0.19),
}
FALLBACK_PRICE = (2.00, 10.00, 0.20, 2.50)
ESTIMATED_VENDORS = {"codex"}

# OpenCode records what each request actually cost, so its money figure is
# measured rather than valued at a list rate. Named here so the page can say so.
REPORTED_COST_PROVIDERS = {"opencode"}

PROVIDERS = {
    "claude": {"label": "Claude Code", "vendor": "Anthropic", "default_sub": 100.0},
    "codex": {"label": "Codex", "vendor": "OpenAI", "default_sub": 20.0},
    "opencode": {"label": "OpenCode", "vendor": "Mixed", "default_sub": 0.0},
}

# --------------------------------------------------------------------------
# Surplus Intelligence: a marketplace where sellers resell bulk and leftover
# provider quota, so the SAME model is served at a discount off the provider's
# own rate. It publishes a headline discount per provider, not a per-model
# $/1M table, so a per-provider factor is the most precise thing available.
#
# Read from the surplusintelligence.ai home page on 2026-12-08. These are live
# market figures and they move; re-read them before quoting the result.
# --------------------------------------------------------------------------
SURPLUS_DISCOUNT = {
    "Anthropic": 0.790,
    "OpenAI": 0.970,
    "Google": 0.996,
    "xAI": 0.991,
}
# Site-wide realized saving over the trailing 7 days. Used for a provider with
# no published figure of its own, such as OpenCode's mixed open-weight sellers.
SURPLUS_REALIZED = 0.807
SURPLUS_SOURCE = "surplusintelligence.ai, read 2026-12-08"


def price_for(model: str):
    if not model:
        return FALLBACK_PRICE, True
    m = model.lower()
    if m in PRICES:
        return PRICES[m], False
    # longest matching prefix, so claude-opus-5-5-something still prices
    best = None
    for key in PRICES:
        if m.startswith(key) and (best is None or len(key) > len(best)):
            best = key
    if best:
        return PRICES[best], False
    return FALLBACK_PRICE, True


def cost_of(model, inp, out, cread, cwrite):
    (pi, po, pr, pw), guessed = price_for(model)
    total = (inp * pi + out * po + cread * pr + cwrite * pw) / 1_000_000.0
    return total, guessed


# --------------------------------------------------------------------------
# A single accumulator, reused for totals / per-model / per-day / ...
# --------------------------------------------------------------------------
class Bucket:
    __slots__ = ("inp", "out", "cread", "cwrite", "think", "reqs", "cost")

    def __init__(self):
        self.inp = self.out = self.cread = self.cwrite = self.think = 0
        self.reqs = 0
        self.cost = 0.0

    def add(self, inp, out, cread, cwrite, think, cost):
        self.inp += inp
        self.out += out
        self.cread += cread
        self.cwrite += cwrite
        self.think += think
        self.reqs += 1
        self.cost += cost

    @property
    def total(self):
        return self.inp + self.out + self.cread + self.cwrite

    def as_dict(self):
        return {
            "input": self.inp,
            "output": self.out,
            "cache_read": self.cread,
            "cache_write": self.cwrite,
            "thinking": self.think,
            "total": self.total,
            "requests": self.reqs,
            "cost": round(self.cost, 4),
        }


def tree():
    return defaultdict(Bucket)


class Wrap:
    def __init__(self, years, redact):
        self.years = years            # None = all
        self.redact = redact
        self.total = Bucket()
        self.by_provider = tree()
        self.by_model = tree()
        self.by_month = tree()        # "2026-04"
        self.by_day = tree()          # "2026-04-17"
        self.by_hour = tree()         # "0".."23"
        self.by_weekday = tree()      # "0"=Monday
        self.by_project = tree()
        self.provider_months = defaultdict(set)
        self.provider_days = defaultdict(set)
        self.sessions = defaultdict(set)      # provider -> session ids
        self.session_tokens = Counter()       # (provider, sid) -> tokens
        self.session_label = {}
        self.tools = Counter()
        self.prompts = 0
        self.branches = set()
        self.biggest_request = None
        self.guessed_models = set()
        self.first_ts = None
        self.last_ts = None
        self.files_read = 0
        self.skipped_years = Counter()
        self.notes = []

    def in_scope(self, when):
        if self.years is None:
            return True
        return when.year in self.years

    def record(self, provider, when, model, inp, out, cread, cwrite, think,
               project=None, session=None, session_label=None, cost=None):
        if not self.in_scope(when):
            self.skipped_years[when.year] += 1
            return
        if model and model.startswith("<"):
            return  # <synthetic>: locally generated, never billed
        if cost is None:
            cost, guessed = cost_of(model, inp, out, cread, cwrite)
        else:
            guessed = False  # the tool reported what it actually cost
        if guessed and model:
            self.guessed_models.add(model)
        tot = inp + out + cread + cwrite
        if tot <= 0:
            return

        args = (inp, out, cread, cwrite, think, cost)
        self.total.add(*args)
        self.by_provider[provider].add(*args)
        self.by_model[model or "unknown"].add(*args)
        month = when.strftime("%Y-%m")
        day = when.strftime("%Y-%m-%d")
        self.by_month[month].add(*args)
        self.by_day[day].add(*args)
        self.by_hour[str(when.hour)].add(*args)
        self.by_weekday[str(when.weekday())].add(*args)
        self.provider_months[provider].add(month)
        self.provider_days[provider].add(day)
        if project:
            self.by_project[self.project_name(project)].add(*args)
        if session:
            key = (provider, session)
            self.sessions[provider].add(session)
            self.session_tokens[key] += tot
            if session_label and key not in self.session_label:
                self.session_label[key] = session_label

        if self.biggest_request is None or tot > self.biggest_request["tokens"]:
            self.biggest_request = {
                "tokens": tot, "model": model, "provider": provider,
                "when": when.isoformat(timespec="seconds"),
                "project": self.project_name(project) if project else None,
            }
        if self.first_ts is None or when < self.first_ts:
            self.first_ts = when
        if self.last_ts is None or when > self.last_ts:
            self.last_ts = when

    # ---- project naming -------------------------------------------------
    _proj_cache: dict = {}
    _proj_order: list = []

    def project_name(self, cwd):
        if not cwd:
            return "unknown"
        if cwd in self._proj_cache:
            return self._proj_cache[cwd]
        raw = re.split(r"[\\/]+", cwd.rstrip("\\/"))
        name = next((p for p in reversed(raw) if p and not re.fullmatch(r"[A-Za-z]:", p)), "unknown")
        if self.redact:
            self._proj_order.append(name)
            idx = len(set(self._proj_order)) - 1
            # stable pseudonym from a hash so reruns agree
            h = int(hashlib.sha256(name.encode()).hexdigest(), 16)
            name = "Project " + chr(65 + (h % 26)) + str((h // 26) % 90 + 10)
        self._proj_cache[cwd] = name
        return name


# --------------------------------------------------------------------------
# Claude Code
# --------------------------------------------------------------------------
def parse_ts(s):
    if not s:
        return None
    try:
        return dt.datetime.fromisoformat(s.replace("Z", "+00:00")).astimezone()
    except Exception:
        return None


def scan_claude(wrap, root, progress=None):
    files = glob.glob(os.path.join(root, "projects", "**", "*.jsonl"), recursive=True)
    seen = set()
    if progress:
        progress("claude", 0, len(files))
    for n, path in enumerate(files):
        if progress and n % 10 == 0:
            progress("claude", n, len(files))
        wrap.files_read += 1
        try:
            fh = open(path, "r", encoding="utf-8", errors="replace")
        except OSError:
            continue
        with fh:
            for line in fh:
                has_usage = '"usage"' in line
                is_user = '"type":"user"' in line
                if not has_usage and not is_user:
                    continue
                try:
                    o = json.loads(line)
                except Exception:
                    continue
                typ = o.get("type")
                msg = o.get("message") or {}

                if typ == "user" and not o.get("isSidechain"):
                    # A typed prompt: plain string content, or text blocks with
                    # no tool_result in the message (those are tool replies).
                    c = msg.get("content")
                    typed = False
                    if isinstance(c, str):
                        typed = bool(c.strip())
                    elif isinstance(c, list):
                        kinds = {b.get("type") for b in c if isinstance(b, dict)}
                        typed = "text" in kinds and "tool_result" not in kinds
                    if typed and not o.get("isMeta") and not o.get("attachment"):
                        when = parse_ts(o.get("timestamp"))
                        if when and wrap.in_scope(when):
                            wrap.prompts += 1
                    continue

                if typ != "assistant":
                    continue
                u = msg.get("usage")
                if not isinstance(u, dict):
                    continue
                rid = o.get("requestId") or msg.get("id")
                if rid:
                    if rid in seen:
                        continue
                    seen.add(rid)
                when = parse_ts(o.get("timestamp"))
                if not when:
                    continue
                det = u.get("output_tokens_details") or {}
                if o.get("gitBranch"):
                    wrap.branches.add(o["gitBranch"])
                for blk in msg.get("content") or []:
                    if isinstance(blk, dict) and blk.get("type") == "tool_use" and blk.get("name"):
                        wrap.tools[blk["name"]] += 1
                wrap.record(
                    "claude", when,
                    msg.get("model") or o.get("requestedModel"),
                    int(u.get("input_tokens") or 0),
                    int(u.get("output_tokens") or 0),
                    int(u.get("cache_read_input_tokens") or 0),
                    int(u.get("cache_creation_input_tokens") or 0),
                    int(det.get("thinking_tokens") or 0),
                    project=o.get("cwd"),
                    session=o.get("sessionId"),
                )


# --------------------------------------------------------------------------
# Codex (zstd-compressed rollouts)
# --------------------------------------------------------------------------
def scan_codex(wrap, root, progress=None):
    try:
        import zstandard as zstd
    except ImportError:
        wrap.notes.append("Codex was skipped: pip install zstandard to include it.")
        return
    pats = [
        os.path.join(root, "sessions", "**", "rollout-*.jsonl.zst"),
        os.path.join(root, "archived_sessions", "**", "rollout-*.jsonl.zst"),
    ]
    files = sorted({p for pat in pats for p in glob.glob(pat, recursive=True)})
    dctx = zstd.ZstdDecompressor()
    seen = set()
    if progress:
        progress("codex", 0, len(files))
    for n, path in enumerate(files):
        if progress and n % 5 == 0:
            progress("codex", n, len(files))
        wrap.files_read += 1
        try:
            with open(path, "rb") as fh:
                text = dctx.stream_reader(fh).read().decode("utf-8", "replace")
        except Exception:
            continue
        model = None
        cwd = None
        thread = None
        for line in text.splitlines():
            if not line.strip():
                continue
            try:
                o = json.loads(line)
            except Exception:
                continue
            typ = o.get("type")
            p = o.get("payload") or {}
            if typ in ("turn_context", "session_meta"):
                model = p.get("model") or model
                cwd = p.get("cwd") or cwd
                thread = p.get("thread_id") or p.get("session_id") or thread
                continue
            if typ != "token_usage_record":
                continue
            u = p.get("usage") or {}
            rid = p.get("response_id")
            if rid:
                if rid in seen:
                    continue
                seen.add(rid)
            when = parse_ts(o.get("timestamp"))
            if not when:
                continue
            cached = int(u.get("cached_input_tokens") or 0)
            inp = max(int(u.get("input_tokens") or 0) - cached, 0)
            wrap.record(
                "codex", when, model,
                inp,
                int(u.get("output_tokens") or 0),
                cached,
                int(u.get("cache_write_input_tokens") or 0),
                int(u.get("reasoning_output_tokens") or 0),
                project=cwd or p.get("cwd"),
                session=p.get("thread_id") or thread,
            )


# --------------------------------------------------------------------------
# Derived stats
# --------------------------------------------------------------------------
def scan_opencode(wrap, root, progress=None):
    """OpenCode keeps one SQLite database. Every assistant message carries a
    tokens object and the cost the provider actually charged."""
    db = os.path.join(root, "opencode.db")
    if not os.path.exists(db):
        return
    import sqlite3

    uri = "file:" + db.replace(os.sep, "/") + "?mode=ro"
    try:
        con = sqlite3.connect(uri, uri=True)
    except sqlite3.Error as exc:
        wrap.notes.append("Could not read the OpenCode database (%s)." % exc)
        return

    try:
        cur = con.cursor()
        where = {}
        for sid, directory, title in cur.execute(
            "select id, directory, title from session"
        ):
            where[sid] = (directory, title)

        rows = cur.execute(
            "select id, session_id, data from message order by time_created"
        ).fetchall()
        total = len(rows)
        for i, (mid, sid, raw) in enumerate(rows):
            if progress and i % 400 == 0:
                progress("opencode", i, total)
            try:
                o = json.loads(raw)
            except (ValueError, TypeError):
                continue

            if o.get("role") == "user":
                wrap.prompts += 1
                continue
            if o.get("role") != "assistant":
                continue

            tk = o.get("tokens") or {}
            cache = tk.get("cache") or {}
            inp = int(tk.get("input") or 0)
            out = int(tk.get("output") or 0)
            cread = int(cache.get("read") or 0)
            cwrite = int(cache.get("write") or 0)
            think = int(tk.get("reasoning") or 0)
            if inp + out + cread + cwrite <= 0:
                continue

            when = o.get("time") or {}
            ms = when.get("created") or when.get("completed")
            if not ms:
                continue
            # aware, like parse_ts, so every scanner's stamps compare
            stamp = dt.datetime.fromtimestamp(ms / 1000.0, dt.timezone.utc).astimezone()

            # cost is what OpenCode recorded for the request; 0.0 is a real
            # answer for a free model, so only a missing key falls back.
            reported = o.get("cost")
            cost = float(reported) if isinstance(reported, (int, float)) else None

            directory, title = where.get(sid, (None, None))
            wrap.record(
                "opencode", stamp, o.get("modelID"), inp, out, cread, cwrite, think,
                project=directory, session=sid, session_label=title, cost=cost,
            )
        if progress:
            progress("opencode", total, total)
    finally:
        con.close()


def streaks(days):
    if not days:
        return {"longest": 0, "start": None, "end": None}
    ds = sorted(dt.date.fromisoformat(d) for d in days)
    best = cur = 1
    bstart = bend = cstart = ds[0]
    for prev, this in zip(ds, ds[1:]):
        if (this - prev).days == 1:
            cur += 1
        else:
            cur, cstart = 1, this
        if cur > best:
            best, bstart, bend = cur, cstart, this
    return {"longest": best, "start": bstart.isoformat(), "end": bend.isoformat()}


def build(wrap, subs, years):
    t = wrap.total
    days = sorted(wrap.by_day)

    def top(d, n=None, key=lambda b: b.total):
        items = sorted(d.items(), key=lambda kv: key(kv[1]), reverse=True)
        if n:
            items = items[:n]
        return [{"name": k, **v.as_dict()} for k, v in items]

    busiest = max(wrap.by_day.items(), key=lambda kv: kv[1].total, default=(None, Bucket()))
    peak_hour = max(wrap.by_hour.items(), key=lambda kv: kv[1].total, default=(None, Bucket()))
    peak_dow = max(wrap.by_weekday.items(), key=lambda kv: kv[1].total, default=(None, Bucket()))

    night = sum(wrap.by_hour[str(h)].total for h in list(range(0, 6)) if str(h) in wrap.by_hour)
    weekend = sum(wrap.by_weekday[d].total for d in ("5", "6") if d in wrap.by_weekday)

    # provider rollup with subscription comparison
    prov = []
    sub_total = 0.0
    surplus_rows = []
    for pid, b in sorted(wrap.by_provider.items(), key=lambda kv: kv[1].total, reverse=True):
        meta = PROVIDERS.get(pid, {"label": pid, "vendor": pid})
        months = len(wrap.provider_months.get(pid, ()))
        monthly = subs.get(pid, meta.get("default_sub", 0.0))
        paid = monthly * months
        sub_total += paid
        vendor = meta.get("vendor", pid)
        cut = SURPLUS_DISCOUNT.get(vendor, SURPLUS_REALIZED)
        surplus_rows.append({
            "id": pid,
            "label": meta["label"],
            "vendor": vendor,
            "published": vendor in SURPLUS_DISCOUNT,
            "discount": cut,
            "tokens": b.total,
            "list": round(b.cost, 2),
            "surplus": round(b.cost * (1 - cut), 2),
            "saved": round(b.cost * cut, 2),
        })
        prov.append({
            "id": pid,
            "label": meta["label"],
            "vendor": meta.get("vendor", pid),
            "months_active": months,
            "days_active": len(wrap.provider_days.get(pid, ())),
            "sessions": len(wrap.sessions.get(pid, ())),
            "monthly_price": monthly,
            "subscription_paid": round(paid, 2),
            "api_equivalent": round(b.cost, 2),
            "multiple": round(b.cost / paid, 2) if paid else None,
            "estimated_pricing": pid in ESTIMATED_VENDORS,
            **b.as_dict(),
        })

    # longest sessions
    sess = []
    for (pid, sid), tok in wrap.session_tokens.most_common(5):
        sess.append({"provider": pid, "id": sid[:8], "tokens": tok})

    surplus_cost = sum(r["surplus"] for r in surplus_rows)
    surplus = {
        "rows": sorted(surplus_rows, key=lambda r: r["saved"], reverse=True),
        "list_total": round(t.cost, 2),
        "surplus_total": round(surplus_cost, 2),
        "saved": round(t.cost - surplus_cost, 2),
        "share": round(1 - surplus_cost / t.cost, 4) if t.cost else 0,
        "subscriptions_paid": round(sub_total, 2),
        # Positive when Surplus would have beaten what was actually paid.
        "vs_subscriptions": round(sub_total - surplus_cost, 2),
        "source": SURPLUS_SOURCE,
        "realized": SURPLUS_REALIZED,
        "note": (
            "Surplus publishes one headline discount per provider, not a per-model "
            "rate card, so the provider figure is applied to the whole leg. It "
            "prices no cache read separately, and states no fee on top."
        ),
    }

    cached = t.cread
    naive = t.inp + t.cread + t.cwrite  # what input would have cost uncached
    return {
        "generated_at": dt.datetime.now().isoformat(timespec="seconds"),
        "scanner_notes": list(wrap.notes),
        "scope": {
            "years": sorted(years) if years else "all",
            "first_activity": wrap.first_ts.isoformat(timespec="seconds") if wrap.first_ts else None,
            "last_activity": wrap.last_ts.isoformat(timespec="seconds") if wrap.last_ts else None,
            "files_scanned": wrap.files_read,
            "redacted": wrap.redact,
        },
        "totals": {
            **t.as_dict(),
            "prompts": wrap.prompts,
            "sessions": sum(len(v) for v in wrap.sessions.values()),
            "days_active": len(days),
            "projects": len(wrap.by_project),
            "branches": len(wrap.branches),
            "tool_calls": sum(wrap.tools.values()),
            "cache_hit_rate": round(cached / naive, 4) if naive else 0,
        },
        "money": {
            "api_equivalent": round(t.cost, 2),
            "subscriptions_paid": round(sub_total, 2),
            "multiple": round(t.cost / sub_total, 2) if sub_total else None,
            "note": "API list-price value of the same traffic. Non-Anthropic rates are public list estimates.",
        },
        "surplus": surplus,
        "providers": prov,
        "models": top(wrap.by_model, 12),
        "months": [{"name": m, **wrap.by_month[m].as_dict()} for m in sorted(wrap.by_month)],
        "days": [{"name": d, **wrap.by_day[d].as_dict()} for d in days],
        "hours": [{"name": str(h), **(wrap.by_hour[str(h)].as_dict() if str(h) in wrap.by_hour else Bucket().as_dict())} for h in range(24)],
        "weekdays": [{"name": str(d), **(wrap.by_weekday[str(d)].as_dict() if str(d) in wrap.by_weekday else Bucket().as_dict())} for d in range(7)],
        "projects": top(wrap.by_project, 10),
        "tools": [{"name": k, "count": v} for k, v in wrap.tools.most_common(12)],
        "highlights": {
            "busiest_day": {"date": busiest[0], **busiest[1].as_dict()} if busiest[0] else None,
            "peak_hour": int(peak_hour[0]) if peak_hour[0] is not None else None,
            "peak_weekday": int(peak_dow[0]) if peak_dow[0] is not None else None,
            "night_share": round(night / t.total, 4) if t.total else 0,
            "weekend_share": round(weekend / t.total, 4) if t.total else 0,
            "thinking_share": round(t.think / t.out, 4) if t.out else 0,
            "biggest_request": wrap.biggest_request,
            "streak": streaks(days),
            "top_sessions": sess,
            "unpriced_models": sorted(wrap.guessed_models)[:10],
        },
    }


# --------------------------------------------------------------------------
def run(years=None, redact=False, subs=None, claude_root=None, codex_root=None,
        opencode_root=None, progress=None):
    """Scan local history and return the wrap payload.

    years:   set of years to include, or None for everything on disk.
    progress(phase, done, total) is called as files are read.
    This is what both the CLI and the local server call, so the page and the
    terminal can never drift apart.
    """
    claude_root = claude_root or os.path.expanduser("~/.claude")
    codex_root = codex_root or os.path.expanduser("~/.codex")
    opencode_root = opencode_root or os.path.expanduser("~/.local/share/opencode")
    wrap = Wrap(years, redact)
    if os.path.isdir(claude_root):
        scan_claude(wrap, claude_root, progress)
    elif progress:
        wrap.notes.append("No Claude Code history found at " + claude_root)
    if os.path.isdir(codex_root):
        scan_codex(wrap, codex_root, progress)
    if os.path.isdir(opencode_root):
        scan_opencode(wrap, opencode_root, progress)
    if progress:
        progress("building", 1, 1)
    return build(wrap, subs or {}, years)


def write(data, out):
    """Write the JSON, plus the same payload as a script so index.html works
    when opened straight off the disk (file:// blocks fetch)."""
    with open(out, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=1)
    js_path = os.path.splitext(out)[0] + ".js"
    with open(js_path, "w", encoding="utf-8") as fh:
        fh.write("window.WRAP_DATA = ")
        json.dump(data, fh, separators=(",", ":"))
        fh.write(";\n")


def human(n):
    for unit, size in (("T", 1e12), ("B", 1e9), ("M", 1e6), ("K", 1e3)):
        if n >= size:
            return f"{n / size:.2f}{unit}"
    return str(int(n))


def main():
    ap = argparse.ArgumentParser(description="Compute your AI coding year from local history.")
    ap.add_argument("--year", type=int, action="append", help="year to include (repeatable); default: current")
    ap.add_argument("--all", action="store_true", help="include every year found on disk")
    ap.add_argument("--redact", action="store_true", help="replace project names with pseudonyms")
    ap.add_argument("--sub", action="append", default=[], metavar="ID=USD",
                    help="monthly subscription price, e.g. --sub claude=100")
    ap.add_argument("--claude-root", default=os.path.expanduser("~/.claude"))
    ap.add_argument("--codex-root", default=os.path.expanduser("~/.codex"))
    ap.add_argument("--opencode-root", default=os.path.expanduser("~/.local/share/opencode"))
    ap.add_argument("--out", default=os.path.join(os.path.dirname(os.path.abspath(__file__)), "wrap-data.json"))
    ap.add_argument("-q", "--quiet", action="store_true")
    args = ap.parse_args()

    years = None if args.all else set(args.year or [dt.date.today().year])
    subs = {}
    for s in args.sub:
        if "=" in s:
            k, v = s.split("=", 1)
            try:
                subs[k.strip()] = float(v)
            except ValueError:
                pass

    verbose = not args.quiet
    if verbose:
        label = "all years" if years is None else ", ".join(str(y) for y in sorted(years))
        print(f"Year Wrap - scanning local history ({label})", file=sys.stderr)

    last = [None]

    def progress(phase, done, total):
        if not verbose or phase == "building":
            return
        if last[0] != (phase, done // 50):
            last[0] = (phase, done // 50)
            print(f"  {phase:7} {done}/{total} files", file=sys.stderr)

    data = run(years, args.redact, subs, claude_root=args.claude_root,
               codex_root=args.codex_root, opencode_root=args.opencode_root,
               progress=progress)
    write(data, args.out)

    t = data["totals"]
    print()
    print("  Year Wrap")
    print("  " + "-" * 46)
    print(f"  tokens              {human(t['total'])}")
    print(f"    input             {human(t['input'])}")
    print(f"    output            {human(t['output'])}")
    print(f"    cache read        {human(t['cache_read'])}")
    print(f"    cache write       {human(t['cache_write'])}")
    print(f"  requests            {t['requests']:,}")
    print(f"  prompts             {t['prompts']:,}")
    print(f"  sessions            {t['sessions']:,}")
    print(f"  days active         {t['days_active']:,}")
    print(f"  projects            {t['projects']:,}")
    print(f"  api list value      ${data['money']['api_equivalent']:,.2f}")
    if data["money"]["multiple"]:
        print(f"  subscriptions       ${data['money']['subscriptions_paid']:,.2f}"
              f"  ({data['money']['multiple']}x)")
    print("  " + "-" * 46)
    print(f"  wrote {args.out}")
    if data["highlights"]["unpriced_models"]:
        print(f"  note: no price row for {', '.join(data['highlights']['unpriced_models'])}"
              f" (billed at fallback rate)")
    print("  open index.html to view your wrap")
    print()


if __name__ == "__main__":
    main()
