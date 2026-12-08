import fs from "node:fs";
import os from "node:os";
import path from "node:path";

/**
 * Default location of the OpenCode data directory.
 *
 * The Python uses os.path.expanduser("~/.local/share/opencode") with no
 * platform branch at all -- OpenCode puts its database there on Windows too
 * (C:\Users\<name>\.local\share\opencode), so there is no XDG/APPDATA split to
 * port. Kept as a function so the caller can pass an explicit root instead.
 */
export function defaultOpencodeRoot() {
  return path.join(os.homedir(), ".local", "share", "opencode");
}

/**
 * Python's `int(x or 0)`: anything falsy (missing, null, 0, "") is 0, and a
 * float is truncated toward zero rather than rounded.
 *
 * Divergence worth knowing: on a non-numeric string Python raises ValueError
 * and the whole scan dies; here it becomes 0. Token fields are always numbers
 * in practice, so this only changes behaviour on data that would have crashed.
 */
function toInt(value) {
  if (!value) return 0;
  const n = Number(value);
  return Number.isFinite(n) ? Math.trunc(n) : 0;
}

/**
 * OpenCode keeps one SQLite database. Every assistant message carries a
 * tokens object and the cost the provider actually charged.
 */
export async function scanOpencode(wrap, root, progress) {
  const db = path.join(root ?? defaultOpencodeRoot(), "opencode.db");
  if (!fs.existsSync(db)) return;

  // node:sqlite only exists on Node 22.5+. The Python equivalent is the
  // `import zstandard` guard in the Codex scanner: note it and skip, never
  // take the whole wrap down over one missing source.
  let DatabaseSync;
  try {
    ({ DatabaseSync } = await import("node:sqlite"));
  } catch {
    wrap.notes.push("OpenCode was skipped: this Node has no node:sqlite (needs Node 22.5+).");
    return;
  }

  // Read-only, exactly like the Python's "file:...?mode=ro" URI: this is the
  // user's live database and must never be written to or locked for writing.
  let con;
  try {
    con = new DatabaseSync(db, { readOnly: true });
  } catch (exc) {
    wrap.notes.push(`Could not read the OpenCode database (${exc && exc.message ? exc.message : exc}).`);
    return;
  }

  try {
    // Session rows carry the project directory and the human title; messages
    // only carry the session id, so this map is the join.
    const where = new Map();
    for (const row of con.prepare("select id, directory, title from session").all()) {
      where.set(row.id, [row.directory, row.title]);
    }

    const rows = con.prepare("select id, session_id, data from message order by time_created").all();
    const total = rows.length;
    for (let i = 0; i < total; i++) {
      const sid = rows[i].session_id;
      const raw = rows[i].data;
      if (progress && i % 400 === 0) progress("opencode", i, total);

      let o;
      try {
        o = JSON.parse(raw);
      } catch {
        continue;
      }
      if (o === null || typeof o !== "object") continue;

      if (o.role === "user") {
        wrap.prompts++;
        continue;
      }
      if (o.role !== "assistant") continue;

      const tk = o.tokens || {};
      const cache = tk.cache || {};
      const input = toInt(tk.input);
      const output = toInt(tk.output);
      const cacheRead = toInt(cache.read);
      const cacheWrite = toInt(cache.write);
      const thinking = toInt(tk.reasoning);
      if (input + output + cacheRead + cacheWrite <= 0) continue;

      const when = o.time || {};
      const ms = when.created || when.completed;
      if (!ms) continue;
      // OpenCode stores epoch milliseconds. The Python builds an aware
      // datetime in the local zone so its hour/weekday buckets are local; a JS
      // Date is the same absolute instant and reads local through getHours()
      // and friends, so no offset arithmetic belongs here.
      const stamp = new Date(ms);

      // cost is what OpenCode recorded for the request; 0.0 is a real
      // answer for a free model, so only a missing key falls back.
      const reported = o.cost;
      const cost = typeof reported === "number" ? reported : null;

      const [directory, title] = where.get(sid) ?? [null, null];
      wrap.record({
        provider: "opencode",
        when: stamp,
        model: o.modelID ?? null,
        input,
        output,
        cacheRead,
        cacheWrite,
        thinking,
        project: directory,
        session: sid,
        sessionLabel: title,
        cost,
      });
    }
    if (progress) progress("opencode", total, total);
  } finally {
    con.close();
  }
}

export default scanOpencode;
