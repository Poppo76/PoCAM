#!/usr/bin/env bash
# Installerar (eller uppdaterar) POcam för den här användaren. Kräver inte sudo.
#   Programmet:     ~/.local/share/POcam
#   Startmenyn:     ~/.local/share/applications/pocam.desktop
#   Kommando:       ~/.local/bin/pocam
#   Skrivbordet:    en genväg om mappen Skrivbord/Desktop finns
# Inställningar, verktyg, material och maskiner ligger i ~/.cnccam och ~/.config
# och rörs inte, så en uppdatering (kör den nya installationen) behåller dem.
set -e
SRC="$(cd "$(dirname "$(readlink -f "$0")")" && pwd)"
DEST="${POCAM_HOME:-$HOME/.local/share/POcam}"
APPS="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
BIN="$HOME/.local/bin"
VERSION="$(sed -n 's/^__version__ = "\(.*\)"/\1/p' "$SRC/cnccam/__init__.py")"

command -v python3 >/dev/null || { echo "Python 3 saknas: sudo apt install python3 python3-venv"; exit 1; }
python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)' || {
    echo "POcam behöver Python 3.10 eller senare."; exit 1; }

if [ -f "$DEST/cnccam/__init__.py" ]; then
    OLD="$(sed -n 's/^__version__ = "\(.*\)"/\1/p' "$DEST/cnccam/__init__.py")"
    echo "Uppdaterar POcam $OLD -> $VERSION i $DEST"
else
    echo "Installerar POcam $VERSION i $DEST"
fi
mkdir -p "$DEST"
if [ "$SRC" != "$DEST" ]; then
    # Programfilerna byts ut helt (gamla filer som tagits bort ska inte ligga kvar),
    # men den färdiga Python-miljön (venv) behålls så att uppdateringen går fort.
    rm -rf "$DEST/cnccam" "$DEST/examples" "$DEST/tests"
    for f in cnccam examples tests README.md requirements.txt main.py \
             starta_linux.sh lattas_cnc_linux.sh installera_linux.sh avinstallera_linux.sh; do
        [ -e "$SRC/$f" ] && cp -r "$SRC/$f" "$DEST/"
    done
    find "$DEST/cnccam" -name __pycache__ -type d -exec rm -rf {} + 2>/dev/null || true
fi
chmod +x "$DEST"/*.sh

# Python-miljön och delarna programmet behöver
if [ ! -x "$DEST/venv/bin/python" ]; then
    echo "Skapar Python-miljön (tar några minuter första gången)..."
    python3 -m venv "$DEST/venv" || { echo "Installera python3-venv först: sudo apt install python3-venv"; exit 1; }
    "$DEST/venv/bin/python" -m pip install --upgrade pip
fi
(cd "$DEST" && "$DEST/venv/bin/python" -m cnccam.deps) || { echo "Kunde inte installera det POcam behöver (pip)."; exit 1; }

# Ikon, kommando och startmeny
ICON="$DEST/cnccam/gui/assets/pocam.png"
mkdir -p "$BIN" "$APPS" "$HOME/.local/share/icons/hicolor/256x256/apps"
cp "$ICON" "$HOME/.local/share/icons/hicolor/256x256/apps/pocam.png"
cat > "$BIN/pocam" <<SH
#!/usr/bin/env bash
exec "$DEST/starta_linux.sh" "\$@"
SH
chmod +x "$BIN/pocam"
cat > "$APPS/pocam.desktop" <<DESK
[Desktop Entry]
Type=Application
Name=POcam
GenericName=CAM för CNC-fräs
Comment=Ritning, 3D-modell eller kretskort till G-kod för 3018 och GRBL
Exec="$DEST/starta_linux.sh" %f
Icon=$ICON
Terminal=false
Categories=Graphics;Engineering;
MimeType=image/vnd.dxf;image/svg+xml;model/stl;application/x-pocam-project;
StartupWMClass=pocam
Keywords=CNC;CAM;GRBL;G-kod;3018;fräs;
Version=1.0
DESK
cat > "$APPS/pocam-avinstallera.desktop" <<DESK
[Desktop Entry]
Type=Application
Name=Avinstallera POcam
Exec="$DEST/avinstallera_linux.sh" --fraga
Icon=$ICON
Terminal=true
Categories=Settings;
NoDisplay=false
DESK
update-desktop-database "$APPS" >/dev/null 2>&1 || true

DESKTOP_DIR="$(xdg-user-dir DESKTOP 2>/dev/null || true)"
[ -d "$DESKTOP_DIR" ] || DESKTOP_DIR="$HOME/Skrivbord"
[ -d "$DESKTOP_DIR" ] || DESKTOP_DIR="$HOME/Desktop"
if [ -d "$DESKTOP_DIR" ]; then
    cp "$APPS/pocam.desktop" "$DESKTOP_DIR/pocam.desktop"
    chmod +x "$DESKTOP_DIR/pocam.desktop"
    gio set "$DESKTOP_DIR/pocam.desktop" metadata::trusted true >/dev/null 2>&1 || true
fi

echo
echo "Klart! POcam $VERSION finns i startmenyn (sök efter POcam)."
echo "Du kan också starta det med kommandot: pocam"
echo "Uppdatera: packa upp en ny version och kör installera_linux.sh igen."
echo "Avinstallera: $DEST/avinstallera_linux.sh"
