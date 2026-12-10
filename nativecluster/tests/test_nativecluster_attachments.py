"""What the person attaches in Hermes's window on NativeCluster reaches Hermes as a file it can
read (Pablo, 2026-11-23: the composer's Attach menu did nothing for Files…, Folder…, Images… and
Paste image, the bridge's selectPaths, saveClipboardImage and the rest answering "not here").

Hermes runs in NativeCluster's sandbox, which lets it read its person's data folder alone, so the
window (nc-bridge.js) sends each picked, pasted or dropped file's bytes to Hermes's server
(POST /nc/attach, hermes_cli/nativecluster_attach.py), which saves it in the person's Files folder,
under attachments/<date>/; the interface then attaches the saved path. Here the real bridge runs in
node, with a page's document (the Mac's open panel is the page's file input), against the real
route, served as Hermes serves it.

    python -m pytest nativecluster/tests   (from the fork's root)
"""

import base64
import json
import os
import shutil
import socket
import subprocess
import sys
import threading
from datetime import date
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from hermes_cli import nativecluster_attach as attach

PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR4nGNgYGD4DwABBAEAwS2OUAAAAABJRU5ErkJggg==")

# The window: nc-bridge.js with a page's document, fetch and clipboard. Each step picks files in
# the open panel (or cancels it), or pastes, and calls one of the bridge's members; the answers,
# and what the window showed the person, are printed.
WINDOW = r"""
const [bridgePath, origin, stepsJson] = process.argv.slice(1)
globalThis.window = globalThis
globalThis.location = new URL(origin + '/')
globalThis.__NC_BASE__ = ''
const nodeFetch = globalThis.fetch
const sent = []
globalThis.fetch = (input, init) => {
  sent.push(String(input))
  return nodeFetch(new URL(String(input), location.href).href, init)
}
function element(tag) {
  const el = {
    tagName: tag.toUpperCase(), children: [], attributes: {}, style: {}, textContent: '', listeners: {}, parentNode: null,
    appendChild(c) { c.parentNode = el; el.children.push(c); return c },
    removeChild(c) { el.children = el.children.filter(x => x !== c); c.parentNode = null; return c },
    remove() { if (el.parentNode) el.parentNode.removeChild(el) },
    setAttribute(k, v) { el.attributes[k] = String(v) },
    addEventListener(t, f) { (el.listeners[t] = el.listeners[t] || []).push(f) },
    click() {
      if (el.tagName === 'INPUT' && el.attributes.type === 'file') return panel(el)
      ;(el.listeners.click || []).forEach(f => f({}))
    }
  }
  return el
}
const body = element('body')
globalThis.document = { body, createElement: element,
  getElementById(id) { return body.children.find(c => c.attributes.id === id) || null } }
const shown = () => body.children.filter(c => c.tagName === 'DIV').map(b => b.children[0].textContent)
const inputs = []
let choice = null
function file(spec) {
  const bytes = spec.b64 ? Buffer.from(spec.b64, 'base64') : Buffer.from(spec.text || '')
  const f = new File([bytes], spec.name, { type: spec.type || '' })
  if (spec.relative) Object.defineProperty(f, 'webkitRelativePath', { value: spec.relative })
  if (spec.size) Object.defineProperty(f, 'size', { value: spec.size })
  return f
}
// The Mac's open panel: what the step chose, or its Cancel.
function panel(input) {
  inputs.push({ ...input.attributes })
  setTimeout(() => {
    if (choice === 'cancel') return (input.listeners.cancel || []).forEach(f => f({}))
    input.files = choice.map(file)
    ;(input.listeners.change || []).forEach(f => f({}))
  }, 5)
}
let clipboard = null
Object.defineProperty(navigator, 'clipboard', { configurable: true, value: {
  read: async () => {
    if (clipboard === 'refused') throw Object.assign(new Error('denied'), { name: 'NotAllowedError' })
    return (clipboard || []).map(item => ({ types: [item.type],
      getType: async () => new Blob([Buffer.from(item.b64 || '', 'base64')], { type: item.type }) }))
  },
  readText: async () => ''
} })
require(bridgePath)
const desktop = window.hermesDesktop
;(async () => {
  const out = []
  for (const step of JSON.parse(stepsJson)) {
    choice = step.choose === undefined ? null : step.choose
    clipboard = step.clipboard === undefined ? null : step.clipboard
    sent.length = 0
    inputs.length = 0
    const args = (step.args || []).map(a => a && a.bytes !== undefined ? new Uint8Array(Buffer.from(a.bytes, 'base64'))
      : a && a.file ? file(a.file) : a)
    let result, error
    try {
      result = await desktop[step.call](...args)
    } catch (e) {
      error = e.message
    }
    out.push({ result: result === undefined ? null : result, error: error || null, shown: shown(), sent: sent.slice(), inputs: inputs.slice(),
      required: typeof desktop[step.call] === 'function' })
  }
  // Printed, then gone: a notice's timer would hold node for its twelve seconds.
  process.stdout.write(JSON.stringify(out) + '\n', () => process.exit(0))
})()
"""


class Server:
    """The attach route as Hermes's process serves it, on an address of this computer."""

    def __init__(self, files: Path) -> None:
        import uvicorn

        async def app(scope, receive, send):
            if scope["path"] == attach.PATH:
                return await attach.answer(scope, receive, send, str(files))
            await send({"type": "http.response.start", "status": 404, "headers": []})
            await send({"type": "http.response.body", "body": b""})

        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.origin = f"http://127.0.0.1:{self.sock.getsockname()[1]}"
        self.server = uvicorn.Server(uvicorn.Config(app, log_level="warning", lifespan="off"))
        self.thread = threading.Thread(target=self.server.run, kwargs={"sockets": [self.sock]}, daemon=True)
        self.thread.start()

    def stop(self) -> None:
        self.server.should_exit = True
        self.thread.join(timeout=10)


@pytest.fixture
def data(tmp_path):
    files = tmp_path / "data" / "Files"
    files.mkdir(parents=True)
    server = Server(files)
    yield tmp_path / "data", server
    server.stop()


def window(server, steps):
    node = shutil.which("node")
    assert node, "node runs the window's bridge"
    out = subprocess.run([node, "-e", WINDOW, str(ROOT / "nativecluster" / "nc-bridge.js"), server.origin,
                          json.dumps(steps)], capture_output=True, text=True, timeout=60, check=False)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def today(data: Path) -> Path:
    return data / "Files" / "attachments" / date.today().isoformat()


def everything(root: Path):
    return sorted(str(p.relative_to(root)) for p in root.rglob("*") if p.is_file())


def text(name, words, **kw):
    return dict(kw, name=name, text=words)


def test_files_picked_are_saved_in_files_and_their_paths_answered(data):
    root, server = data
    picked, again = window(server, [
        {"call": "selectPaths", "args": [{"title": "Add files as context", "attach": True}],
         "choose": [text("report.txt", "the report"), text("notes.md", "# notes")]},
        {"call": "selectPaths", "args": [{"title": "Add files as context", "attach": True}], "choose": [text("report.txt", "v2")]},
    ])
    assert picked["inputs"] == [{"type": "file", "multiple": ""}], "the Mac's open panel, several files at once"
    assert picked["result"] == [str(today(root) / "report.txt"), str(today(root) / "notes.md")]
    assert (today(root) / "report.txt").read_text() == "the report"
    assert (today(root) / "notes.md").read_text() == "# notes"
    assert picked["shown"] == []
    # The same name again never replaces the first.
    assert again["result"] == [str(today(root) / "report-2.txt")]
    assert (today(root) / "report.txt").read_text() == "the report"


def test_a_cancelled_pick_answers_nothing_and_saves_nothing(data):
    root, server = data
    [cancelled] = window(server, [{"call": "selectPaths", "args": [{"attach": True}], "choose": "cancel"}])
    assert cancelled["result"] == [] and cancelled["error"] is None
    assert cancelled["sent"] == [] and cancelled["shown"] == []
    assert everything(root) == []


def test_images_takes_images_alone_and_says_so_of_another_file(data):
    root, server = data
    [step] = window(server, [{"call": "selectPaths", "choose": [
        {"name": "shot.png", "b64": base64.b64encode(PNG).decode(), "type": "image/png"}, text("report.pdf", "%PDF")],
        "args": [{"title": "Attach images", "attach": True, "filters": [
            {"name": "Images…", "extensions": ["png", "jpg", "jpeg", "gif", "webp", "bmp", "tiff"]}]}]}])
    assert step["inputs"][0]["accept"] == ".png,.jpg,.jpeg,.gif,.webp,.bmp,.tiff"
    assert step["result"] == [str(today(root) / "shot.png")]
    assert (today(root) / "shot.png").read_bytes() == PNG
    assert step["shown"] == ["Hermes could not attach report.pdf. Choose a png, jpg, jpeg, gif, webp, bmp or tiff file."]
    assert everything(root) == [f"Files/attachments/{date.today().isoformat()}/shot.png"]


def test_a_name_from_the_mac_is_saved_safely_inside_files(data):
    root, server = data
    names = ["..", ".hidden", "a\\b.txt", "bell\x07.txt", "colon:name.txt", "../../escape.txt"]
    [step] = window(server, [{"call": "selectPaths", "args": [{"attach": True}], "choose": [text(n, n) for n in names]}])
    saved = [Path(p) for p in step["result"]]
    assert len(saved) == len(names)
    for path, name in zip(saved, names):
        assert path.parent == today(root), path
        assert not path.name.startswith(".") and not any(c in path.name for c in "/\\:\x07")
        assert path.read_text() == name
    assert all(p.startswith("Files/attachments/") for p in everything(root))


def test_a_file_over_the_cap_is_said_so_and_nothing_is_kept(data, monkeypatch):
    root, server = data
    # The window's own check, before anything is sent.
    [big] = window(server, [{"call": "selectPaths", "args": [{"attach": True}], "choose": [text("film.mov", "x", size=101 * 1024 * 1024)]}])
    assert big["result"] == [] and big["sent"] == []
    assert big["shown"] == ["Hermes could not attach film.mov. It is larger than 100 MB, the most Hermes takes in one file."]
    # Hermes's own, for what is sent anyway.
    monkeypatch.setattr(attach, "MAX_BYTES", 8)
    [sent] = window(server, [{"call": "selectPaths", "args": [{"attach": True}],
                              "choose": [text("small.txt", "ok"), text("long.txt", "123456789")]}])
    assert sent["result"] == [str(today(root) / "small.txt")]
    [said] = sent["shown"]
    assert said.startswith("Hermes could not attach long.txt. It is larger than") and said.endswith(
        "the most Hermes takes in one file."), said
    assert everything(root) == [f"Files/attachments/{date.today().isoformat()}/small.txt"]


def test_paste_image_saves_the_clipboards_image(data):
    root, server = data
    png = base64.b64encode(PNG).decode()
    pasted, none, refused = window(server, [
        {"call": "saveClipboardImage", "clipboard": [{"type": "image/png", "b64": png}]},
        {"call": "saveClipboardImage", "clipboard": [{"type": "text/plain", "b64": ""}]},
        {"call": "saveClipboardImage", "clipboard": "refused"},
    ])
    assert pasted["result"] == str(today(root) / "pasted-image.png")
    assert (today(root) / "pasted-image.png").read_bytes() == PNG
    # No image: the composer says "No image found in clipboard".
    assert none["result"] == "" and none["error"] is None
    # The Mac's Paste confirmation declined: said so, with the way that needs none.
    assert "could not read the clipboard" in refused["error"] and "⌘V" in refused["error"]


def test_a_pasted_or_dropped_image_and_a_long_paste_are_saved(data):
    root, server = data
    png = base64.b64encode(PNG).decode()
    image, named, pasted_text, dropped = window(server, [
        {"call": "saveImageBuffer", "args": [{"bytes": png}, ".png"]},
        {"call": "saveImageBuffer", "args": [{"bytes": png}, ".png", "Screen Shot 2026-11-23.png"]},
        {"call": "savePastedText", "args": ["a very long paste"]},
        {"call": "stageFileForAttach", "args": [{"file": text("dropped.csv", "a,b\n1,2\n")}]},
    ])
    assert image["result"] == str(today(root) / "pasted-image.png")
    assert named["result"] == str(today(root) / "Screen Shot 2026-11-23.png")
    assert pasted_text["result"] == str(today(root) / "pasted-text.txt")
    assert (today(root) / "pasted-text.txt").read_text() == "a very long paste"
    assert dropped["result"] == str(today(root) / "dropped.csv")
    assert (today(root) / "dropped.csv").read_text() == "a,b\n1,2\n"


def test_a_dropped_file_has_no_path_on_the_mac(data):
    _root, server = data
    [step] = window(server, [{"call": "getPathForFile", "args": [{"file": text("x.txt", "x")}]}])
    assert step["result"] == ""


def test_a_picked_folder_is_copied_into_a_folder_of_its_own(data):
    root, server = data
    folder = [text("a.txt", "A", relative="Project/a.txt"), text("b.txt", "B", relative="Project/sub/b.txt"),
              text(".DS_Store", "finder", relative="Project/.DS_Store")]
    picked, again = window(server, [
        {"call": "selectPaths", "args": [{"directories": True, "attach": True}], "choose": folder},
        {"call": "selectPaths", "args": [{"directories": True, "attach": True}], "choose": folder[:1]},
    ])
    assert picked["inputs"] == [{"type": "file", "webkitdirectory": ""}]
    assert picked["result"] == [str(today(root) / "Project")]
    assert (today(root) / "Project" / "a.txt").read_text() == "A"
    assert (today(root) / "Project" / "sub" / "b.txt").read_text() == "B"
    assert not (today(root) / "Project" / ".DS_Store").exists()
    assert again["result"] == [str(today(root) / "Project-2")]
    assert picked["shown"] == [] and again["shown"] == []


def test_a_folder_too_large_to_copy_is_refused_in_words_before_anything_is_copied(data):
    root, server = data
    many = [text(f"f{i}.txt", "x", relative=f"Photos/f{i}.txt") for i in range(1001)]
    big = [text("raw.dng", "x", relative="Raw/raw.dng", size=501 * 1024 * 1024)]
    too_many, too_big, empty = window(server, [
        {"call": "selectPaths", "args": [{"directories": True, "attach": True}], "choose": many},
        {"call": "selectPaths", "args": [{"directories": True, "attach": True}], "choose": big},
        {"call": "selectPaths", "args": [{"directories": True, "attach": True}], "choose": []},
    ])
    assert too_many["result"] == [] and too_many["sent"] == []
    assert too_many["shown"][0].startswith("Hermes could not attach Photos. It holds 1001 files")
    assert "at most 1000 files and 500 MB" in too_many["shown"][0]
    assert too_big["result"] == [] and too_big["sent"] == []
    assert empty["result"] == [] and empty["shown"] == ["The folder you picked holds no files for Hermes to attach."]
    assert everything(root) == []


def test_a_folder_picked_to_work_in_is_never_copied_and_says_why(data):
    # "Change working folder" and a project's folders ask for a folder to work in, which on the Mac
    # would be a path the sandbox keeps Hermes from; a copy would quietly work on something else.
    root, server = data
    workspace, project = window(server, [
        {"call": "selectPaths", "args": [{"directories": True, "multiple": False, "title": "Change working folder"}],
         "choose": [text("a.txt", "A", relative="Project/a.txt")]},
        {"call": "selectPaths", "args": [{"directories": True, "multiple": True}],
         "choose": [text("a.txt", "A", relative="Project/a.txt")]},
    ])
    for step in (workspace, project):
        assert step["result"] == [] and step["inputs"] == [] and step["sent"] == []
        [said] = step["shown"]
        assert "cannot open a folder elsewhere on this Mac" in said and "Folder\u2026" in said
    assert everything(root) == []


def test_every_attachment_is_written_inside_files_alone(data):
    root, server = data
    png = base64.b64encode(PNG).decode()
    window(server, [
        {"call": "selectPaths", "args": [{"attach": True}], "choose": [text("../../../../outside.txt", "x"), text("/etc/hosts", "x")]},
        {"call": "selectPaths", "args": [{"directories": True, "attach": True}],
         "choose": [text("x.txt", "x", relative="Evil/../../../../escape.txt"), text("y.txt", "y", relative="Evil/../y.txt")]},
        {"call": "saveImageBuffer", "args": [{"bytes": png}, "../../png", "../../../up.png"]},
        {"call": "saveClipboardImage", "clipboard": [{"type": "image/png", "b64": png}]},
        {"call": "savePastedText", "args": ["text"]},
    ])
    written = [p for p in everything(root.parent) if not p.startswith("data/")]
    assert written == [], "written outside the data folder"
    assert everything(root) and all(p.startswith("Files/attachments/") for p in everything(root))
    assert not [p for p in os.listdir(root) if p != "Files"]


def test_an_attached_images_thumbnail_may_be_decoded_on_the_page(monkeypatch):
    # Found in WebKit on 2026-11-23, Images… picking a picture: "Refused to connect to
    # data:image/png;base64,… because it does not appear in the connect-src directive". The
    # interface makes a chip's thumbnail from the image's data URL with fetch (apps/desktop's
    # lib/image-resize.ts), and the chip was left blank. A data URL reaches no host.
    import types

    kit = types.ModuleType("nativecluster")
    kit.otherwise_acting_for = lambda *a, **k: None
    kit.person_of = lambda scope: ""
    monkeypatch.setitem(sys.modules, "nativecluster", kit)
    monkeypatch.syspath_prepend(str(ROOT / "nativecluster"))
    sys.modules.pop("nc_main", None)
    import nc_main

    for skills in ("1", "0"):
        monkeypatch.setenv("LB_HERMES_SKILLS", skills)
        policy = dict(p.split(None, 1) for p in nc_main.page_policy().decode().split("; "))
        assert "data:" in policy["connect-src"].split()
        assert policy["default-src"] == "'self'"
