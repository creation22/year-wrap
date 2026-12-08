import fs from "node:fs";
import path from "node:path";
import readline from "node:readline";

import { parseTs } from "./core.js";

// Python's int() truncates toward zero; JSON gives us plain numbers, but a
// float or a numeric string must land on the same integer Python would pick.
function toInt(v) {
  const n = Number(v);
  if (!Number.isFinite(n)) return 0;
  return Math.trunc(n);
}

/**
 * Mirror of `glob.glob(os.path.join(root, "projects", "**", "*.jsonl"),
 * recursive=True)`.
 *
 * Two details of Python's glob are load-bearing and reproduced here:
 *  - `**` also matches zero directories, so `projects/*.jsonl` is included.
 *  - glob never matches a name beginning with a dot, neither for the `*.jsonl`
 *    basename nor for a directory crossed by `**`.
 *  - glob matches the basename pattern against the entry's name only, with no
 *    file-type check, so a *directory* called something.jsonl is listed too
 *    (opening it then fails and that path is skipped, as in the Python).
 *
 * The traversal is pre-order in raw directory order — not sorted — because
 * Python walks os.scandir() order, and the order decides which duplicate
 * requestId wins the de-duplication below.
 */
function globJsonl(root) {
  const out = [];
  const walk = (dir) => {
    let entries;
    try {
      entries = fs.readdirSync(dir, { withFileTypes: true });
    } catch {
      return; // glob swallows unreadable directories
    }
    for (const e of entries) {
      if (e.name.startsWith(".")) continue;
      if (e.name.endsWith(".jsonl")) out.push(path.join(dir, e.name));
    }
    for (const e of entries) {
      if (e.name.startsWith(".")) continue;
      // Python's glob resolves symlinks when deciding what to recurse into.
      let isDir = e.isDirectory();
      if (!isDir && e.isSymbolicLink()) {
        try {
          isDir = fs.statSync(path.join(dir, e.name)).isDirectory();
        } catch {
          isDir = false;
        }
      }
      if (isDir) walk(path.join(dir, e.name));
    }
  };
  walk(path.join(root, "projects"));
  return out;
}

export async function scanClaude(wrap, root, progress) {
  const files = globJsonl(root);
  const seen = new Set();
  if (progress) progress("claude", 0, files.length);

  for (let n = 0; n < files.length; n++) {
    const filePath = files[n];
    if (progress && n % 10 === 0) progress("claude", n, files.length);
    // Counted before the open, so a file we cannot open still counts as read.
    wrap.filesRead++;

    let rl;
    try {
      rl = readline.createInterface({
        input: fs.createReadStream(filePath, { encoding: "utf-8" }),
        crlfDelay: Infinity,
      });
    } catch {
      continue;
    }

    try {
      for await (const line of rl) {
        // Cheap substring prefilter on the raw line, exactly as the Python
        // does: transcripts are mostly tool traffic we never look at.
        const hasUsage = line.includes('"usage"');
        const isUser = line.includes('"type":"user"');
        if (!hasUsage && !isUser) continue;

        let o;
        try {
          o = JSON.parse(line);
        } catch {
          continue; // one bad line must not abort the file
        }
        if (o === null || typeof o !== "object") continue;

        const typ = o.type;
        const msg = (o.message && typeof o.message === "object" ? o.message : null) || {};

        if (typ === "user" && !o.isSidechain) {
          // A typed prompt: plain string content, or text blocks with
          // no tool_result in the message (those are tool replies).
          const c = msg.content;
          let typed = false;
          if (typeof c === "string") {
            typed = Boolean(c.trim());
          } else if (Array.isArray(c)) {
            const kinds = new Set();
            for (const b of c) {
              if (b !== null && typeof b === "object" && !Array.isArray(b)) kinds.add(b.type);
            }
            typed = kinds.has("text") && !kinds.has("tool_result");
          }
          if (typed && !o.isMeta && !o.attachment) {
            const when = parseTs(o.timestamp);
            if (when && wrap.inScope(when)) wrap.prompts++;
          }
          continue;
        }

        if (typ !== "assistant") continue;
        const u = msg.usage;
        if (u === null || typeof u !== "object" || Array.isArray(u)) continue;
        const rid = o.requestId || msg.id;
        if (rid) {
          if (seen.has(rid)) continue;
          seen.add(rid);
        }
        const when = parseTs(o.timestamp);
        if (!when) continue;
        const det =
          (u.output_tokens_details && typeof u.output_tokens_details === "object"
            ? u.output_tokens_details
            : null) || {};
        if (o.gitBranch) wrap.branches.add(o.gitBranch);
        for (const blk of msg.content || []) {
          if (blk !== null && typeof blk === "object" && blk.type === "tool_use" && blk.name) {
            wrap.toolCall(blk.name);
          }
        }
        wrap.record({
          provider: "claude",
          when,
          model: msg.model || o.requestedModel || null,
          input: toInt(u.input_tokens || 0),
          output: toInt(u.output_tokens || 0),
          cacheRead: toInt(u.cache_read_input_tokens || 0),
          cacheWrite: toInt(u.cache_creation_input_tokens || 0),
          thinking: toInt(det.thinking_tokens || 0),
          project: o.cwd,
          session: o.sessionId,
          sessionLabel: null,
          cost: null,
        });
      }
    } catch {
      continue; // unreadable file: skip it, keep scanning the rest
    } finally {
      rl.close();
    }
  }
}
