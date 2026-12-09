/**
 * The counting itself, ported from wrap.py one behaviour at a time.
 *
 * Parity with the Python is the whole point of this file: the same machine
 * scanned twice, once each way, has to produce the same numbers, or one of
 * them is lying. Three places where the two languages disagree by default are
 * handled explicitly below, and each is the kind of difference that shifts
 * every row quietly rather than failing loudly:
 *
 *   rounding   Python rounds halves to even; JavaScript rounds them up.
 *   weekdays   Python counts Monday as 0; JavaScript counts Sunday as 0.
 *   timestamps Python writes a local ISO string carrying its UTC offset.
 */
import { scanClaude } from "./scan-claude.js";
import { scanCodex } from "./scan-codex.js";
import { scanOpencode } from "./scan-opencode.js";

// ---------------------------------------------------------------- pricing
// Public list prices per 1M tokens: (in, out, cache_read, cache_write).
// Anthropic rows are first-party API rates; the rest are public list rates
// and are flagged as estimates in the output.
export const PRICES = new Map(Object.entries({
  "claude-fable-5-2": [8.0, 40.0, 0.2, 10.0],
  "claude-fable-5-1": [10.0, 50.0, 0.2, 12.5],
  "claude-fable-5": [10.0, 50.0, 1.0, 12.5],
  "claude-opus-5-5": [4.0, 20.0, 0.2, 5.0],
  "claude-opus-5": [5.0, 25.0, 0.5, 6.25],
  "claude-opus-4-8": [5.0, 25.0, 0.5, 6.25],
  "claude-opus-4-7": [5.0, 25.0, 0.5, 6.25],
  "claude-opus-4-6": [5.0, 25.0, 0.5, 6.25],
  "claude-opus-4-5": [5.0, 25.0, 0.5, 6.25],
  "claude-sonnet-5-5": [2.0, 10.0, 0.1, 2.5],
  "claude-sonnet-5": [2.0, 10.0, 0.2, 2.5],
  "claude-sonnet-4-6": [3.0, 15.0, 0.3, 3.75],
  "claude-sonnet-4-5": [3.0, 15.0, 0.3, 3.75],
  "claude-haiku-5-5": [0.1, 0.5, 0.01, 0.125],
  "claude-haiku-4-5": [1.0, 5.0, 0.1, 1.25],
  "gpt-6.1-sol": [1.25, 10.0, 0.125, 1.25],
  "gpt-6": [1.25, 10.0, 0.125, 1.25],
  "codex-auto-review": [0.25, 2.0, 0.025, 0.25],
  "gpt-5.3-codex": [1.25, 10.0, 0.125, 1.25],
  "gpt-5.2-codex": [1.25, 10.0, 0.125, 1.25],
  "gpt-5.1-codex": [1.25, 10.0, 0.125, 1.25],
  "gpt-5-codex": [1.25, 10.0, 0.125, 1.25],
  "gpt-5": [1.25, 10.0, 0.125, 1.25],
  "codex-mini": [0.25, 2.0, 0.025, 0.25],
  "glm-5.3": [1.4, 4.4, 0.14, 1.75],
  "glm-5.2": [1.1, 4.1, 0.11, 1.38],
  "glm-4.7": [0.6, 1.75, 0.06, 0.75],
  "qwen-3.8-flash": [0.15, 0.47, 0.02, 0.19],
}));
export const FALLBACK_PRICE = [2.0, 10.0, 0.2, 2.5];
export const ESTIMATED_VENDORS = new Set(["codex"]);
export const REPORTED_COST_PROVIDERS = new Set(["opencode"]);

export const PROVIDERS = new Map(Object.entries({
  claude: { label: "Claude Code", vendor: "Anthropic", default_sub: 100.0 },
  codex: { label: "Codex", vendor: "OpenAI", default_sub: 20.0 },
  opencode: { label: "OpenCode", vendor: "Mixed", default_sub: 0.0 },
}));

// Surplus Intelligence resells bulk and leftover provider quota, so the same
// model is served at a discount off the provider's own rate. It publishes a
// headline discount per provider, not a per-model table, so a per-provider
// factor is the most precise thing available. Live market figures: re-read
// them before quoting the result.
export const SURPLUS_DISCOUNT = new Map(Object.entries({
  Anthropic: 0.79, OpenAI: 0.97, Google: 0.996, xAI: 0.991,
}));
export const SURPLUS_REALIZED = 0.807;
export const SURPLUS_SOURCE = "surplusintelligence.ai, read 2026-12-08";

export function priceFor(model) {
  if (!model) return [FALLBACK_PRICE, true];
  const m = model.toLowerCase();
  if (PRICES.has(m)) return [PRICES.get(m), false];
  // longest matching prefix, so claude-opus-5-5-something still prices
  let best = null;
  for (const key of PRICES.keys()) {
    if (m.startsWith(key) && (best === null || key.length > best.length)) best = key;
  }
  return best ? [PRICES.get(best), false] : [FALLBACK_PRICE, true];
}

export function costOf(model, inp, out, cread, cwrite) {
  const [[pi, po, pr, pw], guessed] = priceFor(model);
  return [(inp * pi + out * po + cread * pr + cwrite * pw) / 1e6, guessed];
}

// ---------------------------------------------------------------- numbers
/** Python's round(): halves go to the even neighbour, not always upward. */
export function rnd(x, digits = 0) {
  if (!Number.isFinite(x)) return x;
  const f = 10 ** digits;
  const y = x * f;
  const low = Math.floor(y);
  const rest = y - low;
  let r;
  if (rest > 0.5) r = low + 1;
  else if (rest < 0.5) r = low;
  else r = low % 2 === 0 ? low : low + 1;
  return r / f;
}

const pad = (n, w = 2) => String(n).padStart(w, "0");

/** The local wall clock with its UTC offset, as Python's isoformat writes it. */
export function isoLocal(d) {
  const off = -d.getTimezoneOffset();
  const sign = off >= 0 ? "+" : "-";
  const a = Math.abs(off);
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}` +
    `T${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}` +
    `${sign}${pad(Math.floor(a / 60))}:${pad(a % 60)}`;
}

export const ymd = (d) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
export const ym = (d) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}`;
/** Monday is 0, as Python's weekday() has it. */
export const weekday = (d) => (d.getDay() + 6) % 7;

export function parseTs(s) {
  if (!s) return null;
  const d = new Date(String(s).replace(/Z$/, "+00:00"));
  return Number.isNaN(d.getTime()) ? null : d;
}

// ---------------------------------------------------------------- buckets
export class Bucket {
  constructor() {
    this.inp = 0; this.out = 0; this.cread = 0; this.cwrite = 0;
    this.think = 0; this.reqs = 0; this.cost = 0;
  }
  add(inp, out, cread, cwrite, think, cost) {
    this.inp += inp; this.out += out; this.cread += cread;
    this.cwrite += cwrite; this.think += think; this.reqs += 1; this.cost += cost;
  }
  get total() { return this.inp + this.out + this.cread + this.cwrite; }
  asObject() {
    return {
      input: this.inp, output: this.out, cache_read: this.cread,
      cache_write: this.cwrite, thinking: this.think, total: this.total,
      requests: this.reqs, cost: rnd(this.cost, 4),
    };
  }
}

/** A Map that makes a Bucket on first touch, like Python's defaultdict. */
function tree() {
  const m = new Map();
  m.at = (k) => {
    let b = m.get(k);
    if (!b) { b = new Bucket(); m.set(k, b); }
    return b;
  };
  return m;
}

function bump(map, key, by = 1) { map.set(key, (map.get(key) || 0) + by); }
function addTo(map, key, value) {
  let s = map.get(key);
  if (!s) { s = new Set(); map.set(key, s); }
  s.add(value);
}

// ---------------------------------------------------------------- the wrap
export class Wrap {
  constructor(years, redact) {
    this.years = years;              // null = everything on disk
    this.redact = redact;
    this.total = new Bucket();
    this.byProvider = tree();
    this.byModel = tree();
    this.byMonth = tree();
    this.byDay = tree();
    this.byHour = tree();
    this.byWeekday = tree();
    this.byProject = tree();
    this.providerMonths = new Map();
    this.providerDays = new Map();
    this.sessionsBy = new Map();
    this.sessionTokens = new Map();  // "provider\u0000sid" -> tokens
    this.sessionLabel = new Map();
    this.tools = new Map();
    this.prompts = 0;
    this.branches = new Set();
    this.biggestRequest = null;
    this.guessedModels = new Set();
    this.firstTs = null;
    this.lastTs = null;
    this.filesRead = 0;
    this.notes = [];
    this._projCache = new Map();
    this._projOrder = [];
  }

  inScope(when) {
    if (!this.years) return true;
    return this.years.has(when.getFullYear());
  }

  toolCall(name) { bump(this.tools, name); }

  record(e) {
    const when = e.when;
    if (!when || !this.inScope(when)) return;
    // "<synthetic>" and friends are generated locally and never billed.
    if (e.model && e.model.startsWith("<")) return;

    const inp = e.input || 0, out = e.output || 0;
    const cread = e.cacheRead || 0, cwrite = e.cacheWrite || 0;
    const think = e.thinking || 0;

    let cost, guessed;
    if (e.cost === null || e.cost === undefined) {
      [cost, guessed] = costOf(e.model, inp, out, cread, cwrite);
    } else {
      cost = e.cost;     // the tool reported what it actually cost
      guessed = false;
    }
    if (guessed && e.model) this.guessedModels.add(e.model);

    const tot = inp + out + cread + cwrite;
    if (tot <= 0) return;

    const args = [inp, out, cread, cwrite, think, cost];
    this.total.add(...args);
    this.byProvider.at(e.provider).add(...args);
    this.byModel.at(e.model || "unknown").add(...args);
    const month = ym(when), day = ymd(when);
    this.byMonth.at(month).add(...args);
    this.byDay.at(day).add(...args);
    this.byHour.at(String(when.getHours())).add(...args);
    this.byWeekday.at(String(weekday(when))).add(...args);
    addTo(this.providerMonths, e.provider, month);
    addTo(this.providerDays, e.provider, day);
    if (e.project) this.byProject.at(this.projectName(e.project)).add(...args);
    if (e.session) {
      const key = e.provider + "\u0000" + e.session;
      addTo(this.sessionsBy, e.provider, e.session);
      bump(this.sessionTokens, key, tot);
      if (e.sessionLabel && !this.sessionLabel.has(key)) {
        this.sessionLabel.set(key, e.sessionLabel);
      }
    }

    if (this.biggestRequest === null || tot > this.biggestRequest.tokens) {
      this.biggestRequest = {
        tokens: tot, model: e.model || null, provider: e.provider,
        when: isoLocal(when),
        project: e.project ? this.projectName(e.project) : null,
      };
    }
    if (this.firstTs === null || when < this.firstTs) this.firstTs = when;
    if (this.lastTs === null || when > this.lastTs) this.lastTs = when;
  }

  projectName(cwd) {
    if (!cwd) return "unknown";
    if (this._projCache.has(cwd)) return this._projCache.get(cwd);
    const parts = String(cwd).replace(/[\\/]+$/, "").split(/[\\/]+/);
    let name = "unknown";
    for (let i = parts.length - 1; i >= 0; i--) {
      const p = parts[i];
      if (p && !/^[A-Za-z]:$/.test(p)) { name = p; break; }
    }
    if (this.redact) {
      this._projOrder.push(name);
      // A stable pseudonym from a hash, so two runs agree on what to call it.
      let h = 0n;
      for (const ch of name) h = (h * 131n + BigInt(ch.codePointAt(0))) % (1n << 160n);
      name = "Project " + String.fromCharCode(65 + Number(h % 26n)) +
        String(Number((h / 26n) % 90n) + 10);
    }
    this._projCache.set(cwd, name);
    return name;
  }
}

// ---------------------------------------------------------------- assembly
export function streaks(days) {
  if (!days.length) return { longest: 0, start: null, end: null };
  const ds = [...days].sort().map((d) => new Date(d + "T00:00:00"));
  let best = 1, cur = 1;
  let bstart = ds[0], bend = ds[0], cstart = ds[0];
  for (let i = 1; i < ds.length; i++) {
    const gap = Math.round((ds[i] - ds[i - 1]) / 86400000);
    if (gap === 1) cur += 1; else { cur = 1; cstart = ds[i]; }
    if (cur > best) { best = cur; bstart = cstart; bend = ds[i]; }
  }
  return { longest: best, start: ymd(bstart), end: ymd(bend) };
}

/** Buckets as rows, heaviest first. Ties keep insertion order, as in Python. */
function top(map, n) {
  const rows = [...map.entries()].sort((a, b) => b[1].total - a[1].total);
  return (n ? rows.slice(0, n) : rows).map(([k, v]) => ({ name: k, ...v.asObject() }));
}

function biggestEntry(map) {
  let bk = null, bv = new Bucket();
  for (const [k, v] of map) if (bk === null || v.total > bv.total) { bk = k; bv = v; }
  return [bk, bv];
}

export function build(wrap, subs, years) {
  const t = wrap.total;
  const days = [...wrap.byDay.keys()].sort();

  const busiest = biggestEntry(wrap.byDay);
  const peakHour = biggestEntry(wrap.byHour);
  const peakDow = biggestEntry(wrap.byWeekday);

  let night = 0;
  for (let h = 0; h < 6; h++) if (wrap.byHour.has(String(h))) night += wrap.byHour.get(String(h)).total;
  let weekend = 0;
  for (const d of ["5", "6"]) if (wrap.byWeekday.has(d)) weekend += wrap.byWeekday.get(d).total;

  const prov = [];
  const surplusRows = [];
  let subTotal = 0;
  const provOrder = [...wrap.byProvider.entries()].sort((a, b) => b[1].total - a[1].total);
  for (const [pid, b] of provOrder) {
    const meta = PROVIDERS.get(pid) || { label: pid, vendor: pid };
    const months = (wrap.providerMonths.get(pid) || new Set()).size;
    const monthly = pid in subs ? subs[pid] : (meta.default_sub || 0);
    const paid = monthly * months;
    subTotal += paid;
    const vendor = meta.vendor || pid;
    const cut = SURPLUS_DISCOUNT.has(vendor) ? SURPLUS_DISCOUNT.get(vendor) : SURPLUS_REALIZED;
    surplusRows.push({
      id: pid, label: meta.label, vendor,
      published: SURPLUS_DISCOUNT.has(vendor), discount: cut,
      tokens: b.total, list: rnd(b.cost, 2),
      surplus: rnd(b.cost * (1 - cut), 2), saved: rnd(b.cost * cut, 2),
    });
    prov.push({
      id: pid, label: meta.label, vendor,
      months_active: months,
      days_active: (wrap.providerDays.get(pid) || new Set()).size,
      sessions: (wrap.sessionsBy.get(pid) || new Set()).size,
      monthly_price: monthly,
      subscription_paid: rnd(paid, 2),
      api_equivalent: rnd(b.cost, 2),
      multiple: paid ? rnd(b.cost / paid, 2) : null,
      estimated_pricing: ESTIMATED_VENDORS.has(pid),
      ...b.asObject(),
    });
  }

  const sess = [...wrap.sessionTokens.entries()]
    .sort((a, b) => b[1] - a[1]).slice(0, 5)
    .map(([key, tok]) => {
      const [pid, sid] = key.split("\u0000");
      return { provider: pid, id: sid.slice(0, 8), tokens: tok };
    });

  const surplusCost = surplusRows.reduce((a, r) => a + r.surplus, 0);
  const surplus = {
    rows: [...surplusRows].sort((a, b) => b.saved - a.saved),
    list_total: rnd(t.cost, 2),
    surplus_total: rnd(surplusCost, 2),
    saved: rnd(t.cost - surplusCost, 2),
    share: t.cost ? rnd(1 - surplusCost / t.cost, 4) : 0,
    subscriptions_paid: rnd(subTotal, 2),
    // Positive when Surplus would have beaten what was actually paid.
    vs_subscriptions: rnd(subTotal - surplusCost, 2),
    source: SURPLUS_SOURCE,
    realized: SURPLUS_REALIZED,
    note: "Surplus publishes one headline discount per provider, not a per-model " +
      "rate card, so the provider figure is applied to the whole leg. It " +
      "prices no cache read separately, and states no fee on top.",
  };

  const naive = t.inp + t.cread + t.cwrite;  // what input would have cost uncached
  const empty = new Bucket().asObject();
  const span = (map, keys) => keys.map((k) =>
    ({ name: k, ...(map.has(k) ? map.get(k).asObject() : empty) }));

  return {
    generated_at: isoLocal(new Date()).slice(0, 19),
    scanner_notes: [...wrap.notes],
    scope: {
      years: years ? [...years].sort((a, b) => a - b) : "all",
      first_activity: wrap.firstTs ? isoLocal(wrap.firstTs) : null,
      last_activity: wrap.lastTs ? isoLocal(wrap.lastTs) : null,
      files_scanned: wrap.filesRead,
      redacted: wrap.redact,
    },
    totals: {
      ...t.asObject(),
      prompts: wrap.prompts,
      sessions: [...wrap.sessionsBy.values()].reduce((a, s) => a + s.size, 0),
      days_active: days.length,
      projects: wrap.byProject.size,
      branches: wrap.branches.size,
      tool_calls: [...wrap.tools.values()].reduce((a, n) => a + n, 0),
      cache_hit_rate: naive ? rnd(t.cread / naive, 4) : 0,
    },
    money: {
      api_equivalent: rnd(t.cost, 2),
      subscriptions_paid: rnd(subTotal, 2),
      multiple: subTotal ? rnd(t.cost / subTotal, 2) : null,
      note: "API list-price value of the same traffic. Non-Anthropic rates are public list estimates.",
    },
    surplus,
    providers: prov,
    models: top(wrap.byModel, 12),
    months: [...wrap.byMonth.keys()].sort().map((m) => ({ name: m, ...wrap.byMonth.get(m).asObject() })),
    days: days.map((d) => ({ name: d, ...wrap.byDay.get(d).asObject() })),
    hours: span(wrap.byHour, [...Array(24).keys()].map(String)),
    weekdays: span(wrap.byWeekday, [...Array(7).keys()].map(String)),
    projects: top(wrap.byProject, 10),
    tools: [...wrap.tools.entries()].sort((a, b) => b[1] - a[1]).slice(0, 12)
      .map(([k, v]) => ({ name: k, count: v })),
    highlights: {
      busiest_day: busiest[0] ? { date: busiest[0], ...busiest[1].asObject() } : null,
      peak_hour: peakHour[0] !== null ? Number(peakHour[0]) : null,
      peak_weekday: peakDow[0] !== null ? Number(peakDow[0]) : null,
      night_share: t.total ? rnd(night / t.total, 4) : 0,
      weekend_share: t.total ? rnd(weekend / t.total, 4) : 0,
      thinking_share: t.out ? rnd(t.think / t.out, 4) : 0,
      biggest_request: wrap.biggestRequest,
      streak: streaks(days),
      top_sessions: sess,
      unpriced_models: [...wrap.guessedModels].sort().slice(0, 10),
    },
  };
}

// ---------------------------------------------------------------- entry
import { existsSync } from "node:fs";
import { homedir } from "node:os";
import { join } from "node:path";

// Every coding tool this looks for, whether or not it can be counted. A tool
// that keeps no readable per-request counts is still reported, because a deck
// that silently counts three of somebody's six subscriptions is telling them
// something untrue about their year.
export const KNOWN_TOOLS = [
  { id: "claude", label: "Claude Code", vendor: "Anthropic", counted: true,
    paths: [".claude"] },
  { id: "codex", label: "Codex", vendor: "OpenAI", counted: true,
    paths: [".codex"] },
  { id: "opencode", label: "OpenCode", vendor: "Mixed", counted: true,
    paths: [".local/share/opencode", ".opencode"] },

  { id: "antigravity", label: "Antigravity", vendor: "Google", counted: false,
    paths: [".gemini/antigravity"],
    why: "stores its conversations as protocol buffers with no published schema" },
  { id: "gemini", label: "Gemini CLI", vendor: "Google", counted: false,
    paths: [".gemini/tmp"],
    why: "keeps transcripts without per-request token counts" },
  { id: "cursor", label: "Cursor", vendor: "Anysphere", counted: false,
    paths: ["AppData/Roaming/Cursor", "Library/Application Support/Cursor", ".config/Cursor"],
    why: "keeps usage on its own servers, not on this machine" },
  { id: "copilot", label: "Copilot CLI", vendor: "GitHub", counted: false,
    paths: [".copilot"],
    why: "writes logs with no token counts in them" },
  { id: "cline", label: "Cline", vendor: "Cline", counted: false,
    paths: [".cline"],
    why: "records sessions without the usage each one spent" },
  { id: "aider", label: "aider", vendor: "aider", counted: false,
    paths: [".aider"],
    why: "writes its costs beside each project rather than in one place" },
  { id: "windsurf", label: "Windsurf", vendor: "Codeium", counted: false,
    paths: [".codeium/windsurf"],
    why: "keeps usage on its own servers, not on this machine" },
  { id: "goose", label: "goose", vendor: "Block", counted: false,
    paths: [".local/share/goose", "AppData/Roaming/Block/goose"],
    why: "not read yet" },
  { id: "zed", label: "Zed", vendor: "Zed", counted: false,
    paths: [".config/zed", "AppData/Roaming/Zed", "Library/Application Support/Zed"],
    why: "keeps usage on its own servers, not on this machine" },
];

/**
 * What is actually installed here. Returns one row per tool found, so the deck
 * can say which of somebody's tools it counted and which it could not.
 */
export function detectTools(home) {
  const found = [];
  for (const t of KNOWN_TOOLS) {
    const where = t.paths.map((rel) => join(home, ...rel.split("/")))
      .find((abs) => existsSync(abs));
    if (!where) continue;
    found.push({
      id: t.id, label: t.label, vendor: t.vendor,
      counted: !!t.counted, why: t.why || "",
    });
  }
  return found;
}

export async function run({ years = null, redact = false, subs = null, handle = "",
  claudeRoot = null, codexRoot = null, opencodeRoot = null, progress = null } = {}) {
  const home = homedir();
  claudeRoot = claudeRoot || join(home, ".claude");
  codexRoot = codexRoot || join(home, ".codex");
  opencodeRoot = opencodeRoot || join(home, ".local", "share", "opencode");

  const wrap = new Wrap(years, redact);
  if (existsSync(claudeRoot)) await scanClaude(wrap, claudeRoot, progress);
  else wrap.notes.push("No Claude Code history found at " + claudeRoot);
  if (existsSync(codexRoot)) await scanCodex(wrap, codexRoot, progress);
  if (existsSync(opencodeRoot)) await scanOpencode(wrap, opencodeRoot, progress);
  if (progress) progress("building", 1, 1);
  const data = build(wrap, subs || {}, years);
  // Which tools are on this machine, counted or not.
  data.tools_found = detectTools(home);
  // A name the person typed themselves. It rides along so the card is signed;
  // nothing sends it anywhere on its own.
  if (handle) data.handle = String(handle).trim().replace(/^@+/, "").slice(0, 30);
  return data;
}
