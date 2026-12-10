"""What the person attaches in Hermes's window reaches the agent as a file it reads (Pablo,
2026-11-23: the composer's Attach menu did nothing for Files…, Folder…, Images… and Paste image).

Hermes started as NativeCluster starts it, its window the real bridge (nc-bridge.js in node). A file
picked in the Mac's open panel is sent to Hermes and saved in the person's Files folder; the
interface attaches the saved path as Hermes's desktop app attaches a picked one (file.attach, then
the message naming it), and the group's model is given the file's words. A picked image is
previewed through Hermes's own server, and attached as the interface attaches it. Another person's window saves nothing here.

    python -m pytest nativecluster/tests/e2e   (from the fork's root)
"""

import base64
import json
import uuid
from datetime import date
from pathlib import Path

import httpx

from .fakehost import PERSON

PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR4nGNgYGD4DwABBAEAwS2OUAAAAABJRU5ErkJggg==")


def _attachments(h) -> Path:
    return h.data / "Files" / "attachments" / date.today().isoformat()


def test_a_picked_file_reaches_the_model_through_its_saved_path(start_hermes):
    h = start_hermes()
    w = h.browser_window()
    w.do("open")
    words = "The quarterly figure is " + uuid.uuid4().hex
    w.do("choose", files=[{"name": "report.txt", "text": words}])
    [path] = w.do("bridge", member="selectPaths", args=[{"title": "Add files as context", "attach": True}])["result"]
    assert Path(path) == _attachments(h) / "report.txt"
    assert Path(path).read_text(encoding="utf-8") == words

    sid = w.new_chat(str(h.data / "Files"))
    attached = w.call("file.attach", {"session_id": sid, "path": path, "name": "report.txt"})
    assert attached["attached"] is True
    assert attached["ref_text"] == f"@file:attachments/{date.today().isoformat()}/report.txt"
    w.submit(sid, "Summarise " + attached["ref_text"])
    w.reply(sid)
    assert any(words in json.dumps(body) for body in h.host.model_bodies), "the model never read the file"


def test_a_picked_image_is_previewed_and_attached(start_hermes):
    h = start_hermes()
    w = h.browser_window()
    w.do("open")
    w.do("choose", files=[{"name": "shot.png", "b64": base64.b64encode(PNG).decode(), "type": "image/png"}])
    [path] = w.do("bridge", member="selectPaths", args=[{"attach": True, "filters": [{"name": "Images", "extensions": ["png"]}]}])["result"]
    assert Path(path) == _attachments(h) / "shot.png"
    # The chip's preview, read through Hermes's own server as the desktop app reads a local file.
    preview = w.do("bridge", member="readFileDataUrl", args=[path])["result"]
    assert preview == "data:image/png;base64," + base64.b64encode(PNG).decode()
    gone = w.do("bridge", member="readFileDataUrl", args=[str(_attachments(h) / "gone.png")])["result"]
    assert gone["ok"] is False and gone["error"] == "ENOENT"

    # Attached as the interface attaches an image to this gateway's own queue (a native dial:
    # store/composer-queue.ts serverOwnsComposerQueue): the bytes its preview read, uploaded.
    queued = w.do("bridge", member="api", args=[{"path": "/api/chat/image-upload", "method": "POST",
                                                 "body": {"data_url": preview, "filename": "shot.png"}}])["result"]
    assert queued["ok"] is True and Path(queued["path"]).read_bytes() == PNG


def test_a_cancelled_pick_saves_nothing(start_hermes):
    h = start_hermes()
    w = h.browser_window()
    w.do("open")
    w.do("choose", files="cancel")
    assert w.do("bridge", member="selectPaths", args=[{"attach": True}])["result"] == []
    assert not (h.data / "Files" / "attachments").exists()


def test_another_persons_window_saves_nothing_here(start_hermes):
    h = start_hermes()
    other = "p_other" + PERSON[7:]
    transport = httpx.HTTPTransport(uds=h.app_socket)
    with httpx.Client(transport=transport, base_url="http://hermes.e2e", timeout=30) as c:
        refused = c.post("/nc/attach?name=x.txt", content=b"x", headers=h.front.headers(other))
        cross = c.post("/nc/attach?name=y.txt", content=b"y",
                       headers=dict(h.front.headers(), Origin="https://elsewhere.example"))
        own = c.post("/nc/attach?name=z.txt", content=b"z", headers=dict(h.front.headers(), Origin="http://hermes.e2e"))
    assert refused.status_code == 403 and cross.status_code == 403
    assert own.status_code == 200 and Path(own.json()["path"]) == _attachments(h) / "z.txt"
    assert sorted(p.name for p in _attachments(h).iterdir()) == ["z.txt"]
