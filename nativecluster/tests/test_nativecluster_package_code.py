"""The package's programs are signed for Apple's notary service (NativeCluster's
register, NC-121): build.sh signs every Mach-O file in the package with our
Developer ID, the hardened runtime and a timestamp, thins universal files to
Apple silicon's code, and fails if anything is left ad hoc. package_code.py
finds those files and checks them (Hermes 0.22.8 went out with 72 of them ad
hoc, five with unsigned Intel slices, and Apple's notary service called it
Invalid).

    python -m pytest nativecluster/tests   (from the fork's root)
"""

import os
import shutil
import struct
import subprocess
import sys
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "nativecluster"))

import package_code  # noqa: E402

ARM64, X86_64 = 0x0100000C, 0x01000007
MH_EXECUTE, MH_DYLIB, MH_BUNDLE = 2, 6, 8


def _thin(cpu, filetype):
    # mach_header_64: magic, cputype, cpusubtype, filetype, ncmds, sizeofcmds, flags, reserved
    return struct.pack("<IiiIIIII", 0xFEEDFACF, cpu, 0, filetype, 0, 0, 0, 0)


def _fat(*slices):
    """A universal file of (cpu, filetype) slices, each at a 4 KiB boundary."""
    head = struct.pack(">II", 0xCAFEBABE, len(slices))
    body, offset = b"", 4096
    for cpu, filetype in slices:
        data = _thin(cpu, filetype).ljust(4096, b"\0")
        head += struct.pack(">iiIII", cpu, 0, offset, len(data), 12)
        body += data
        offset += len(data)
    return head.ljust(4096, b"\0") + body


def _write(path, data, mode=0o755):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    path.chmod(mode)
    return path


def test_mach_o_files_are_found_by_their_header_and_nothing_else_is(tmp_path):
    exe = _write(tmp_path / "bin/python3", _thin(ARM64, MH_EXECUTE))
    ext = _write(tmp_path / "lib/m.cpython-314-darwin.so", _thin(ARM64, MH_BUNDLE))
    fat = _write(tmp_path / "lib/u.abi3.so", _fat((X86_64, MH_BUNDLE), (ARM64, MH_BUNDLE)))
    # A Java class file starts with the same four bytes as a universal file.
    _write(tmp_path / "lib/A.class", struct.pack(">IHH", 0xCAFEBABE, 0, 52) + b"\0" * 64, 0o644)
    _write(tmp_path / "bin/pip3", b"#!/bin/sh\nexec python3 -m pip\n")
    _write(tmp_path / "lib/short", b"\xcf\xfa", 0o644)
    os.symlink("python3", tmp_path / "bin/python")

    assert package_code.macho(str(exe)) == (MH_EXECUTE, ["arm64"])
    assert package_code.macho(str(fat)) == (MH_BUNDLE, ["x86_64", "arm64"])
    assert [os.path.relpath(p, tmp_path) for p, _, _ in package_code.machos(str(tmp_path))] == [
        "bin/python3", "lib/m.cpython-314-darwin.so", "lib/u.abi3.so"]
    assert package_code.macho(str(ext)) == (MH_BUNDLE, ["arm64"])


def test_a_file_with_no_apple_silicon_code_fails_the_build(tmp_path):
    _write(tmp_path / "bin/python3", _thin(ARM64, MH_EXECUTE))
    _write(tmp_path / "lib/intel.so", _thin(X86_64, MH_BUNDLE))
    work = tmp_path / "work"
    work.mkdir()
    with pytest.raises(SystemExit) as e:
        package_code.prepare(str(tmp_path), str(work))
    assert "no Apple silicon code" in str(e.value) and "lib/intel.so" in str(e.value)


def test_programs_are_signed_after_libraries(tmp_path, monkeypatch):
    _write(tmp_path / "pkg/python/bin/python3", _thin(ARM64, MH_EXECUTE))
    _write(tmp_path / "pkg/python/lib/libpython3.14.dylib", _thin(ARM64, MH_DYLIB))
    _write(tmp_path / "pkg/python/lib/x.so", _thin(ARM64, MH_BUNDLE))
    universal = _write(tmp_path / "pkg/python/lib/u.abi3.so", _fat((X86_64, MH_BUNDLE), (ARM64, MH_BUNDLE)))
    thinned = []
    monkeypatch.setattr(package_code, "_thin", thinned.append)
    work = tmp_path / "work"
    work.mkdir()
    package_code.prepare(str(tmp_path / "pkg"), str(work))

    def listed(name):
        return [os.path.relpath(os.fsdecode(p), tmp_path / "pkg")
                for p in (work / name).read_bytes().split(b"\0") if p]

    assert listed("programs") == ["python/bin/python3"]
    assert listed("libraries") == ["python/lib/libpython3.14.dylib", "python/lib/u.abi3.so", "python/lib/x.so"]
    assert thinned == [str(universal)]


def _shown(*lines):
    return types.SimpleNamespace(returncode=0, stdout="", stderr="\n".join(lines) + "\n")


def _runner(archs="arm64", verified=True, shown=()):
    def run(argv, **_):
        if argv[0] == "lipo":
            return types.SimpleNamespace(returncode=0, stdout=archs + "\n", stderr="")
        if "--verify" in argv:
            return types.SimpleNamespace(returncode=0 if verified else 1, stdout="",
                                         stderr="" if verified else "code object is not signed at all")
        return _shown(*shown)
    return run


SIGNED = ("Format=Mach-O thin (arm64)",
          "CodeDirectory v=20500 size=38003 flags=0x10000(runtime) hashes=1182+2 location=embedded",
          "Authority=Developer ID Application: Pablo Eder (RM68U4477F)",
          "Authority=Developer ID Certification Authority",
          "Timestamp=Nov 11, 2026 at 4:36:37 PM",
          "TeamIdentifier=RM68U4477F")


def test_a_developer_id_signature_with_the_hardened_runtime_and_a_timestamp_passes():
    assert package_code.signature_faults("f", "RM68U4477F", run=_runner(shown=SIGNED)) == []


def test_what_apples_notary_service_refuses_is_named():
    adhoc = ("Format=Mach-O universal (x86_64 arm64)",
             "CodeDirectory v=20400 size=1 flags=0x20002(adhoc,linker-signed) hashes=1+0 location=embedded",
             "Signature=adhoc", "TeamIdentifier=not set")
    faults = package_code.signature_faults("f", "RM68U4477F", run=_runner("x86_64 arm64", True, adhoc))
    assert faults == ["code for x86_64 arm64, not Apple silicon's alone", "signed ad hoc",
                      "no Developer ID signature", "not signed by team RM68U4477F",
                      "no hardened runtime", "no secure timestamp"]
    no_runtime = tuple(l.replace("0x10000(runtime)", "0x0(none)") for l in SIGNED)
    assert package_code.signature_faults("f", "RM68U4477F", run=_runner(shown=no_runtime)) == ["no hardened runtime"]
    untimed = tuple(l for l in SIGNED if not l.startswith("Timestamp="))
    assert package_code.signature_faults("f", "RM68U4477F", run=_runner(shown=untimed)) == ["no secure timestamp"]
    other_team = tuple(l.replace("RM68U4477F", "ZZZZZZZZZZ") for l in SIGNED)
    assert package_code.signature_faults("f", "RM68U4477F", run=_runner(shown=other_team)) == [
        "not signed by team RM68U4477F"]


@pytest.mark.skipif(sys.platform != "darwin" or not shutil.which("codesign"), reason="codesign is macOS's")
def test_a_package_left_ad_hoc_fails_its_check(tmp_path):
    """A real program, signed ad hoc as pip's wheels and python-build-standalone
    ship theirs: the check fails the build."""
    exe = tmp_path / "python/bin/python3"
    exe.parent.mkdir(parents=True)
    shutil.copy2(sys.executable, exe)
    subprocess.run(["codesign", "--force", "--sign", "-", str(exe)], check=True, capture_output=True)
    if package_code.macho(str(exe)) is None:
        pytest.skip("this Python is not a Mach-O program")
    with pytest.raises(SystemExit) as e:
        package_code.check(str(tmp_path), "RM68U4477F")
    assert "python/bin/python3: signed ad hoc" in str(e.value)
    assert "python/bin/python3: no Developer ID signature" in str(e.value)
