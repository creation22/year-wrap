"""What a shared wrap is allowed to contain.

The trust boundary of this whole project lives in this file. Everything else
reads local history and stays put; this is the one path where bytes leave the
machine, so the payload is built by naming every field that may go, never by
copying the scan and deleting what looks sensitive. A blacklist silently starts
publishing whatever the scanner learns to collect next. A whitelist cannot.

Nothing here runs on its own. `serve.py` calls `build()` only when somebody has
pressed share and seen what it returns.
"""
from __future__ import annotations

import re

VERSION = 1

# Session identifiers correlate one person's wraps across time and say nothing
# on a card, so they are not in any list below. Neither is anything the person
# typed: the scanner never reads prompt or file content in the first place.

_SERIES = ("name", "total", "requests", "input", "output",
           "cache_read", "cache_write", "thinking", "cost")

_TOTALS = ("total", "requests", "prompts", "sessions", "projects", "branches",
           "days_active", "input", "output", "cache_read", "cache_write",
           "thinking", "tool_calls", "cost", "cache_hit_rate")

_PROVIDER = ("id", "label", "vendor", "total", "requests", "sessions",
             "days_active", "months_active", "input", "output", "cache_read",
             "cache_write", "thinking", "cost", "api_equivalent", "multiple",
             "monthly_price", "subscription_paid", "estimated_pricing")

_SURPLUS_ROW = ("id", "label", "vendor", "tokens", "list", "surplus", "saved",
                "discount", "published")

# A UTC offset on a timestamp pins the person to a part of the world, and no
# card ever shows one. The wall clock is what the hour and calendar cards read,
# so the offset comes off and the local time stays.
_OFFSET = re.compile(r"(?:Z|[+-]\d{2}:?\d{2})$")


def _clock(value):
    """A timestamp with its timezone offset removed."""
    return _OFFSET.sub("", value) if isinstance(value, str) else value


def _years(value):
    if isinstance(value, str):
        return value
    return list(value or [])


def _pick(src, keys):
    """A new dict holding only `keys` that `src` actually has."""
    if not isinstance(src, dict):
        return {}
    return {k: src[k] for k in keys if k in src}


def _rows(src, keys=_SERIES):
    return [_pick(r, keys) for r in (src or []) if isinstance(r, dict)]


def build(data, include_projects=True):
    """The payload for a shared wrap, and the whole of it.

    `include_projects` carries repository names. They are what somebody's card
    names when it says which project ate the year, and they can equally be the
    name of an employer or a client, so the share sheet says they are going and
    the scan's own "hide project names" option removes them before this point.
    """
    S = data.get("scope") or {}
    H = data.get("highlights") or {}
    big = _pick(H.get("biggest_request"), ("tokens", "model", "provider"))
    if big and H.get("biggest_request", {}).get("when"):
        big["when"] = _clock(H["biggest_request"]["when"])
    if include_projects and (H.get("biggest_request") or {}).get("project"):
        big["project"] = H["biggest_request"]["project"]

    projects = []
    for i, p in enumerate(data.get("projects") or []):
        row = _pick(p, ("total", "requests", "input", "output",
                        "cache_read", "cache_write", "thinking", "cost"))
        row["rank"] = i + 1
        if include_projects and p.get("name"):
            row["name"] = p["name"]
        projects.append(row)

    return {
        "version": VERSION,
        "scope": {
            # The scanner writes a list of years, or the string "all" when
            # it was not narrowed. list() on that string would hand the page
            # ["a","l","l"], so the value is carried across as it is.
            "years": _years(S.get("years")),
            "first_activity": _clock(S.get("first_activity")),
            "last_activity": _clock(S.get("last_activity")),
            "files_scanned": S.get("files_scanned"),
            "redacted": bool(S.get("redacted")) or not include_projects,
        },
        "generated_at": _clock(data.get("generated_at")),
        "totals": _pick(data.get("totals"), _TOTALS),
        "highlights": {
            "busiest_day": _pick(H.get("busiest_day"),
                                 ("name", "date", "total", "requests", "cost")),
            "biggest_request": big,
            "streak": _pick(H.get("streak"), ("longest", "days", "start", "end")),
            "peak_hour": H.get("peak_hour"),
            "peak_weekday": H.get("peak_weekday"),
            "night_share": H.get("night_share"),
            "weekend_share": H.get("weekend_share"),
            "thinking_share": H.get("thinking_share"),
            "unpriced_models": list(H.get("unpriced_models") or []),
        },
        "months": _rows(data.get("months")),
        "days": _rows(data.get("days")),
        "hours": _rows(data.get("hours")),
        "weekdays": _rows(data.get("weekdays")),
        "models": _rows(data.get("models")),
        "projects": projects,
        "tools": _rows(data.get("tools"), ("name", "count")),
        "providers": [_pick(p, _PROVIDER) for p in (data.get("providers") or [])],
        "money": _pick(data.get("money"),
                       ("api_equivalent", "subscriptions_paid", "multiple", "note")),
        "surplus": {
            **_pick(data.get("surplus"),
                    ("list_total", "surplus_total", "saved", "share",
                     "subscriptions_paid", "vs_subscriptions", "realized",
                     "source", "note")),
            "rows": _rows((data.get("surplus") or {}).get("rows"), _SURPLUS_ROW),
        },
        "scanner_notes": list(data.get("scanner_notes") or []),
    }


def plain_english(payload):
    """What the share sheet says out loud, derived from the payload itself so
    the description cannot drift away from the bytes."""
    named = any("name" in p for p in payload.get("projects") or [])
    goes = [
        "your totals and what they would cost at list prices",
        "month, hour, weekday and day-by-day shape",
        "which models and tools you used, and how much of each",
        "the Surplus comparison",
    ]
    goes.append("your project names" if named
                else "your projects as ranks and shares, with no names")
    stays = [
        "anything you typed, and anything a model wrote back",
        "file paths, file contents, branch names",
        "session identifiers",
        "your timezone",
    ]
    return {"goes": goes, "stays": stays, "named_projects": named}
