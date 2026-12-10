"""POST /nc/attach: what a person attaches in Hermes's window on NativeCluster, saved in their
Files folder where Hermes can read it (hermes_cli/nativecluster_attach.py).

Pablo, 2026-11-23: in Hermes's window on NativeCluster the composer's Attach menu did nothing for
Files…, Folder…, Images… and Paste image. A path picked elsewhere on the Mac is one the app's
sandbox keeps Hermes from opening, so the window sends the bytes and this saves them under
Files/attachments/<date>/, never anywhere else, never over another file, never larger than the cap.
"""

import asyncio
import json
import os
from datetime import date
from pathlib import Path

import pytest

from hermes_cli import nativecluster_attach as attach


def _post(files: Path, query: str, chunks=(b"",), *, method="POST", headers=(), leave_after=None):
    """The route as the window's request reaches it: the body in chunks, the window leaving after
    leave_after of them when given. (status, answer) or (None, None) for no answer."""
    sent = []
    pending = list(chunks)
    count = 0

    async def receive():
        nonlocal count
        if leave_after is not None and count >= leave_after:
            return {"type": "http.disconnect"}
        count += 1
        chunk = pending.pop(0) if pending else b""
        return {"type": "http.request", "body": chunk, "more_body": bool(pending)}

    async def send(msg):
        sent.append(msg)

    scope = {"type": "http", "method": method, "path": attach.PATH, "query_string": query.encode("ascii"),
             "headers": list(headers)}
    asyncio.run(attach.answer(scope, receive, send, str(files)))
    if not sent:
        return None, None
    return sent[0]["status"], json.loads(sent[1]["body"])


def _q(**kw):
    from urllib.parse import urlencode

    return urlencode(kw)


def _everything(root: Path):
    return sorted(str(p.relative_to(root)) for p in root.rglob("*") if p.is_file() or p.is_symlink())


@pytest.fixture
def files(tmp_path):
    f = tmp_path / "data" / "Files"
    f.mkdir(parents=True)
    return f


def _today(files: Path) -> Path:
    return files / "attachments" / date.today().isoformat()


def test_a_file_is_saved_in_todays_attachments_and_its_path_answered(files):
    status, out = _post(files, _q(name="report.pdf"), [b"%PDF-1.7 ", b"the report"])
    assert status == 200 and out["ok"] is True
    saved = Path(out["path"])
    assert saved == _today(files) / "report.pdf"
    assert saved.read_bytes() == b"%PDF-1.7 the report"


def test_a_name_already_there_is_never_replaced(files):
    first = _post(files, _q(name="report.pdf"), [b"one"])[1]["path"]
    second = _post(files, _q(name="report.pdf"), [b"two"])[1]["path"]
    third = _post(files, _q(name="report.pdf"), [b"three"])[1]["path"]
    assert [Path(p).name for p in (first, second, third)] == ["report.pdf", "report-2.pdf", "report-3.pdf"]
    assert [Path(p).read_bytes() for p in (first, second, third)] == [b"one", b"two", b"three"]


@pytest.mark.parametrize("name", [
    "../../escape.txt", "..", ".", "/etc/passwd", "a/b/c.txt", "c\\d.txt", ".hidden", "...",
    "bell\x07and\nnewline.txt", "colon:name.txt", "", "   ", "\x00", "x" * 400 + ".txt", "é" * 300 + ".md",
])
def test_a_name_never_leaves_the_folder_nor_hides_nor_carries_control_characters(files, name):
    status, out = _post(files, _q(name=name), [b"bytes"])
    assert status == 200, out
    saved = Path(out["path"])
    assert saved.parent == _today(files)
    assert not saved.name.startswith(".")
    assert not any(c in saved.name for c in "/\\:") and all(ord(c) >= 32 and c != "\x7f" for c in saved.name)
    assert len(saved.name.encode("utf-8")) <= attach.NAME_BYTES
    assert saved.read_bytes() == b"bytes"


def test_a_long_name_keeps_its_extension(files):
    out = _post(files, _q(name="x" * 400 + ".pdf"), [b"b"])[1]
    assert out["path"].endswith(".pdf")


def test_a_file_larger_than_the_cap_is_refused_in_words_and_nothing_is_kept(files, monkeypatch):
    monkeypatch.setattr(attach, "MAX_BYTES", 10)
    status, out = _post(files, _q(name="big.bin"), [b"123456", b"78901"])
    assert status == 413 and out["ok"] is False
    assert "larger than" in out["error"] and "the most Hermes takes in one file" in out["error"]
    assert _everything(files) == []


def test_a_file_declared_larger_than_the_cap_is_refused_before_it_is_read(files, monkeypatch):
    monkeypatch.setattr(attach, "MAX_BYTES", 10)
    status, out = _post(files, _q(name="big.bin"), [b"never read"], headers=[(b"content-length", b"11")],
                        leave_after=0)
    assert status == 413 and "larger than" in out["error"]
    assert _everything(files) == []


def test_the_cap_is_one_hundred_megabytes():
    assert attach.MAX_BYTES == 100 * 1024 * 1024
    assert "100 MB" in attach.too_large()


def test_a_window_that_leaves_mid_upload_leaves_nothing(files):
    status, out = _post(files, _q(name="half.bin"), [b"first half", b"second half"], leave_after=1)
    assert (status, out) == (None, None)
    assert _everything(files) == []


def test_a_picked_folder_gets_a_folder_of_its_own_and_its_files_their_places(files):
    folder = _post(files, _q(folder="Project"))[1]["path"]
    assert Path(folder) == _today(files) / "Project"
    a = _post(files, _q(into=folder, name="notes.txt"), [b"a"])[1]["path"]
    b = _post(files, _q(into=folder, name="sub/deeper/b.txt"), [b"b"])[1]["path"]
    assert Path(a) == Path(folder) / "notes.txt" and Path(a).read_bytes() == b"a"
    assert Path(b) == Path(folder) / "sub" / "deeper" / "b.txt" and Path(b).read_bytes() == b"b"
    again = _post(files, _q(folder="Project"))[1]["path"]
    assert Path(again).name == "Project-2"


def test_a_folders_file_never_climbs_out_of_it(files):
    folder = Path(_post(files, _q(folder="Project"))[1]["path"])
    for name in ("../../../escape.txt", "sub/../../escape2.txt", "/abs/escape3.txt", "..\\..\\escape4.txt"):
        out = _post(files, _q(into=str(folder), name=name), [b"x"])[1]
        assert out["ok"] is True
        assert folder in Path(out["path"]).parents
    assert all(p.startswith("attachments/") for p in _everything(files))


@pytest.mark.parametrize("into", ["{files}", "{files}/attachments", "{outside}", "{files}/attachments/../../..",
                                  "/nonexistent/folder"])
def test_a_file_goes_only_into_one_of_the_attachment_folders(files, tmp_path, into):
    outside = tmp_path / "outside"
    outside.mkdir()
    (files / "attachments").mkdir()
    status, out = _post(files, _q(into=into.format(files=files, outside=outside), name="x.txt"), [b"x"])
    assert status == 400 and out["ok"] is False and out["error"]
    assert _everything(files) == [] and _everything(outside) == []


def test_nothing_is_written_through_a_link_to_elsewhere(files, tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    os.symlink(outside, files / "attachments")
    status, out = _post(files, _q(name="x.txt"), [b"x"])
    assert status == 409 and out["ok"] is False
    assert _everything(outside) == []
    os.unlink(files / "attachments")
    folder = Path(_post(files, _q(folder="Project"))[1]["path"])
    os.symlink(outside, folder / "sub")
    status, out = _post(files, _q(into=str(folder), name="sub/x.txt"), [b"x"])
    assert status == 409 and out["ok"] is False
    assert _everything(outside) == []


def test_only_a_post_attaches(files):
    status, out = _post(files, _q(name="x.txt"), method="GET")
    assert status == 405 and out["ok"] is False
    assert _everything(files) == []
