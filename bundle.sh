#!/usr/bin/env bash
set -euo pipefail

GUIFLASH_VERSION="0.6.7"
GUIFLASH_SHA256="a5943b9d5bb50baa30a776dc9dfceb799b61f2df1dcde5d875e793b3fee54830"

GAME_VERSION="${1:?usage: ./bundle.sh <game version>, for example 2.4.2.2}"
ROOT="$(cd "$(dirname "$0")" && pwd)"
MOD="$("$ROOT/build.sh")"
GUIFLASH="gambiter.guiflash_${GUIFLASH_VERSION}.wotmod"
STAGE="$ROOT/build/bundle"
MODS="$STAGE/mods/$GAME_VERSION"
OUT="${MOD%.wotmod}_wot_${GAME_VERSION}_with_GUIFlash.zip"

mkdir -p "$MODS"
cp "$MOD" "$MODS/"
curl -fsSL -o "$MODS/$GUIFLASH" \
    "https://github.com/CH4MPi/GUIFlash/releases/download/v${GUIFLASH_VERSION}/${GUIFLASH}"
echo "$GUIFLASH_SHA256  $MODS/$GUIFLASH" | sha256sum --check --quiet
unzip -p "$MODS/$GUIFLASH" LICENSE > "$STAGE/LICENSE-GUIFlash.txt"

rm -f "$OUT"
(cd "$STAGE" && zip -q -X -r "$OUT" LICENSE-GUIFlash.txt mods)
echo "$OUT"
