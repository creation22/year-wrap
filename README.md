# Year Wrap

Your year in tokens, counted from the AI coding sessions already on your machine.

`wrap.py` reads local session history, adds up every request, and writes
`wrap-data.json`. `app/index.html` renders it as a wrapped-style page: totals, what
the same traffic would have cost at API list prices, month bars, an hour-of-day
clock, a day calendar with streaks, models, projects and tools.

Nothing is uploaded. The scanner makes no network calls and the page reads one
local file.

## Run it

Double-click `run.cmd` on Windows, or `./run.sh` on macOS and Linux. Either one
is a one-line wrapper around:

```bash
python serve.py
```

That serves the deck at <http://127.0.0.1:8787> and opens it. **The first run
scans by itself.** Nothing has ever been counted on a fresh copy, so there is no
question to ask: the page starts the scan as it loads and fills in behind the
progress bar. You press nothing.

After that the deck opens on the last scan and leaves it alone, because
re-counting every session file on every page load is a minute of work nobody
asked for. To count again, or to count a different year, use **run the scan** on
the cover: pick a year and set what each subscription costs you per month first.

The launcher finds Python itself. It prefers the `py` launcher, and it will
not accept the Microsoft Store stub that `python` can resolve to on Windows,
because that opens the Store instead of running anything.

If the port is busy it moves to the next free one. If Year Wrap is already
running it opens that page instead of starting a rival copy, so double-clicking
the launcher twice is harmless.

The server binds to localhost only, reads local session files, and makes no
network calls of its own.

### One optional package

Codex stores its sessions zstd-compressed, and nothing in the standard library
reads that format:

```bash
pip install zstandard
```

Without it Codex is skipped. It is skipped **loudly**: the launcher says so
before it starts, and the deck says so on its first card and in the method
notes, because a total that quietly leaves out a whole tool looks confident and
is wrong. Claude Code and OpenCode need no dependency at all.

### Why the page lives in app/

A page opened straight off the disk is not allowed to start anything on your
computer, so it cannot scan. An `index.html` sitting next to `run.cmd` is
therefore a trap: it is the file people reach for, and the one file that
cannot work. No wording fixes a front door that opens onto nothing, so the
page lives in `app/` and `run.cmd` is the only thing in the folder to click.

The server serves `app/` and nothing above it, so the scanner, your scan and
the rest of the source are not reachable over HTTP either.

### Or from the terminal

```bash
python wrap.py                 # the current year
python wrap.py --year 2025     # a specific year, repeatable
python wrap.py --all           # everything on disk
```

Both paths call the same `wrap.run()`, so the page and the CLI cannot drift
apart. The scanner writes `wrap-data.json` (for keeping or sharing) and
`wrap-data.js` (the same payload as a script, so `app/index.html` also works opened
straight off the disk, where browsers block `fetch` on `file://`).

## Sharing

Off by default. With no `YEARWRAP_SHARE_URL` set there is no share button and
the program makes no outbound request at all.

```bash
python receiver.py --port 8900                      # the other side
YEARWRAP_SHARE_URL=http://127.0.0.1:8900/api/wrap python serve.py
```

Press **share my wrap** and a sheet opens before anything moves. It lists what
goes up and what stays, shows the literal JSON under *see the exact data*, and
sends only on the press. You get back a link and a key that takes it down again.

What leaves is built by `share.py`, which names every field it may send. A
whitelist, not a filter: a field added to the scanner later cannot start
publishing itself. Session ids and timezone offsets are not on the list, so a
shared wrap cannot be correlated across time or placed on a map. Project names
are on it, which the sheet says in those words.

`receiver.py` stores each wrap as one JSON file and serves it at `/w/<id>` as
the same deck in read-only mode. It is a reference, not a service: before it
faces the internet it wants a rate limit, a size cap at the proxy, a real store
and a retention policy.

### Endpoints

| Route | Does |
|---|---|
| `GET /api/status` | whether data exists, the years on disk, the providers |
| `POST /api/scan` | start a scan: `{year, redact, subs:{id:usd}}` |
| `GET /api/progress` | `{state, phase, done, total}` while it runs |
| `GET /api/data` | the finished payload |
| `GET /api/share/preview` | the exact bytes a share would send |
| `POST /api/share` | send them, get a link back |
| `POST /api/share/delete` | take a shared wrap down |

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
| `--opencode-root PATH` | OpenCode data dir. Default `~/.local/share/opencode`. |
| `--out PATH` | Where to write the JSON. Default beside the script. |
| `-q` | No progress output. |

Codex sessions are zstd-compressed, so reading them needs `pip install zstandard`.
Without it the scan still runs and skips Codex.

## Where the numbers come from

| Tool | File | Field |
|---|---|---|
| Claude Code | `~/.claude/projects/**/*.jsonl` | `message.usage` on each assistant line |
| Codex | `~/.codex/**/rollout-*.jsonl.zst` | `token_usage_record` payloads |
| OpenCode | `~/.local/share/opencode/opencode.db` | `tokens` and `cost` on each assistant message |

All three record real per-request counts, so the totals are measured rather than
estimated. Requests are de-duplicated on `requestId` / `response_id`, which
matters because retries and resumed sessions write the same request twice.
OpenCode is the one source that also records what each request actually cost, so
its money figure is that number rather than a list-price valuation; the database
is opened read-only.

**What is not counted, and why.** Only a tool that records its own token counts
can be counted. These were checked and keep none: Copilot CLI (logs carry no
token fields), aider (analytics and a price cache only), Cline (its `sessions.db`
has no token columns), Antigravity (empty session folders), Gemini CLI and
`cursor-agent` (logs only). Work done in those tools is missing from the totals
rather than counted as zero. Anything reached through OpenCode, including Grok,
GLM and the other open-weight models, is counted via OpenCode. Add a source by
writing one `scan_*` function that calls `wrap.record(...)` and listing it in
`PROVIDERS`.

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

## The Surplus card

Card 08 reprices the same year through [Surplus
Intelligence](https://www.surplusintelligence.ai), a marketplace where sellers
resell bulk and leftover provider quota. It is the same model served cheaper, not
a cheaper model, so the comparison is like for like.

Surplus publishes one headline discount per provider rather than a per-model rate
card, so `SURPLUS_DISCOUNT` in `wrap.py` holds a factor per provider and
`SURPLUS_REALIZED` (its site-wide trailing-7-day figure) covers a provider with
no published number of its own. Those are live market rates read on a date
recorded in `SURPLUS_SOURCE`; re-read them before quoting the result.

The card deliberately reports two comparisons, because they can disagree. The
saving against API list price is large. The saving against what you actually paid
can be negative: a heavy flat-rate subscription can still beat a discounted
per-token rate, and the card says so when it does.

## The cover, and the share strip

The first card is a landing: the pitch and the run control on the left, a
preview of your own wrap on the right, stacked like a few cards fanned out.
The preview is not a mock-up. Before a scan it carries placeholders; after one
it holds your top project, an era read off the shape of the year, the single
most striking true fact as a badge, a compressed year heatmap and your
headline figures.

The models and projects cards each open with a share strip: three hundred
cells, one per third of a percent of the year, handed out by largest remainder
so they total exactly three hundred and a real share can never round away to
nothing. Reading across says which model or repo is in use and how far it runs
before the next one starts, which a list of bars cannot show at a glance. A
cell takes its step from the same blue ramp as the bar beneath it, so the
strip and the list are one system. The deck has no filters, so a category's
step never moves under it, and every one is named on its own bar: identity is
never carried by colour alone.

## Motion

Each card plays one entrance the first time it is reached, and then stays put:
replaying a reveal on every pass turns a flourish into a tic. Bars grow with
`transform: scaleX/scaleY` rather than `width`/`height`, so a chart of twelve
rows is a composite-only operation; the column charts draw their grid first,
then the columns, then count their headline figures up. The year calendar
fills in as a sweep from January.

Everything is a transition rather than a keyframe, so a reveal caught
mid-flight interpolates from where it is instead of snapping back. The whole
system is scoped to a class the document sets on itself while parsing, so a
page without scripting never hides anything it cannot bring back.

Under `prefers-reduced-motion` the fades that explain what appeared are kept
and every movement is dropped, including the count-ups, which jump straight to
their final value.

## Sharing it

`app/index.html` is self-contained apart from its data. Opened without
`wrap-data.js` it shows a clearly labelled example year and a control to load
any `wrap-data.json`, so the page can be published without carrying your
numbers with it. Use `--redact` first if project names are sensitive.
