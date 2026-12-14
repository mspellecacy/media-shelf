#!/usr/bin/env bash
# Adds Media Shelf to the desktop's app launcher, running from this folder. Run it again if the folder moves.
set -euo pipefail
here=$(cd -- "$(dirname -- "$0")" && pwd)
data=${XDG_DATA_HOME:-$HOME/.local/share}
id=local.mediashelf.Shelf

/usr/bin/python3 -c 'import gi; gi.require_version("Gtk", "4.0"); gi.require_version("Adw", "1"); from gi.repository import Adw, Gtk' ||
    { echo "Needs GTK 4 and libadwaita for Python: sudo apt install python3-gi gir1.2-gtk-4.0 gir1.2-adw-1" >&2; exit 1; }
install -Dm644 "$here/$id.svg" "$data/icons/hicolor/scalable/apps/$id.svg"
mkdir -p "$data/applications"
cat > "$data/applications/$id.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=Media Shelf
Comment=Browse and play the movies and TV shows on your NAS
Exec="$here/media_shelf.py"
Icon=$id
Terminal=false
Categories=AudioVideo;Video;
Keywords=movies;tv;shows;nas;
StartupNotify=true
EOF
echo "Installed $data/applications/$id.desktop"
[[ -f $here/../share.conf ]] || echo "Next, copy share.conf.example to share.conf and put your NAS in it."
