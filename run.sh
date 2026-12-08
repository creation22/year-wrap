#!/usr/bin/env bash
# Year Wrap: the whole thing is this one launch. It finds Python, starts the
# local server, and your browser opens on the page, which counts your year by
# itself the first time.
cd "$(dirname "$0")" || exit 1

PY=""
for cand in python3 python; do
  if command -v "$cand" >/dev/null 2>&1 && "$cand" -c 'import sys' >/dev/null 2>&1; then
    PY="$cand"
    break
  fi
done

if [ -z "$PY" ]; then
  echo
  echo "  Year Wrap could not find Python on this computer."
  echo "  Install Python 3 and run this again."
  echo
  exit 1
fi

# Codex keeps its sessions compressed, and nothing in the standard library
# reads that format, so without this package those sessions are skipped. Say
# it here and start anyway: a question nobody is sitting there to answer would
# hold the whole thing up, and the page repeats this on its first card.
if ! "$PY" -c 'import zstandard' >/dev/null 2>&1; then
  echo
  echo "  Note: your Codex sessions are compressed and will be left out."
  echo "  To include them, run this once, then scan again from the page:"
  echo
  echo "      $PY -m pip install zstandard"
fi

echo
echo "  Starting Year Wrap. Your browser opens in a moment."
echo "  Leave this window open while you use the page."
echo
exec "$PY" serve.py "$@"
