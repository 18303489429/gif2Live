#!/bin/bash
# gif2live wrapper: locate the gif2live project and run its gif2live command.
#
# Resolution order for the project directory:
#   1. $GIF2LIVE_HOME
#   2. .gif2live_home next to this skill's SKILL.md (written by scripts/install_skill.sh)
#   3. the project this skill ships with (../../ when the skill lives in <project>/skill/gif2live)
#
# All arguments are passed through to gif2live.

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SKILL_DIR="$(dirname "$SCRIPT_DIR")"

candidates=()
[ -n "${GIF2LIVE_HOME:-}" ] && candidates+=("$GIF2LIVE_HOME")
[ -f "$SKILL_DIR/.gif2live_home" ] && candidates+=("$(cat "$SKILL_DIR/.gif2live_home")")
candidates+=("$SKILL_DIR/../..")

PROJECT=""
GIF2LIVE_BIN=""
for candidate in "${candidates[@]}"; do
    for exe in "$candidate/.venv/bin/gif2live" "$candidate/.venv/Scripts/gif2live.exe" "$candidate/.venv/Scripts/gif2live"; do
        if [ -x "$exe" ]; then
            PROJECT="$(cd "$candidate" && pwd)"
            GIF2LIVE_BIN="$exe"
            break 2
        fi
    done
done

if [ -z "$PROJECT" ]; then
    cat >&2 <<'EOF'
error: could not find the gif2live project with its virtual environment.

Fix it with one of:
  export GIF2LIVE_HOME=/path/to/gif2live
  scripts/install_skill.sh          # run from the project, writes .gif2live_home

The project needs its environment:
  python3 -m venv .venv && .venv/bin/pip install -e ".[gif]"
EOF
    exit 1
fi

exec "$GIF2LIVE_BIN" "$@"
