#!/bin/sh
# SPDX-License-Identifier: MIT
# Installs jAIv: copies ./jaiv into ~/.local/bin and runs `jaiv doctor`. Safe to run again.
# JAIV_BIN_DIR changes the destination (default ~/.local/bin).
set -eu

here=$(cd "$(dirname "$0")" && pwd)
dest=${JAIV_BIN_DIR:-$HOME/.local/bin}

if ! command -v python3 >/dev/null 2>&1; then
    echo "jAIv needs Python 3.11 or newer, and python3 is not in your PATH." >&2
    exit 1
fi
if ! python3 -c 'import sys; sys.exit(sys.version_info < (3, 11))'; then
    echo "jAIv needs Python 3.11 or newer; found $(python3 --version 2>&1)." >&2
    exit 1
fi

mkdir -p "$dest"
if cmp -s "$here/jaiv" "$dest/jaiv" 2>/dev/null; then
    echo "jaiv is already up to date in $dest"
else
    install -m 755 "$here/jaiv" "$dest/jaiv"
    echo "Installed $dest/jaiv"
fi

case ":$PATH:" in
    *":$dest:"*) ;;
    *) echo "Note: $dest is not in your PATH. Add it to your shell profile to run \`jaiv\` directly." ;;
esac

echo
"$dest/jaiv" doctor
