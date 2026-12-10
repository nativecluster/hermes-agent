#!/bin/sh
# Installs Hermes's package into a running `ncdev run` test host through
# its own "Your own apps" steps (upload, the sheet's OK, give it to
# yourself on Members), as ncdev does for the app it runs. The host's own
# install checks apply; ncdev's source scan does not run.
#
#   install-hermes.sh <front> <password> <zip>
set -eu
front=$1 password=$2 zip=$3
token=$(curl -sf -X POST "$front/api/v1/auth/login" -H 'Content-Type: application/json' \
	-d "{\"email\":\"developer@ncdev.local\",\"password\":\"$password\"}" | sed -E 's/.*"token":"([^"]+)".*/\1/')
auth="Authorization: Bearer $token"
stage=$(curl -sS -X POST "$front/api/v1/nc/own-apps/stage" -H "$auth" -H 'Content-Type: application/zip' \
	--data-binary @"$zip" | tee /dev/stderr | sed -E 's/.*"stage":"([^"]+)".*/\1/')
echo
curl -sS -X POST "$front/api/v1/nc/own-apps/stage/$stage/install" -H "$auth" -H 'Content-Type: application/json' -d '{"understood":true}'
echo
me=$(curl -sf "$front/api/v1/me" -H "$auth" | sed -E 's/.*"id":"([^"]+)".*/\1/')
curl -sS -X POST "$front/api/v1/nc/members/$me/apps/private.hermes" -H "$auth"
echo
echo "open $front/apps/private.hermes/"
