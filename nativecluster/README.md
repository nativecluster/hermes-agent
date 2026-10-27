# Hermes on NativeCluster

Hermes Agent by Nous Research (MIT; `LICENSE` at the top of this repository)
as a NativeCluster app: it runs on a group's own Macs, inside NativeCluster's
app sandbox, every model call waiting in NativeCluster's one line on the
group's own models, nothing reaching the internet. This branch
(`nativecluster`) is release v2026.9.24 plus this folder and two marked
changes to Hermes's own code (search for "NativeCluster:"):

- `agent/process_bootstrap.py`: every model client is the NativeCluster
  kit's (`nativecluster.transport`), over the host's socket.
- `hermes_constants.py`: Hermes's sockets go in the app's short folder for
  them (`NC_APP_SOCKETS`), the only place the sandbox lets it make one.

This folder:

- `nc-app.json`: the manifest. Tasks `agent` (a model with tools) and
  `assist`; Hermes names them as its models and NativeCluster picks the
  model on the Mac.
- `hermes`: the program the host starts (answers `hermes manifest`, then
  runs `nc_main.py` with the package's own Python, in the data folder).
- `nc_main.py`: runs Hermes's own server (`hermes_cli.web_server`, the
  backend its desktop app speaks to) on the app's socket behind the kit's
  ticket check, with the chat page, its own person alone (Hermes is made
  for each person, `per_person`: NativeCluster runs one process for each
  person who uses it, in their own data folder, told whom it is for),
  working in `Files` in that folder (Hermes's home, `hermes/`, beside it),
  and each model call acting for the turn its person started.
- `chat.html`: the chat page, on Hermes's own JSON-RPC protocol (`/api/ws`).
- `managed/config.yaml`: the settings the package fixes (Hermes's managed
  scope): the model, and no tool that thinks on a hosted model, update
  checks, catalogs or installs.
- `plugins/nativecluster_line` (in the fork's `plugins/`): a refusal from
  NativeCluster's line is final, its words shown at once
  (`nc_main.py` turns it on in each person's config).
- `nc-app.json`'s `net.*` planes: the hosts Hermes's sheet before install
  names (Telegram, web search, the Skills Hub, the MCP catalog's servers).
  From NativeCluster 0.3.7 they limit nothing: Hermes reaches whatever
  server it calls, never this Mac's own services. `mcp-hosts.json` is the
  catalog's hosts as recorded from each server's OAuth metadata
  (`dev/probe_mcp_hosts.py`), and `dev/write_planes.py` writes the planes
  from it.
- `tests/`: the NativeCluster parts' own tests (`python -m pytest
  nativecluster/tests` from the fork's root).
- `build.sh`: assembles the package folder.
- `dev/`: installing it into an `ncdev run` test host and talking to it.

## Building

    # a standalone CPython 3.13 (python-build-standalone, install_only,
    # checked against the release's SHA256SUMS), with Hermes's locked
    # dependencies installed into it:
    uv export --frozen --no-dev --extra web --extra mcp --extra messaging --extra google \
        --no-emit-project --format requirements-txt -o req.txt
    <python>/bin/python3 -m pip install --require-hashes --no-deps --only-binary=:all: -r req.txt
    nativecluster/build.sh <out> <python> <nativecluster>/sdk/python/nativecluster

For a release, the package's program, the `hermes` script, carries the
Developer ID signature, the one file the host checks (`codesign --verify
--strict` against the team's requirement, at install and every start):
sign it last, after anything else touches the folder, zip with `ditto -c -k
--keepParent` (a script's signature rides in its extended attributes, which
ditto keeps and the host's `ditto -x -k` restores), and never `xattr -c`
the package afterwards. Unsigned, NativeCluster's Get refuses it ("code
object is not signed at all"); a Developer ID signature survives the round
trip (tried 2026-10-24). The Store's listing is `store.json` with
`store-icon.png` (`APP_STORE=store.json scripts/publish-app.sh`).

`ncdev check` does not pass yet: its scan reads Hermes's own source, which
names hosted models' clients, cloud hosts and local model runtimes that the
settings here leave off and the sandbox keeps from the network. Until that
is decided, `dev/install-into-test-host.sh` installs the zipped package into
a running `ncdev run` test host through the host's own steps (the host's
install checks apply; ncdev's scan does not run).
