#!/usr/bin/env bash
# Baut dist/GOG_Extractor-<pkgver>-x86_64.AppImage.
#
# Grundlage ist ein Python-AppImage von niess/python-appimage (enthält Tk).
# Dazu kommen ein statisches innoextract und unzip, damit das AppImage
# ohne installierte Abhängigkeiten läuft.
#
# Benötigt: python3, pip, curl, patchelf, unzip, gh (mit GH_TOKEN) oder
# eine vorgegebene Basis über PYTHON_APPIMAGE_URL.
set -euo pipefail

PY_VERSION=${PY_VERSION:-3.12}
INNOEXTRACT_VERSION=${INNOEXTRACT_VERSION:-1.9}

repo=$(cd "$(dirname "$0")/.." && pwd)
pkgver=$(bash -c "source '$repo/PKGBUILD' && echo \"\$pkgver\"")
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

# --- Python-Basis-AppImage bestimmen ---------------------------------------
if [ -z "${PYTHON_APPIMAGE_URL:-}" ]; then
  PYTHON_APPIMAGE_URL=$(gh api "repos/niess/python-appimage/releases/tags/python$PY_VERSION" \
    --jq '.assets[] | select(.name | test("manylinux2014_x86_64\\.AppImage$")) | .browser_download_url' | head -n1)
fi
echo "Basis: $PYTHON_APPIMAGE_URL"

# --- Anwendungsverzeichnis für python-appimage -----------------------------
app="$work/gog-extractor"
mkdir -p "$app"
sed -e 's/^Icon=.*/Icon=gog-extractor/' "$repo/gog-extractor.desktop" > "$app/gog-extractor.desktop"
cp "$repo/appimage/gog-extractor.svg" "$app/"
cat > "$app/entrypoint.sh" <<'EOS'
#! /bin/bash
export PATH="${APPDIR}/tools/bin:${PATH}"
exec "${APPDIR}/usr/bin/python3" "${APPDIR}/app/gog-extractor.py" "$@"
EOS

# Programm
mkdir -p "$work/app"
cp "$repo/gog-extractor.py" "$repo/LICENSE" "$work/app/"
sed -i "s/^VERSION = None$/VERSION = \"$pkgver\"/" "$work/app/gog-extractor.py"

# --- Hilfsprogramme: innoextract (statisch) und unzip ----------------------
tools="$work/tools"
mkdir -p "$tools/bin" "$tools/lib"
curl -fsSL -o "$work/innoextract.tar.xz" \
  "https://github.com/dscharrer/innoextract/releases/download/$INNOEXTRACT_VERSION/innoextract-$INNOEXTRACT_VERSION-linux.tar.xz"
mkdir "$work/ie" && tar -xJf "$work/innoextract.tar.xz" -C "$work/ie"
install -m755 "$(find "$work/ie" -path '*amd64*' -type f -name innoextract | head -n1)" "$tools/bin/innoextract"

install -m755 "$(command -v unzip)" "$tools/bin/unzip"
# Bibliotheken außer glibc mitnehmen und per RPATH finden lassen
ldd "$tools/bin/unzip" | awk '/=> \//{print $3}' | while read -r lib; do
  case "$(basename "$lib")" in
    libc.so*|libm.so*|libpthread.so*|libdl.so*|ld-linux*) ;;
    *) cp -L "$lib" "$tools/lib/" ;;
  esac
done
patchelf --set-rpath '$ORIGIN/../lib' "$tools/bin/unzip"

# --- Bauen -------------------------------------------------------------------
python3 -m pip install --quiet --user python-appimage
cd "$work"
python3 -m python_appimage build app --no-packaging -b "$PYTHON_APPIMAGE_URL" "$app" -x "$work/app" "$work/tools"
appdir=$(find "$work" -maxdepth 1 -type d -name '*-x86_64' | head -n1)

curl -fsSL -o "$work/appimagetool" \
  https://github.com/AppImage/appimagetool/releases/download/continuous/appimagetool-x86_64.AppImage
chmod +x "$work/appimagetool"
(cd "$work" && ./appimagetool --appimage-extract >/dev/null && mv squashfs-root appimagetool.d)
mkdir -p "$repo/dist"
out="$repo/dist/GOG_Extractor-$pkgver-x86_64.AppImage"
chmod -R a+rX "$appdir"
ARCH=x86_64 "$work/appimagetool.d/AppRun" --no-appstream "$appdir" "$out"
chmod +x "$out"
echo "Fertig: $out"
