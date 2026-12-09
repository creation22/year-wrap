/**
 * The local server, so the scan runs from the page.
 *
 * Same routes as the Python serve.py, because index.html is shared between
 * them and a page that works under one and not the other is a page nobody can
 * trust. Binds to loopback only; the scan makes no network calls at all.
 */
import { createServer } from "node:http";
import { existsSync, readFileSync, writeFileSync, statSync, readdirSync } from "node:fs";
import { extname, join, normalize, sep } from "node:path";
import { run } from "./core.js";

const TYPES = {
  ".html": "text/html; charset=utf-8",
  ".js": "application/javascript; charset=utf-8",
  ".css": "text/css; charset=utf-8",
  ".json": "application/json; charset=utf-8",
  ".svg": "image/svg+xml",
  ".png": "image/png",
  ".woff2": "font/woff2",
};
const MAX_BODY = 64 * 1024;

export function createWrapServer({ publicDir, dataFile, jsFile, years }) {
  // One scan at a time; the page polls /api/progress while it runs.
  const state = { state: "idle", phase: "", done: 0, total: 0, error: null, finished_at: null };
  let running = false;

  const sendJSON = (res, obj, code = 200) => {
    const body = Buffer.from(JSON.stringify(obj));
    res.writeHead(code, {
      "Content-Type": "application/json",
      "Content-Length": body.length,
      "Cache-Control": "no-store",
    });
    res.end(body);
  };

  async function doScan(opts) {
    running = true;
    Object.assign(state, { state: "running", phase: "starting", done: 0, total: 0, error: null });
    try {
      const data = await run({
        ...opts,
        progress: (phase, done, total) => Object.assign(state, { phase, done, total }),
      });
      writeFileSync(dataFile, JSON.stringify(data, null, 1), "utf8");
      writeFileSync(jsFile, "window.WRAP_DATA = " + JSON.stringify(data) + ";\n", "utf8");
      Object.assign(state, {
        state: "done", phase: "done",
        finished_at: new Date().toISOString().slice(0, 19),
      });
    } catch (err) {
      console.error(err);
      Object.assign(state, { state: "error", error: `${err.name}: ${err.message}` });
    } finally {
      running = false;
    }
  }

  const server = createServer(async (req, res) => {
    const path = (req.url || "/").split("?")[0];

    // ---------------------------------------------------------- GET
    if (req.method === "GET") {
      if (path.startsWith("/api/status")) {
        const has = existsSync(dataFile);
        return sendJSON(res, {
          ok: true,
          has_data: has,
          generated_at: has
            ? new Date(statSync(dataFile).mtimeMs).toISOString().slice(0, 19) : null,
          years: availableYears(),
          providers: [
            { id: "claude", label: "Claude Code", default_sub: 100 },
            { id: "codex", label: "Codex", default_sub: 20 },
            { id: "opencode", label: "OpenCode", default_sub: 0 },
          ],
          scanning: state.state === "running",
          can_share: false,
        });
      }
      if (path.startsWith("/api/progress")) return sendJSON(res, state);
      if (path.startsWith("/api/data")) {
        if (!existsSync(dataFile)) return sendJSON(res, { ok: false, error: "no data yet" }, 404);
        return sendJSON(res, JSON.parse(readFileSync(dataFile, "utf8")));
      }
      if (path.startsWith("/api/")) return sendJSON(res, { ok: false, error: "unknown endpoint" }, 404);

      // The scan writes wrap-data.js beside the JSON so the page also works
      // opened off the disk. Before the first scan it has to exist anyway, or
      // the page logs a 404 it cannot do anything about.
      if (path.startsWith("/wrap-data.js")) {
        const body = existsSync(jsFile)
          ? readFileSync(jsFile)
          : Buffer.from("/* no scan yet */\n");
        res.writeHead(200, {
          "Content-Type": TYPES[".js"], "Content-Length": body.length, "Cache-Control": "no-store",
        });
        return res.end(body);
      }

      // Static, confined to publicDir: a request may not climb out of it.
      const rel = normalize(decodeURIComponent(path === "/" ? "/index.html" : path))
        .replace(/^([.][.][\\/])+/, "");
      const file = join(publicDir, rel);
      if (!file.startsWith(publicDir + sep) && file !== join(publicDir, "index.html")) {
        res.writeHead(403); return res.end("no");
      }
      if (!existsSync(file) || statSync(file).isDirectory()) {
        res.writeHead(404); return res.end("not found");
      }
      const body = readFileSync(file);
      res.writeHead(200, {
        "Content-Type": TYPES[extname(file).toLowerCase()] || "application/octet-stream",
        "Content-Length": body.length,
        "Cache-Control": "no-store",
      });
      return res.end(body);
    }

    // ---------------------------------------------------------- POST
    if (req.method === "POST" && path.startsWith("/api/scan")) {
      let size = 0;
      const chunks = [];
      for await (const c of req) {
        size += c.length;
        if (size > MAX_BODY) return sendJSON(res, { ok: false, error: "request too large" }, 413);
        chunks.push(c);
      }
      let body;
      try {
        body = JSON.parse(Buffer.concat(chunks).toString("utf8") || "{}");
      } catch {
        return sendJSON(res, { ok: false, error: "bad JSON" }, 400);
      }
      if (typeof body !== "object" || body === null) {
        return sendJSON(res, { ok: false, error: "bad request" }, 400);
      }

      let wantYears = years;
      const y = body.year;
      if (y === null || y === undefined || y === "" || y === "all") wantYears = null;
      else if (Number.isFinite(Number(y))) wantYears = new Set([Number(y)]);
      else return sendJSON(res, { ok: false, error: "year must be a number or 'all'" }, 400);

      const subs = {};
      for (const [pid, v] of Object.entries(body.subs || {})) {
        if (["claude", "codex", "opencode"].includes(pid) && Number.isFinite(Number(v))) {
          subs[pid] = Math.max(0, Number(v));
        }
      }

      // A name the person typed into their own page. Kept to plain characters
      // and a sane length, then written only into the local payload.
      const handle = String(body.handle || "").trim().replace(/^@+/, "")
        .replace(/[^A-Za-z0-9_.-]/g, "").slice(0, 30);

      if (running) return sendJSON(res, { ok: false, error: "a scan is already running" }, 409);
      doScan({ years: wantYears, redact: !!body.redact, subs, handle });
      return sendJSON(res, { ok: true });
    }

    sendJSON(res, { ok: false, error: "unknown endpoint" }, 404);
  });

  return { server, state, doScan, isRunning: () => running };
}

/** This year back to the oldest Codex session on disk, like the Python. */
function availableYears() {
  const now = new Date().getFullYear();
  let oldest = now;
  try {
    const dir = join(process.env.HOME || process.env.USERPROFILE || "", ".codex", "sessions");
    for (const name of readdirSync(dir)) {
      if (/^\d{4}$/.test(name)) oldest = Math.min(oldest, Number(name));
    }
  } catch { /* no Codex history: this year is enough */ }
  const out = [];
  for (let y = now; y >= Math.min(oldest, now - 2); y--) out.push(y);
  return out;
}
