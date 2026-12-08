# Year Wrap

Your year in tokens, counted from the AI coding sessions already on your machine.

`wrap.py` reads local session history, adds up every request, and writes
`wrap-data.json`. `index.html` renders it as a wrapped-style page: totals, what
the same traffic would have cost at API list prices, month bars, an hour-of-day
clock, a day calendar with streaks, models, projects and tools.

Nothing is uploaded. The scanner makes no network calls and the page reads one
local file.

## Run it

```bash
python serve.py
```

That serves the deck at <http://127.0.0.1:8787> and opens it. Everything else
happens on the page: pick a year, set what each subscription costs you per
month, press **run the scan**, and watch the progress bar. There is no second
command to run and nothing to re-open.

The server binds to localhost only, reads local session files, and makes no
network calls of its own.

### Or from the terminal

```bash
python wrap.py                 # the current year
python wrap.py --year 2025     # a specific year, repeatable
python wrap.py --all           # everything on disk
```

Both paths call the same `wrap.run()`, so the page and the CLI cannot drift
apart. The scanner writes `wrap-data.json` (for keeping or sharing) and
`wrap-data.js` (the same payload as a script, so `index.html` also works opened
straight off the disk, where browsers block `fetch` on `file://`).

### Endpoints

| Route | Does |
|---|---|
| `GET /api/status` | whether data exists, the years on disk, the providers |
| `POST /api/scan` | start a scan: `{year, redact, subs:{id:usd}}` |
| `GET /api/progress` | `{state, phase, done, total}` while it runs |
| `GET /api/data` | the finished payload |

One scan runs at a time; a second request gets a 409. Request values are parsed
into typed values and never reach a shell or a path.

### Options

| Flag | What it does |
|---|---|
| `--year N` | Include year N. Repeat for several. Defaults to the current year. |
| `--all` | Include every year found on disk. |
| `--redact` | Replace project names with stable pseudonyms before writing. |
| `--sub ID=USD` | Monthly subscription price, e.g. `--sub claude=200 --sub codex=20`. |
| `--claude-root PATH` | Claude Code home. Default `~/.claude`. |
| `--codex-root PATH` | Codex home. Default `~/.codex`. |
| `--out PATH` | Where to write the JSON. Default beside the script. |
| `-q` | No progress output. |

Codex sessions are zstd-compressed, so reading them needs `pip install zstandard`.
Without it the scan still runs and skips Codex.

## Where the numbers come from

| Tool | File | Field |
|---|---|---|
| Claude Code | `~/.claude/projects/**/*.jsonl` | `message.usage` on each assistant line |
| Codex | `~/.codex/**/rollout-*.jsonl.zst` | `token_usage_record` payloads |

Both record real per-request counts, so the totals are measured rather than
estimated. Requests are de-duplicated on `requestId` / `response_id`, which
matters because retries and resumed sessions write the same request twice.

Other assistants were checked and do not keep usable counts locally: Copilot CLI
logs carry no token fields, aider stores only analytics and a price cache, and
Antigravity's session folders are empty. Add a provider by writing one `scan_*`
function that calls `wrap.record(...)`.

## Reading the output

**Cache reads dominate.** Agent sessions resend the same context every turn, and
it is billed at a fraction of the input rate. Counting it is honest, and it is
why a heavy year reaches billions of tokens.

**The money figure is list price, not your bill.** It values the traffic at
public per-million API rates to answer "what did the subscription cover". Prices
live in the `PRICES` table at the top of `wrap.py`. Anthropic rows are
first-party rates; others are public list rates and are marked as estimates on
the page. A model with no row is billed at `FALLBACK_PRICE` and named in the
notes, so an unpriced model never disappears silently.

**The window is usually shorter than a year.** These tools keep only recent
session files, so the count starts at the oldest transcript still on disk. The
calendar draws days outside that window as outlines rather than quiet days.

## Sharing it

`index.html` is self-contained apart from its data. Opened without
`wrap-data.js` it shows a clearly labelled example year and a control to load
any `wrap-data.json`, so the page can be published without carrying your
numbers with it. Use `--redact` first if project names are sensitive.
