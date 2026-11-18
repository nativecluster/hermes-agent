#!/bin/sh
# NativeCluster's parts of Hermes, from the command line, with no one at the
# window: the unit tests (tests/) and the end-to-end ones (tests/e2e/), which
# start Hermes as NativeCluster starts it against a fake host and drive it as
# its window does (nc-bridge.js in node).
#
#   nativecluster/run-tests.sh [pytest arguments]
#
# PYTHON   Hermes's test environment's Python (default $HERMES_PYTHON, else python3)
# NC_KIT   NativeCluster's Python kit, sdk/python/nativecluster (default: the
#          NativeCluster checkout beside this fork, as build.sh's third argument)
# node     runs the window's bridge (on PATH)
set -eu
fork=$(cd "$(dirname "$0")/.." && pwd)
py=${PYTHON:-${HERMES_PYTHON:-python3}}
cd "$fork"
exec "$py" -m pytest nativecluster/tests -p no:cacheprovider "$@"
