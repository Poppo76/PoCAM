#!/usr/bin/env bash
# Tar bort POcam (programmet, startmenyn och genvägarna).
# Inställningar, verktyg, material och maskiner behålls om du inte svarar ja,
# så att en senare installation hittar dem igen.
DEST="$(cd "$(dirname "$(readlink -f "$0")")" && pwd)"
APPS="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
if [ ! -f "$DEST/cnccam/__init__.py" ]; then
    echo "Hittar inte POcam i $DEST"; exit 1
fi
if [ "$1" = "--fraga" ] || [ -t 0 ]; then
    read -r -p "Ta bort POcam från $DEST? [j/N] " ok
    case "$ok" in j|J|ja|Ja|y|Y) ;; *) echo "Avbrutet."; exit 0;; esac
fi
rm -f "$APPS/pocam.desktop" "$APPS/pocam-avinstallera.desktop" "$HOME/.local/bin/pocam" \
      "$HOME/.local/share/icons/hicolor/256x256/apps/pocam.png"
for d in "$(xdg-user-dir DESKTOP 2>/dev/null)" "$HOME/Skrivbord" "$HOME/Desktop"; do
    [ -n "$d" ] && rm -f "$d/pocam.desktop"
done
update-desktop-database "$APPS" >/dev/null 2>&1 || true
case "$DEST" in
    "$HOME"/*) rm -rf "$DEST" ;;
    *) echo "Tar inte bort $DEST (ligger utanför hemkatalogen)";;
esac
echo "POcam är borttaget."
if [ -t 0 ] || [ "$1" = "--fraga" ]; then
    read -r -p "Ta också bort dina inställningar, verktyg, material och maskiner? [j/N] " ok
    case "$ok" in
        j|J|ja|Ja|y|Y) rm -rf "$HOME/.cnccam" "$HOME/.config/CNCCAM" "$HOME/.config/cnccam"
                       echo "Inställningarna är borttagna.";;
        *) echo "Inställningarna finns kvar i ~/.cnccam.";;
    esac
fi
[ "$1" = "--fraga" ] && read -r -p "Tryck Enter för att stänga." _
exit 0
