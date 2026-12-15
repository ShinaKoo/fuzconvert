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

gh_api() {  # GET a GitHub API path, retrying a few times
    local i
    for i in 1 2 3 4; do
        curl -fsSL ${GITHUB_TOKEN:+-H "Authorization: Bearer $GITHUB_TOKEN"} "https://api.github.com/$1" && return
        echo "   (GitHub API $1 failed, retry $i)" >&2; sleep $((i * 5))
    done
    return 1
}

asset() {   # asset <owner/repo> <release tag or "latest"> <name regex> -> download URL
    local path="repos/$1/releases/latest"
    [ "$2" = latest ] || path="repos/$1/releases/tags/$2"
    gh_api "$path" |
        jq -er --arg re "$3" '[.assets[] | select(.name | test($re))] | sort_by(.name) | last | .browser_download_url'
}

recent_asset() {   # like asset, from the newest of the recent releases that has it
    gh_api "repos/$1/releases?per_page=10" |
        jq -er --arg re "$2" '[.[] | [.assets[] | select(.name | test($re))] | sort_by(.name) | last
                              | select(. != null) | .browser_download_url][0]'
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
# BtbN rebuilds its "latest" release every day, and while it uploads the files
# are missing; the dated releases before it have the same builds.
re_ff='^ffmpeg-n[0-9.]+-([0-9]+-g[0-9a-f]+-|latest-)?linux64-gpl-[0-9.]+\.tar\.xz$'
url="$(asset BtbN/FFmpeg-Builds latest "$re_ff" || recent_asset BtbN/FFmpeg-Builds "$re_ff")" ||
    { echo "No static ffmpeg build found on BtbN/FFmpeg-Builds" >&2; exit 1; }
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
