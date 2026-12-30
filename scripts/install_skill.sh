#!/bin/bash
# Install the bundled gif2live Skill into Doubao Work's user skills directory.
#
# Usage:
#   scripts/install_skill.sh [target .user_skills directory]
#
# Without an argument the script uses $DOUBAO_USER_SKILLS, or the default macOS
# Doubao Work location. It writes .gif2live_home into the installed skill so the
# wrapper script can find this project later.

set -euo pipefail

PROJECT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SOURCE="$PROJECT/skill/gif2live"

if [ ! -f "$SOURCE/SKILL.md" ]; then
    echo "error: $SOURCE/SKILL.md not found" >&2
    exit 1
fi

TARGET="${1:-${DOUBAO_USER_SKILLS:-}}"
if [ -z "$TARGET" ]; then
    TARGET="$HOME/Library/Application Support/DoubaoWork/Default/.doubaowork/agent_mode/workspace/.user_skills"
fi
if [ ! -d "$TARGET" ]; then
    echo "error: target directory $TARGET does not exist; pass the .user_skills directory as an argument" >&2
    exit 1
fi

DEST="$TARGET/gif2live"
if [ -e "$DEST" ]; then
    if [ -f "$DEST/.gif2live_home" ]; then
        rm -rf "$DEST"
    else
        echo "error: $DEST already exists and was not installed by this project; remove it manually or pass another target" >&2
        exit 1
    fi
fi

cp -R "$SOURCE" "$DEST"
printf '%s\n' "$PROJECT" > "$DEST/.gif2live_home"
chmod +x "$DEST/scripts/gif2live.sh"

echo "installed: $DEST"
if "$DEST/scripts/gif2live.sh" --help > /dev/null 2>&1; then
    echo "verified: gif2live is runnable from the installed skill"
else
    echo "warning: the skill is installed but gif2live could not run; check the project environment" >&2
    exit 1
fi
