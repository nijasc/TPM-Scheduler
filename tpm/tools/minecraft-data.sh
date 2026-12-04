#!/usr/bin/env bash
# Gives the installed minecraft-data package the data of the Minecraft version TPM joins as.
#
# TPM joins Hypixel as Minecraft 26.3 (TPM-bot/Compat.js). The minecraft-data package on npm,
# which every library below TPM reads its packet layouts and item names from, ends at 26.1.
# The data for 26.2 and 26.3 exists, as a pull request against PrismarineJS/minecraft-data
# that has not been merged yet. This script puts exactly that state of the data into
# node_modules/minecraft-data and lets the package write its index again, the same two steps
# the libraries' own tests take for 26.3.
#
# npm runs it after every `npm ci` and `npm install` in tpm/ ("postinstall" in package.json).
# It needs git, and node on the PATH.
#
# The commit is named in full and fetched by that name, so what arrives is what was looked
# at: git checks every file against it. Once a release of minecraft-data carries the version
# TPM joins as, this script and its line in package.json can go
# (see tpm/README.md, "Moving to a newer Minecraft version").
set -euo pipefail

REPO="https://github.com/PrismarineJS/minecraft-data.git"
# Pull request 1345, "pc 26.3: protocol fixes and generated data", as of 25 November 2026.
COMMIT="312f3cada17a7d9e2e1a1834fe26f17296163096"
PULL="refs/pull/1345/head"

package="$(cd "$(dirname "$0")/.." && pwd)/node_modules/minecraft-data"
if [ ! -f "$package/bin/generate_data.js" ]; then
    echo "minecraft-data.sh: $package is not there. Run npm ci in tpm/ first." >&2
    exit 1
fi
marker="$package/.data-commit"
if [ -f "$marker" ] && [ "$(cat "$marker")" = "$COMMIT" ]; then
    exit 0      # this install already has it
fi

work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
git init -q "$work/data"
# By its name; where a server does not hand out single commits, through the pull request it
# belongs to. Either way the next line makes sure it is that commit and no other.
git -C "$work/data" fetch -q --depth 1 "$REPO" "$COMMIT" 2>/dev/null \
    || git -C "$work/data" fetch -q --depth 1 "$REPO" "$PULL"
git -C "$work/data" -c advice.detachedHead=false checkout -q FETCH_HEAD
got="$(git -C "$work/data" rev-parse HEAD)"
if [ "$got" != "$COMMIT" ]; then
    echo "minecraft-data.sh: asked for $COMMIT, got $got. Nothing was changed." >&2
    exit 1
fi
if [ ! -f "$work/data/data/dataPaths.json" ] || [ ! -d "$work/data/schemas" ]; then
    echo "minecraft-data.sh: the data has another layout than expected. Nothing was changed." >&2
    exit 1
fi
rm -rf "$work/data/.git"

rm -rf "$package/minecraft-data"
mv "$work/data" "$package/minecraft-data"
# The package's own index (data.js) names every file of every version: write it again.
(cd "$package" && node bin/generate_data.js)
echo "$COMMIT" > "$marker"
echo "minecraft-data: using the data of $COMMIT (Minecraft 26.3)"
