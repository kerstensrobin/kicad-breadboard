#!/usr/bin/env bash
# Linux development install. The system interpreter provides wxPython.
set -euo pipefail
cd "$(dirname "$0")"
runtime="$HOME/.local/opt/breadboard-kicad11/runtime"
dest="${XDG_DATA_HOME:-$HOME/.local/share}/kicad/11.0/plugins/breadboard-local"
if ! PYTHONPATH="$runtime" /usr/bin/python3 -B -c 'from kipy.schematic import Schematic; import wx' 2>/dev/null; then
    python3 -m pip --python /usr/bin/python3 install --target "$runtime" --only-binary=:all: -r requirements.txt
fi
PYTHONPATH="$runtime" /usr/bin/python3 -B -c 'from kipy.schematic import Schematic; import wx'
mkdir -p "$dest"
install -m 755 launch.py "$dest/"
install -m 644 source.py plugin.json ../plugins/breadboard/resources/icon.png "$dest/"
ln -sfnT "$(realpath ../plugins/breadboard)" "$dest/breadboard"
echo "Installed Breadboard Builder in $dest"
