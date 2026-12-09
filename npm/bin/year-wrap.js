#!/usr/bin/env node
/**
 * year-wrap: count the tokens your AI coding tools spent, and show them.
 *
 *   npx year-wrap                 scan this year, then open the deck
 *   npx year-wrap --all           everything still on disk
 *   npx year-wrap --year 2025
 *   npx year-wrap --no-open       don't open a browser
 *   npx year-wrap --json          print the payload and exit, scan only
 *
 * The scan reads local session files and makes no network calls. Results are
 * kept in ~/.year-wrap so a second run opens instantly and nothing is written
 * near the package itself.
 */
// node:sqlite is still flagged experimental, so importing it prints a warning
// at anyone who runs this. Reading OpenCode's database is not an experiment
// the person asked to take part in, and the warning is not about their data.
const emit = process.emit;
process.emit = function (name, data, ...rest) {
  if (name === "warning" && data && data.name === "ExperimentalWarning" &&
      /SQLite/i.test(String(data.message))) return false;
  return emit.call(this, name, data, ...rest);
};

import { mkdirSync, existsSync, writeFileSync, readFileSync } from "node:fs";
import { homedir, platform } from "node:os";
import { join, dirname } from "node:path";
import { fileURLToPath } from "node:url";
import { spawn } from "node:child_process";
import { run } from "../src/core.js";
import { createWrapServer } from "../src/server.js";

const HERE = dirname(fileURLToPath(import.meta.url));
const PUBLIC = join(HERE, "..", "public");
const HOME = join(homedir(), ".year-wrap");
const DATA = join(HOME, "wrap-data.json");
const DATA_JS = join(HOME, "wrap-data.js");

function parseArgs(argv) {
  const o = { years: null, port: 8787, open: true, json: false, redact: false, scanOnly: false, handle: "" };
  const yearsWanted = new Set();
  for (let i = 0; i < argv.length; i++) {
    const a = argv[i];
    if (a === "--all") { o.all = true; }
    else if (a === "--year") { yearsWanted.add(Number(argv[++i])); }
    else if (a === "--port") { o.port = Number(argv[++i]); }
    else if (a === "--no-open") { o.open = false; }
    else if (a === "--redact") { o.redact = true; }
    else if (a === "--as") { o.handle = String(argv[++i] || "").trim().replace(/^@+/, ""); }
    else if (a === "--json") { o.json = true; o.open = false; o.scanOnly = true; }
    else if (a === "--help" || a === "-h") { o.help = true; }
  }
  if (!o.all) o.years = yearsWanted.size ? yearsWanted : new Set([new Date().getFullYear()]);
  return o;
}

const HELP = `
  year-wrap   your AI coding year, counted on this machine

    npx year-wrap                this year, then open the deck
    npx year-wrap --all          everything still on disk
    npx year-wrap --year 2025    one year, repeatable
    npx year-wrap --json         print the payload, scan only
    npx year-wrap --redact       replace project names with pseudonyms
    npx year-wrap --as srajan    put a name on the card
    npx year-wrap --port 9000
    npx year-wrap --no-open

  Reads Claude Code, Codex and OpenCode session files. Uploads nothing.
`;

/** A progress line that rewrites itself, so a long scan says what it is on. */
function reporter() {
  const tty = process.stderr.isTTY;
  let last = "";
  return (phase, done, total) => {
    if (!tty) return;
    const line = total > 1
      ? `  ${phase}  ${String(done).padStart(String(total).length)} / ${total}`
      : `  ${phase}`;
    if (line === last) return;
    last = line;
    process.stderr.write("\r" + line.padEnd(46));
  };
}

function openBrowser(url) {
  const p = platform();
  const [cmd, args] = p === "win32" ? ["cmd", ["/c", "start", "", url]]
    : p === "darwin" ? ["open", [url]]
      : ["xdg-open", [url]];
  try {
    spawn(cmd, args, { stdio: "ignore", detached: true }).unref();
  } catch { /* a browser that will not open is not a reason to fail the run */ }
}

function human(n) {
  for (const [unit, size] of [["T", 1e12], ["B", 1e9], ["M", 1e6], ["K", 1e3]]) {
    if (n >= size) return (n / size).toFixed(2) + unit;
  }
  return String(Math.round(n));
}

const opts = parseArgs(process.argv.slice(2));
if (opts.help) { console.log(HELP); process.exit(0); }

mkdirSync(HOME, { recursive: true });

if (opts.scanOnly) {
  const data = await run({ years: opts.years, redact: opts.redact, handle: opts.handle, progress: reporter() });
  if (process.stderr.isTTY) process.stderr.write("\r" + " ".repeat(46) + "\r");
  writeFileSync(DATA, JSON.stringify(data, null, 1), "utf8");
  writeFileSync(DATA_JS, "window.WRAP_DATA = " + JSON.stringify(data) + ";\n", "utf8");
  if (opts.json) process.stdout.write(JSON.stringify(data, null, 1) + "\n");
  process.exit(0);
}

// A name given on the command line is applied to a scan already on disk
// before anything can be served, so the page never shows the old one.
if (opts.handle && existsSync(DATA)) {
  try {
    const d = JSON.parse(readFileSync(DATA, "utf8"));
    if (d.handle !== opts.handle) {
      d.handle = opts.handle;
      writeFileSync(DATA, JSON.stringify(d, null, 1), "utf8");
      writeFileSync(DATA_JS, "window.WRAP_DATA = " + JSON.stringify(d) + ";\n", "utf8");
    }
  } catch (e) {
    // a cache we cannot read is not worth a crash: the page can rescan
  }
}

const { server, doScan } = createWrapServer({
  publicDir: PUBLIC, dataFile: DATA, jsFile: DATA_JS, years: opts.years, handle: opts.handle,
});

// A port somebody else is holding is not a reason to make anyone pick a
// number; step along until one is free.
function listen(port, tries = 12) {
  return new Promise((resolve, reject) => {
    const onError = (err) => {
      if (err.code === "EADDRINUSE" && tries > 0) {
        server.removeListener("error", onError);
        resolve(listen(port + 1, tries - 1));
      } else reject(err);
    };
    server.once("error", onError);
    server.listen(port, "127.0.0.1", () => {
      server.removeListener("error", onError);
      resolve(port);
    });
  });
}

const port = await listen(opts.port);
const url = `http://127.0.0.1:${port}/`;

console.log(`\n  Year Wrap   ${url}`);
console.log(`  data        ${existsSync(DATA) ? "ready" : "none yet, scanning now"}`);
console.log("  stop        ctrl-c\n");

// Nothing counted here yet means there is no decision to make: start. A scan
// that has already run is left alone, because repeating it on every launch is
// a minute of work nobody asked for.
if (!existsSync(DATA)) {
  doScan({ years: opts.years, redact: opts.redact, handle: opts.handle, subs: {} }).then(() => {
    const d = JSON.parse(readFileSync(DATA, "utf8"));
    console.log(`  counted     ${human(d.totals.total)} tokens across ${d.totals.requests} requests\n`);
  }).catch(() => { });
}

if (opts.open) openBrowser(url);
