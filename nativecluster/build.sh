#!/bin/sh
# Builds Hermes's NativeCluster package folder:
#
#   build.sh <out> <python> <kit>
#
#   <out>     the package folder to make (replaced)
#   <python>  a python-build-standalone CPython 3.13 install with Hermes's
#             locked dependencies installed into it (README.md says how)
#   <kit>     NativeCluster's Python kit, sdk/python/nativecluster
#
# The package carries its own Python, Hermes's own source (its Python and
# the files it reads at run time, its MCP catalog and optional skills among
# them, never its tests or website), Hermes's
# desktop interface as built web files (apps/desktop/dist: `npm ci`, then
# `npx vite build` in apps/desktop), the kit, and this folder's launcher,
# bridge, pages and settings.
# A package holds no link, so the Python is copied with its links followed.
set -eu
fork=$(cd "$(dirname "$0")/.." && pwd)
out=${1:?usage: build.sh <out> <python> <kit>}
python=${2:?usage: build.sh <out> <python> <kit>}
kit=${3:?usage: build.sh <out> <python> <kit>}

rm -rf "$out"
mkdir -p "$out/src" "$out/vendor"
cp -RL "$python" "$out/python"
for d in acp_adapter agent assets cron gateway hermes_cli hermes_platform locales optional-mcps optional-skills plugins pm providers skills tools tui_gateway; do
	cp -R "$fork/$d" "$out/src/$d"
done
cp "$fork"/*.py "$fork/SOUL.md" "$out/src/"
# Hermes's version, as its own packaged builds say it (scripts/write_install_stamp.py): the
# release this is, updated by something other than Hermes (NativeCluster's Store).
version=$(sed -n 's/.*"version": *"\([^"]*\)".*/\1/p' "$fork/nativecluster/nc-app.json" | head -1)
"$python/bin/python3" -I "$fork/scripts/write_install_stamp.py" --output "$out/src/install-stamp.json" \
	--commit "$(git -C "$fork" rev-parse HEAD)" --display-version "$version" --update-mechanism external >/dev/null
cp "$fork/LICENSE" "$out/LICENSE.hermes"
cp -R "$kit" "$out/vendor/nativecluster"
[ -f "$fork/apps/desktop/dist/index.html" ] || { echo "build.sh: build the desktop interface first (apps/desktop/dist)" >&2; exit 1; }
cp -R "$fork/apps/desktop/dist" "$out/desktop"
for f in nc-app.json icon.png hermes nc_main.py chat.html nc-bridge.js; do
	cp "$fork/nativecluster/$f" "$out/$f"
done
cp -R "$fork/nativecluster/managed" "$out/managed"
find "$out" -name __pycache__ -prune -exec rm -rf {} +
find "$out" -type l -print | grep . && { echo "build.sh: the package holds a link" >&2; exit 1; }
du -sh "$out"
