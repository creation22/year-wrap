// Codex (zstd-compressed rollouts)
//
// Codex writes one rollout per session under ~/.codex/sessions (and
// archived_sessions once a session is retired), newline-delimited JSON
// compressed with zstd. Token counts live in `token_usage_record` events;
// the model and cwd only ever appear in `turn_context` / `session_meta`,
// so they have to be carried forward as we walk the file in order.

import { readFileSync, globSync } from "node:fs";
import path from "node:path";

import { parseTs } from "./core.js";

// Python's int(x or 0): absent/zero/empty -> 0, floats truncate toward zero.
// Non-numeric values would raise in Python and abort the whole scan; here they
// collapse to 0 so one malformed usage field cannot lose every other session.
function toInt(v) {
  const n = Number(v);
  return Number.isFinite(n) ? Math.trunc(n) : 0;
}

export async function scanCodex(wrap, root, progress) {
  let decompress;
  try {
    ({ decompress } = await import("fzstd"));
  } catch {
    wrap.notes.push("Codex was skipped: npm install fzstd to include it.");
    return;
  }

  const pats = [
    path.join("sessions", "**", "rollout-*.jsonl.zst"),
    path.join("archived_sessions", "**", "rollout-*.jsonl.zst"),
  ];
  // globSync patterns want forward slashes even on Windows; the matches come
  // back relative to cwd, so re-join them onto root to get real paths.
  const found = new Set();
  for (const pat of pats) {
    for (const rel of globSync(pat.split(path.sep).join("/"), { cwd: root })) {
      found.add(path.join(root, rel));
    }
  }
  const files = [...found].sort();

  // Keyed on response_id, and deliberately shared across every file: the same
  // response can be logged twice (resumed/forked sessions replay the record).
  const seen = new Set();

  if (progress) progress("codex", 0, files.length);
  for (let n = 0; n < files.length; n++) {
    const file = files[n];
    if (progress && n % 5 === 0) progress("codex", n, files.length);
    wrap.filesRead += 1;
    let text;
    try {
      const raw = readFileSync(file);
      // Rollouts are small; one-shot decompression beats streaming here.
      text = new TextDecoder("utf-8").decode(
        decompress(new Uint8Array(raw.buffer, raw.byteOffset, raw.byteLength)),
      );
    } catch {
      // Truncated or still-being-written rollout: skip the whole file.
      continue;
    }

    let model = null;
    let cwd = null;
    let thread = null;
    for (const line of text.split(/\r?\n/)) {
      if (!line.trim()) continue;
      let o;
      try {
        o = JSON.parse(line);
      } catch {
        continue;
      }
      const typ = o.type;
      const p = o.payload || {};
      if (typ === "turn_context" || typ === "session_meta") {
        model = p.model || model;
        cwd = p.cwd || cwd;
        thread = p.thread_id || p.session_id || thread;
        continue;
      }
      if (typ !== "token_usage_record") continue;
      const u = p.usage || {};
      const rid = p.response_id;
      if (rid) {
        if (seen.has(rid)) continue;
        seen.add(rid);
      }
      const when = parseTs(o.timestamp);
      if (!when) continue;
      // input_tokens is the full prompt including the cached part, so the
      // cached half is subtracted out to keep the two priced separately.
      const cached = toInt(u.cached_input_tokens);
      const input = Math.max(toInt(u.input_tokens) - cached, 0);
      wrap.record({
        provider: "codex",
        when,
        model,
        input,
        output: toInt(u.output_tokens),
        cacheRead: cached,
        cacheWrite: toInt(u.cache_write_input_tokens),
        thinking: toInt(u.reasoning_output_tokens),
        project: cwd || p.cwd || null,
        session: p.thread_id || thread,
        sessionLabel: null,
        cost: null,
      });
    }
  }
}
