#!/usr/bin/env bash
# Builds fuzconvert-x86_64.AppImage: Python 3.12 with tkinter (python-appimage),
# a static ffmpeg/ffprobe (BtbN builds) and the app, in one file that runs on
# most x86_64 Linux systems with nothing installed.
#
# Usage: packaging/build-appimage.sh [out dir]     (default: dist)
# Needs: curl, jq, tar, xz, rsvg-convert (librsvg2-bin). Downloads from github.com.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
OUT="$(mkdir -p "${1:-$ROOT/dist}" && cd "${1:-$ROOT/dist}" && pwd)"
PY=3.12
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT
cd "$WORK"

asset() {   # asset <owner/repo> <release tag or "latest"> <name regex> -> download URL
    local api="https://api.github.com/repos/$1/releases/latest"
    [ "$2" = latest ] || api="https://api.github.com/repos/$1/releases/tags/$2"
    curl -fsSL ${GITHUB_TOKEN:+-H "Authorization: Bearer $GITHUB_TOKEN"} "$api" |
        jq -er --arg re "$3" '[.assets[] | select(.name | test($re))] | sort_by(.name) | last | .browser_download_url'
}

echo "== Python $PY with tkinter"
url="$(asset niess/python-appimage "python$PY" "cp${PY/./}-cp${PY/./}-manylinux2014_x86_64\\.AppImage$")"
curl -fsSL -o python.AppImage "$url"
chmod +x python.AppImage
./python.AppImage --appimage-extract >/dev/null
mv squashfs-root AppDir
rm -f AppDir/*.desktop AppDir/*.png AppDir/*.svg AppDir/.DirIcon AppDir/AppRun
rm -rf AppDir/usr/share/metainfo

echo "== ffmpeg (newest BtbN release line, static GPL build)"
url="$(asset BtbN/FFmpeg-Builds latest '^ffmpeg-n[0-9.]+-latest-linux64-gpl-[0-9.]+\.tar\.xz$' ||
       asset BtbN/FFmpeg-Builds latest '^ffmpeg-master-latest-linux64-gpl\.tar\.xz$')"
echo "$url"
curl -fsSL -o ffmpeg.tar.xz "$url"
tar -xJf ffmpeg.tar.xz
for b in ffmpeg ffprobe; do
    install -m755 ffmpeg-*/bin/$b AppDir/usr/bin/$b
done
mkdir -p AppDir/usr/share/licenses/ffmpeg
cp ffmpeg-*/LICENSE.txt AppDir/usr/share/licenses/ffmpeg/ 2>/dev/null || true

echo "== fuzconvert"
mkdir -p AppDir/opt/fuzconvert
cp "$ROOT"/fuzconvert.py "$ROOT"/fuzcore.py "$ROOT"/fuzgui.py "$ROOT"/LICENSE "$ROOT"/README.md AppDir/opt/fuzconvert/
cp "$ROOT/packaging/AppRun" AppDir/AppRun
chmod +x AppDir/AppRun
cp "$ROOT/packaging/fuzconvert.desktop" AppDir/
rsvg-convert -w 256 -h 256 "$ROOT/packaging/fuzconvert.svg" -o AppDir/fuzconvert.png   # appimagetool makes .DirIcon from it

echo "== lz4 (string tables packed in a BSA)"
APPDIR="$WORK/AppDir" AppDir/usr/bin/python$PY -m pip install --quiet --no-warn-script-location lz4

echo "== check"
APPDIR="$WORK/AppDir" AppDir/usr/bin/python$PY -c "import tkinter, _tkinter, lz4.frame; print('tkinter', tkinter.TkVersion, '+ lz4')"
AppDir/usr/bin/ffmpeg -hide_banner -version | head -1

echo "== appimagetool"
chmod -R a+rX AppDir          # mktemp and the extracted Python leave 0700 dirs; other users must read them
url="$(asset AppImage/appimagetool continuous 'appimagetool-x86_64\.AppImage$')"
curl -fsSL -o appimagetool.AppImage "$url"
chmod +x appimagetool.AppImage
ARCH=x86_64 APPIMAGE_EXTRACT_AND_RUN=1 ./appimagetool.AppImage --no-appstream AppDir "$OUT/fuzconvert-x86_64.AppImage"
ls -la "$OUT/fuzconvert-x86_64.AppImage"
