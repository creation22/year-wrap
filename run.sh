#!/usr/bin/env bash
# Year Wrap: start the local server and open the deck.
cd "$(dirname "$0")"
exec python3 serve.py "$@"
