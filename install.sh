#!/bin/sh
# SPDX-License-Identifier: AGPL-3.0-only
# Add LinkPocket to the application menu of the current user. The command and the icon link to this directory.
set -eu
src=$(dirname "$(readlink -f "$0")")
data=${XDG_DATA_HOME:-$HOME/.local/share}
mkdir -p "$HOME/.local/bin" "$data/applications" "$data/icons/hicolor/scalable/apps"
ln -sfn "$src/linkpocket.py" "$HOME/.local/bin/linkpocket"
# Write the full path: the PATH of the window manager can be without ~/.local/bin.
# Remove first: a redirect to an old link would overwrite the file in this directory.
rm -f "$data/applications/linkpocket.desktop"
sed "s|^Exec=.*|Exec=\"$HOME/.local/bin/linkpocket\"|" "$src/linkpocket.desktop" \
    >"$data/applications/linkpocket.desktop"
ln -sfn "$src/linkpocket.svg" "$data/icons/hicolor/scalable/apps/linkpocket.svg"
echo "LinkPocket is installed."
