# Hermes on NativeCluster

Hermes Agent by Nous Research (MIT; `LICENSE` at the top of this repository)
as a NativeCluster app: it runs on a group's own Macs, inside NativeCluster's
app sandbox, every model call waiting in NativeCluster's one line on the
group's own models. This branch is Nous's Hermes v1.0.0 (2026-12-08) plus
this folder and marked changes to Hermes's own code (search for
"NativeCluster:"), among them:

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
  names (Telegram, web search, the Skills Hub, the MCP servers people add).
  From NativeCluster 0.3.7 they limit nothing: Hermes reaches whatever
  server it calls, never this Mac's own services. `mcp-hosts.json` is the
  hosts of the servers Hermes's MCP catalog offered until 1.0 removed it
  (#148223; servers are now added by address), as recorded from each
  server's OAuth metadata (`dev/probe_mcp_hosts.py`, run in a 0.22 tree),
  and `dev/write_planes.py` writes the planes from it.
- `tests/`: the NativeCluster parts' own tests, one command from the fork's
  root: `nativecluster/run-tests.sh` (`PYTHON` names Hermes's test
  environment's Python; `NC_KIT` NativeCluster's `sdk/python/nativecluster`,
  by default the NativeCluster checkout beside the fork; pytest's own
  arguments pass through, `-k` to pick tests). `tests/e2e/` starts Hermes as
  NativeCluster starts it, against a fake host (`fakehost.py`: the host's
  socket and tickets, the one line with the host's lanes on a clock the test
  moves on, a model that answers, streams slowly or stays silent), and drives
  it as its window does: `nc-bridge.js` in node (`window.js`), with the
  page's WebSocket and fetch, through a front that adds the host's ticket to
  each request. `NC_E2E_PACKAGE=<a folder build.sh made>` runs the same tests
  against that package as it ships, its own Python and kit.
- `build.sh`: assembles the package folder and signs every program in it
  (`package_code.py` finds them and checks the signatures).
- `notes.txt`: what is new in this release, for the Store (publish-app.sh's
  notes file).
- `dev/`: installing it into an `ncdev run` test host and talking to it.

## Building

    # a standalone CPython 3.14 (python-build-standalone, install_only, the
    # version pm/lock.json pins, checked against the release's SHA256SUMS),
    # with Hermes's locked dependencies installed into it:
    uv export --frozen --no-dev --extra web --extra mcp --extra messaging --extra google \
        --no-emit-project --format requirements-txt -o req.txt
    <python>/bin/python3 -m pip install --require-hashes --no-deps --only-binary=:all: -r req.txt
    # Hermes's window, as its desktop app builds it (a pnpm workspace from 1.0):
    pnpm install --frozen-lockfile
    (cd apps/desktop && pnpm exec vite build --configLoader runner)
    nativecluster/build.sh <out> <python> <nativecluster>/sdk/python/nativecluster

`build.sh` signs the package with our Developer ID (team RM68U4477F, from
this Mac's keychain; `HERMES_SIGN_IDENTITY` names another of the team's
identities), and a build that cannot sign fails. From NativeCluster 0.4.17
the Store publishes a package only once Apple's notary service calls it
Accepted (NativeCluster's register, NC-121), and Apple asks every Mach-O
file in it for a Developer ID signature with the hardened runtime and a
secure timestamp: Hermes 0.22.8, whose Python was signed ad hoc, was
Invalid. So the build signs each one (the Python, its libraries and every
extension module, libraries first, the programs last), keeps a universal
file's Apple silicon code alone (NativeCluster runs on Apple silicon, and
the package's Python is arm64 alone), and fails unless all of them pass
(`package_code.py check`). No entitlement is given: the hardened runtime's
library validation stays on, so the package's Python loads only libraries
signed by Apple or by our team. Every library the package carries is; a
compiled package someone installs later with that Python (into `~/.local` from execute_code, or a
venv made from it) does not load there, which Hermes's own hint for a
missing module already steers away from (run such code with the terminal's
Python). The JIT stays off (Python's default; it would need allow-jit).

The package's program, the `hermes` script, is the one file the host
checks (`codesign --verify --strict` against the team's requirement, at
install and every start): the build signs it last. Zip the folder with
`ditto -c -k --keepParent` (a script's signature rides in its extended
attributes, which ditto keeps and the host's `ditto -x -k` restores), and
never `xattr -c` the package afterwards. Unsigned, NativeCluster's Get
refuses it ("code object is not signed at all"); a Developer ID signature
survives the round trip (tried 2026-10-24). Before publishing, NativeCluster's
`make notary-check NOTARY_FILE=<the zip>` sends it to Apple's notary service
(publish-app.sh does so again). The Store's listing is `store.json` with
`store-icon.png` (`APP_STORE=store.json scripts/publish-app.sh`), and the
release's notes `notes.txt`.

`ncdev check` does not pass yet: its scan reads Hermes's own source, which
names hosted models' clients, cloud hosts and local model runtimes that the
settings here leave off and the sandbox keeps from the network. Until that
is decided, `dev/install-into-test-host.sh` installs the zipped package into
a running `ncdev run` test host through the host's own steps (the host's
install checks apply; ncdev's scan does not run).
