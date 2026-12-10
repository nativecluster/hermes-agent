"""What a person attaches in Hermes's window on NativeCluster, saved where Hermes can read it.

On Hermes's desktop app an attachment is a path on the person's computer, which the agent then
reads (`@file:~/Desktop/report.pdf`). On NativeCluster Hermes runs in the app sandbox, which lets
it read and write its person's data folder alone, so a file picked anywhere else on the Mac is a
path the agent cannot open: the composer's Files…, Folder…, Images… and Paste image did nothing
(Pablo, 2026-11-23). The window (nativecluster/nc-bridge.js) sends the file's bytes here instead,
and this saves them in the person's Files folder, the folder Hermes works in (nativecluster/
nc_main.py's WORK_FOLDER), as attachments/<date>/<name>; the window then attaches the saved path
as the desktop app attaches a picked one, so @file: references, images and context work as there.

    POST /nc/attach?name=<file name>                  the body is the file; answers where it is
    POST /nc/attach?folder=<folder name>              a new folder for a picked folder's files
    POST /nc/attach?into=<that folder>&name=<a/b.txt> one of them, at its place in that folder

Each answers JSON: {"ok": true, "path": <absolute path>} or {"ok": false, "error": <words the
window shows>}. nc_main.py's Front answers this route only for its own person's window (the
host's ticket, the person, the page's own origin), as its other routes. A saved name never
replaces a file already there (report-2.pdf beside report.pdf) and never leaves the folder it is
put in (no separators, no "..", no control characters); a file is at most MAX_BYTES, and one cut
short is never kept. Nothing is logged: neither a name nor a byte of a file.
"""

from __future__ import annotations

import contextlib
import itertools
import json
import os
import re
import tempfile
import unicodedata
from datetime import date
from pathlib import Path
from typing import Iterator, Optional
from urllib.parse import parse_qsl

PATH = "/nc/attach"
FOLDER = "attachments"
MAX_BYTES = 100 * 1024 * 1024
# A name's bytes, its extension's included: macOS takes 255, and a "-<n>" may be added.
NAME_BYTES = 200
_UNSAFE = re.compile(r"[\x00-\x1f\x7f/\\:]")
_EDGES = re.compile(r"^[\s.]+|[\s.]+$")


class Refused(Exception):
    def __init__(self, status: int, words: str) -> None:
        super().__init__(words)
        self.status, self.words = status, words


def safe_name(raw: str, fallback: str = "attachment") -> str:
    """One file's or folder's name that stays where it is put: separators and control characters
    become "_", no leading or trailing dot or space (so never "..", nothing hidden), and at most
    NAME_BYTES, its extension kept."""
    name = _EDGES.sub("", _UNSAFE.sub("_", unicodedata.normalize("NFC", str(raw or ""))))
    if not name:
        return fallback
    if len(name.encode("utf-8")) <= NAME_BYTES:
        return name
    stem, ext = os.path.splitext(name)
    if len(ext.encode("utf-8")) > 16:
        stem, ext = name, ""
    room = NAME_BYTES - len(ext.encode("utf-8"))
    return stem.encode("utf-8")[:room].decode("utf-8", "ignore").rstrip() + ext


def safe_parts(raw: str) -> list[str]:
    """A file's place inside a picked folder ("sub/notes.txt"), each part a safe name; a part
    that would stay or climb ("", ".", "..") is left out."""
    parts = [p for p in re.split(r"[/\\]", str(raw or "")) if p.strip() not in ("", ".", "..")]
    return [safe_name(p) for p in parts] or ["attachment"]


def _numbered(name: str, keep_extension: bool = True) -> Iterator[str]:
    """name, then name-2, name-3, ... (before its extension for a file)."""
    stem, ext = os.path.splitext(name) if keep_extension else (name, "")
    yield name
    for n in itertools.count(2):
        yield f"{stem}-{n}{ext}"


def _subfolder(folder: Path, parts: list[str]) -> Path:
    """folder/<parts>, each made in turn and none a link to elsewhere or a file."""
    here = folder
    for part in parts:
        here = here / part
        try:
            here.mkdir()
        except FileExistsError:
            if here.is_symlink() or not here.is_dir():
                raise Refused(409, "Something other than a folder is where its folder would go.")
    return here


def day_folder(files: Path) -> Path:
    """Files/attachments/<today>, made if it is not there."""
    return _subfolder(files, [FOLDER, date.today().isoformat()])


def new_folder(files: Path, name: str) -> Path:
    """A folder of its own for a picked folder's files, in today's attachments."""
    day, names = day_folder(files), _numbered(safe_name(name, "folder"), keep_extension=False)
    while True:
        folder = day / next(names)
        try:
            folder.mkdir()
        except FileExistsError:
            continue
        return folder


def _into(files: Path, into: str) -> Path:
    """A folder new_folder made, as the window names it back."""
    root = (files / FOLDER).resolve()
    try:
        folder = Path(into).resolve(strict=True)
    except (OSError, RuntimeError):
        raise Refused(400, "The folder it was to go in is not there any more.")
    if not folder.is_dir() or root not in folder.parents:
        raise Refused(400, "That is not one of Hermes's attachment folders.")
    return folder


def _reserve(folder: Path, name: str) -> Path:
    """name in folder, or name-2, name-3, ...: made empty and only if nothing is there, a link
    included, so a saved file never replaces another."""
    names = _numbered(name)
    while True:
        target = folder / next(names)
        try:
            os.close(os.open(target, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
        except FileExistsError:
            continue
        return target


def too_large() -> str:
    return f"It is larger than {MAX_BYTES // (1024 * 1024)} MB, the most Hermes takes in one file."


async def _receive_into(receive, fd: int) -> Optional[int]:
    """The request's body, written to fd (closed after); its size, None when the window left."""
    total = 0
    with os.fdopen(fd, "wb") as out:
        while True:
            msg = await receive()
            if msg.get("type") != "http.request":
                return None
            chunk = msg.get("body", b"")
            total += len(chunk)
            if total > MAX_BYTES:
                raise Refused(413, too_large())
            out.write(chunk)
            if not msg.get("more_body"):
                return total


async def save_file(files: Path, name: str, into: str, receive) -> Optional[Path]:
    """The request's body saved as name in today's attachments, or at its place in a picked
    folder's (into); None when the window left before it was all sent. Received whole first, then
    put under its name at once."""
    if into:
        parts = safe_parts(name)
        folder = _subfolder(_into(files, into), parts[:-1])
    else:
        parts, folder = [safe_name(name)], day_folder(files)
    fd, tmp = tempfile.mkstemp(prefix=".upload-", dir=folder)
    try:
        if await _receive_into(receive, fd) is None:
            return None
        target = _reserve(folder, parts[-1])
        try:
            os.replace(tmp, target)
        except OSError:
            target.unlink(missing_ok=True)
            raise
        return target
    finally:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(tmp)


def _declared_size(scope) -> int:
    for k, v in scope.get("headers") or []:
        if k == b"content-length":
            try:
                return int(v)
            except ValueError:
                return 0
    return 0


async def answer(scope, receive, send, files: str) -> None:
    """POST /nc/attach for the person's window (the module's docstring)."""
    if scope.get("method") != "POST":
        return await _json(send, 405, {"ok": False, "error": "An attachment is sent to Hermes with POST."})
    q = dict(parse_qsl((scope.get("query_string") or b"").decode("latin-1"), keep_blank_values=True))
    root = Path(files)
    try:
        if "folder" in q:
            path = new_folder(root, q["folder"])
        elif _declared_size(scope) > MAX_BYTES:
            raise Refused(413, too_large())
        else:
            path = await save_file(root, q.get("name", ""), q.get("into", ""), receive)
    except Refused as e:
        return await _json(send, e.status, {"ok": False, "error": e.words})
    except OSError as e:
        why = f" ({e.strerror})" if e.strerror else ""
        return await _json(send, 500, {"ok": False, "error": f"Hermes could not save it in its Files folder{why}."})
    if path is not None:
        await _json(send, 200, {"ok": True, "path": str(path)})


async def _json(send, status: int, out: dict) -> None:
    await send({"type": "http.response.start", "status": status,
                "headers": [(b"content-type", b"application/json"), (b"cache-control", b"no-store")]})
    await send({"type": "http.response.body", "body": json.dumps(out).encode("utf-8")})
