# year-wrap

Count the tokens your AI coding tools spent this year, from the session files
already on your machine, and look at them.

```bash
npx year-wrap
```

That is the whole thing. It scans, opens your browser, and fills in a deck of
nine cards: totals, what the same traffic would have cost at API list prices,
month bars, an hour-of-day clock, a day calendar with streaks, models,
projects, tools, and a comparison against Surplus Intelligence pricing.

Nothing is uploaded. The scan makes no network calls at all, and the server it
starts binds to localhost.

## What it reads

| Tool | Where | What it counts |
|---|---|---|
| Claude Code | `~/.claude/projects/**/*.jsonl` | a usage record per request |
| Codex | `~/.codex/**/rollout-*.jsonl.zst` | a token record per session |
| OpenCode | `~/.local/share/opencode/opencode.db` | tokens and real cost per message |

Duplicate request ids are dropped across the whole scan, so a resumed or
forked session is not counted twice. The database is opened read-only.

Only a tool that records its own counts can be counted. Copilot CLI, aider,
Cline and Antigravity keep none, so work done there is missing rather than
zero.

## Options

```bash
npx year-wrap                this year, then open the deck
npx year-wrap --all          everything still on disk
npx year-wrap --year 2025    one year, repeatable
npx year-wrap --json         print the payload and exit
npx year-wrap --redact       project names become stable pseudonyms
npx year-wrap --port 9000
npx year-wrap --no-open
```

Results are written to `~/.year-wrap/`, so a second run opens instantly and
nothing is written near the package. The first run scans by itself; after that
counting again is the **run the scan** button on the first card, because
re-reading every session file on every launch is a minute of work nobody asked
for.

## Requirements

Node 22.5 or newer, for the built-in `node:sqlite` that reads OpenCode's
database. One dependency, `fzstd`, which decompresses Codex rollouts in pure
JavaScript so installing needs no compiler.

If either is unavailable the scan still runs and says on the first card which
tool it had to leave out. A total that quietly drops a whole tool looks
confident and is wrong.

## Accuracy

This is a port of the Python scanner in the same repository, and the two are
checked against each other rather than trusted: scanning one machine both ways
produces the same numbers field for field, including per-hour and per-day
buckets. Three differences between the languages are handled explicitly, and
each would otherwise shift every row quietly instead of failing loudly:
Python rounds halves to even where JavaScript rounds up, Python counts Monday
as weekday zero where JavaScript counts Sunday, and file iteration order
decides which copy of a duplicated request survives de-duplication.

## License

MIT.
