#!/bin/sh
# Builds Hermes's NativeCluster package folder, signed:
#
#   build.sh <out> <python> <kit>
#
#   <out>     the package folder to make (replaced)
#   <python>  a python-build-standalone CPython 3.14 install (pm/lock.json's
#             pin) with Hermes's locked dependencies installed into it
#             (README.md says how)
#   <kit>     NativeCluster's Python kit, sdk/python/nativecluster
#
# The package carries its own Python, Hermes's own source (its Python and
# the files it reads at run time, its optional skills among
# them, never its tests or website), Hermes's
# desktop interface as built web files (apps/desktop/dist: `pnpm install
# --frozen-lockfile` at the fork's root, then `pnpm exec vite build
# --configLoader runner` in apps/desktop), the kit, and this folder's
# launcher, bridge, pages and settings.
# A package holds no link, so the Python is copied with its links followed,
# and its other names for its one interpreter (python, python3.14) are
# scripts that run python3, not two more copies of it.
#
# Every program in the package is signed with our Developer ID, as Apple's
# notary service asks before NativeCluster's Store publishes a package
# (NativeCluster's register, NC-121): each Mach-O file (the Python, its
# libraries and every extension module) with the hardened runtime and a
# secure timestamp, libraries first and programs last, then the launcher,
# `hermes`, the program the host checks. A universal file keeps its Apple
# silicon code alone (package_code.py). The build fails if it leaves any
# of them ad hoc, unsigned, without the hardened runtime or a timestamp,
# or with code for another processor. HERMES_SIGN_IDENTITY names the
# identity in this Mac's keychain (default below); it must be team
# RM68U4477F's, the team NativeCluster's host requires.
set -eu
fork=$(cd "$(dirname "$0")/.." && pwd)
out=${1:?usage: build.sh <out> <python> <kit>}
python=${2:?usage: build.sh <out> <python> <kit>}
kit=${3:?usage: build.sh <out> <python> <kit>}
team=RM68U4477F
identity=${HERMES_SIGN_IDENTITY:-Developer ID Application: Pablo Eder ($team)}

# One interpreter, python3, the program the launcher runs: python and
# python3.<minor> are links to it in a python-build-standalone install, and
# each copy would be one more 19 MB program to carry and sign. Each becomes
# a script that runs the python3 beside it (pip's own scripts run
# python3.<minor> by name).
one_python() {
	bin=$1/bin
	for f in "$bin/python" "$bin"/python3.[0-9]*; do
		case $f in *-config) continue ;; esac
		[ -f "$f" ] && cmp -s "$f" "$bin/python3" || continue
		printf '%s\n' '#!/bin/sh' \
			"# The package's one Python is python3, beside this script (a package holds no link)." \
			'exec "${0%/*}/python3" "$@"' >"$f"
	done
}

# Signs every program in the package, always, and fails unless all of it is
# ready for Apple's notary service (NC-121).
sign_package() {
	pkg=$1
	work=$(mktemp -d)
	"$python/bin/python3" -I "$fork/nativecluster/package_code.py" prepare "$pkg" "$work"
	if [ -s "$work/libraries" ]; then
		xargs -0 codesign --force --options runtime --timestamp --sign "$identity" <"$work/libraries"
	fi
	xargs -0 codesign --force --options runtime --timestamp --sign "$identity" <"$work/programs"
	# The launcher is a script: its signature rides in its extended
	# attributes (zip it with ditto, never xattr -c it).
	codesign --force --timestamp --sign "$identity" "$pkg/hermes"
	rm -rf "$work"
	"$python/bin/python3" -I "$fork/nativecluster/package_code.py" check "$pkg" "$team"
	codesign --verify --strict -R="anchor apple generic and certificate leaf[subject.OU] = $team" "$pkg/hermes"
	codesign -dv "$pkg/hermes" 2>&1 | grep -q '^Timestamp=' || { echo "build.sh: the launcher has no secure timestamp" >&2; exit 1; }
}

rm -rf "$out"
mkdir -p "$out/src" "$out/vendor"
cp -RL "$python" "$out/python"
one_python "$out/python"
# Hermes's packages as its own wheel ships them (pyproject.toml's packages.find), with the
# folders of files it reads at run time (assets, locales and skills).
for d in acp_adapter agent approval assets bots browser cron gateway hermes_agent hermes_cli hermes_platform \
	locales optional-skills persistence plugins pm providers session_rules skills speech \
	terminal_backends tools tui_gateway utils; do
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
for f in nc-app.json icon.png hermes nc_main.py nc_cli.py chat.html nc-bridge.js; do
	cp "$fork/nativecluster/$f" "$out/$f"
done
cp -R "$fork/nativecluster/managed" "$out/managed"
# `hermes` in the person's terminals: Hermes's own command line (nc_cli.py).
cp -R "$fork/nativecluster/bin" "$out/bin"
find "$out" -name __pycache__ -prune -exec rm -rf {} +
find "$out" -type l -print | grep . && { echo "build.sh: the package holds a link" >&2; exit 1; }
sign_package "$out"
du -sh "$out"
