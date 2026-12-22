#!/usr/bin/env bash
# Archive Studio launcher (Linux / macOS)
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PY="$DIR/venv/bin/python"
if [ ! -x "$PY" ]; then
    echo "Archive Studio: venv not found in $DIR/venv - run scripts/setup.sh first." >&2
    exit 1
fi
exec "$PY" "$DIR/app/main.py" "$@"
