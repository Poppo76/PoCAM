#!/usr/bin/env bash
# Bygger dist/pocam_VERSION_amd64.deb och dist/POcam-VERSION-Linux.AppImage av mappen
# dist/POcam (pyinstaller packaging/pocam.spec). APPIMAGETOOL = sökväg till appimagetool;
# saknas den byggs bara .deb.
set -euo pipefail
cd "$(dirname "$(readlink -f "$0")")/.."
V="$(sed -n 's/^__version__ = "\(.*\)"/\1/p' cnccam/__init__.py)"
[ -x dist/POcam/pocam ] || { echo "Kör pyinstaller packaging/pocam.spec först"; exit 1; }
W="$(mktemp -d)"
trap 'rm -rf "$W"' EXIT

desktop() {   # $1 = kommandot
    cat <<D
[Desktop Entry]
Type=Application
Name=POcam
GenericName=CAM för CNC-fräs
Comment=Ritning, 3D-modell eller kretskort till G-kod för 3018 och GRBL
Exec=$1 %f
Icon=pocam
Terminal=false
Categories=Graphics;Engineering;
MimeType=application/x-pocam-project;image/vnd.dxf;image/svg+xml;model/stl;
StartupWMClass=pocam
Keywords=CNC;CAM;GRBL;G-kod;3018;fräs;
D
}

# --- .deb (Ubuntu, Linux Mint, Debian)
D="$W/deb"
mkdir -p "$D/DEBIAN" "$D/opt" "$D/usr/bin" "$D/usr/share/applications" \
         "$D/usr/share/icons/hicolor/256x256/apps" "$D/usr/share/mime/packages"
cp -r dist/POcam "$D/opt/pocam"
ln -s /opt/pocam/pocam "$D/usr/bin/pocam"
desktop pocam > "$D/usr/share/applications/pocam.desktop"
cat > "$D/usr/share/applications/pocam-lats-cnc.desktop" <<X
[Desktop Entry]
Type=Application
Name=Låtsas-CNC (testa Skicka i POcam)
Exec=pocam --lats-cnc
Icon=pocam
Terminal=false
Categories=Engineering;
X
cp cnccam/gui/assets/pocam.png "$D/usr/share/icons/hicolor/256x256/apps/pocam.png"
cat > "$D/usr/share/mime/packages/pocam.xml" <<X
<?xml version="1.0" encoding="UTF-8"?>
<mime-info xmlns="http://www.freedesktop.org/standards/shared-mime-info">
  <mime-type type="application/x-pocam-project">
    <comment>POcam-projekt</comment>
    <glob pattern="*.cncp"/>
  </mime-type>
</mime-info>
X
cat > "$D/DEBIAN/control" <<C
Package: pocam
Version: $V
Architecture: amd64
Maintainer: POcam <pocam@localhost>
Installed-Size: $(du -sk "$D/opt" | cut -f1)
Depends: libc6 (>= 2.35), libegl1, libgl1, libfontconfig1, libdbus-1-3, libxkbcommon0, libx11-6, libxcb1
Section: graphics
Priority: optional
Description: CAM för 3018 och andra små CNC-fräsar med GRBL
 Gör G-kod av ritningar, 3D-modeller, bilder och kretskort.
C
find "$D" -type d -exec chmod 755 {} +
dpkg-deb --root-owner-group -Zxz --build "$D" "dist/pocam_${V}_amd64.deb"

# --- AppImage (alla Linux, ingen installation)
if [ -n "${APPIMAGETOOL:-}" ]; then
    A="$W/POcam.AppDir"
    mkdir -p "$A"
    cp -r dist/POcam "$A/app"
    desktop pocam > "$A/pocam.desktop"
    cp cnccam/gui/assets/pocam.png "$A/pocam.png"
    printf '#!/bin/sh\nexec "$(dirname "$(readlink -f "$0")")/app/pocam" "$@"\n' > "$A/AppRun"
    chmod +x "$A/AppRun"
    ARCH=x86_64 APPIMAGE_EXTRACT_AND_RUN=1 "$APPIMAGETOOL" --no-appstream "$A" "dist/POcam-${V}-Linux.AppImage"
fi
ls -lh dist/*.deb dist/*.AppImage 2>/dev/null || true
