"""The package's programs and libraries, for build.sh's signing (NC-121).

    package_code.py prepare <package> <work>
    package_code.py check <package> <team>

`prepare` finds every Mach-O file in the package (Python's programs, its
libraries and every extension module), thins each universal one to Apple
silicon's code alone, and writes two NUL-separated lists into <work>:
`libraries` (signed first) and `programs` (MH_EXECUTE, signed last).
NativeCluster runs on Apple silicon alone and the package's Python is
arm64 alone, so an Intel slice is code no process of Hermes's ever loads:
it is taken out rather than signed, and a file with no Apple silicon code
fails the build.

`check` fails unless every Mach-O file in the package is Apple silicon's
alone and carries a Developer ID signature of <team> with the hardened
runtime and a secure timestamp, as Apple's notary service asks: nothing ad
hoc, unsigned or Intel is left.

Standard library only: it runs on the Python the build is given.
"""
import os
import stat
import struct
import subprocess
import sys

_THIN = {b"\xfe\xed\xfa\xce": ">", b"\xce\xfa\xed\xfe": "<", b"\xfe\xed\xfa\xcf": ">", b"\xcf\xfa\xed\xfe": "<"}
_FAT = (b"\xca\xfe\xba\xbe", b"\xca\xfe\xba\xbf")
_CPU = {7: "i386", 0x01000007: "x86_64", 12: "arm", 0x0100000C: "arm64", 0x0200000C: "arm64_32"}
MH_EXECUTE = 2


def macho(path):
    """(filetype, [architectures]) of a Mach-O file, None for any other file.
    A universal file's filetype is its first slice's."""
    with open(path, "rb") as f:
        head = f.read(4096)
        if len(head) < 16:
            return None
        magic = head[:4]
        if magic in _THIN:
            cpu, _, filetype = struct.unpack(_THIN[magic] + "iiI", head[4:16])
            return filetype, [_CPU.get(cpu, hex(cpu))]
        if magic not in _FAT:
            return None
        count = struct.unpack(">I", head[4:8])[0]
        # A Java class file starts with the same four bytes, then its
        # version (45 and up) where a universal file counts its slices.
        if not 0 < count < 20:
            return None
        wide = magic == _FAT[1]
        size = 32 if wide else 20
        archs, filetype = [], None
        for i in range(count):
            entry = head[8 + i * size:8 + (i + 1) * size]
            if len(entry) < size:
                return None
            cpu = struct.unpack(">i", entry[:4])[0]
            offset = struct.unpack(">Q", entry[8:16])[0] if wide else struct.unpack(">I", entry[8:12])[0]
            archs.append(_CPU.get(cpu, hex(cpu)))
            if filetype is None:
                f.seek(offset)
                slice_head = f.read(16)
                if slice_head[:4] in _THIN:
                    filetype = struct.unpack(_THIN[slice_head[:4]] + "I", slice_head[12:16])[0]
        if filetype is None:
            return None
        return filetype, archs


def machos(root):
    """Every Mach-O file under root, sorted: (path, filetype, archs)."""
    found = []
    for folder, _, files in os.walk(root):
        for name in files:
            path = os.path.join(folder, name)
            if os.path.islink(path) or not os.path.isfile(path):
                continue
            kind = macho(path)
            if kind:
                found.append((path, kind[0], kind[1]))
    return sorted(found)


def _thin(path):
    """Keeps a universal file's Apple silicon slice alone, in place."""
    mode = stat.S_IMODE(os.stat(path).st_mode)
    tmp = path + ".arm64"
    subprocess.run(["lipo", path, "-thin", "arm64", "-output", tmp], check=True)
    os.chmod(tmp, mode)
    os.replace(tmp, path)


def prepare(root, work):
    found = machos(root)
    foreign = [p for p, _, archs in found if "arm64" not in archs]
    if foreign:
        sys.exit("build.sh: no Apple silicon code in:\n  " + "\n  ".join(os.path.relpath(p, root) for p in foreign))
    thinned = [p for p, _, archs in found if len(archs) > 1]
    for path in thinned:
        _thin(path)
    libraries = [p for p, ft, _ in found if ft != MH_EXECUTE]
    programs = [p for p, ft, _ in found if ft == MH_EXECUTE]
    if not programs:
        sys.exit("build.sh: the package holds no program to sign (its Python?)")
    for name, paths in (("libraries", libraries), ("programs", programs)):
        with open(os.path.join(work, name), "wb") as f:
            f.write(b"".join(os.fsencode(p) + b"\0" for p in paths))
    print("package code: {} libraries, {} programs; {} universal files thinned to arm64{}".format(
        len(libraries), len(programs), len(thinned),
        "".join("\n  " + os.path.relpath(p, root) for p in thinned)))


def signature_faults(path, team, run=subprocess.run):
    """What keeps one Mach-O file from Apple's notary service, [] for nothing."""
    faults = []
    archs = run(["lipo", "-archs", path], capture_output=True, text=True).stdout.split()
    if archs != ["arm64"]:
        faults.append("code for %s, not Apple silicon's alone" % (" ".join(archs) or "no processor"))
    verify = run(["codesign", "--verify", "--strict", path], capture_output=True, text=True)
    if verify.returncode:
        faults.append("signature does not verify: {}".format(" ".join(verify.stderr.split())[:200]))
    shown = run(["codesign", "-dv", "--verbose=2", path], capture_output=True, text=True).stderr
    lines = shown.splitlines()
    if "Signature=adhoc" in lines:
        faults.append("signed ad hoc")
    if not any(l.startswith("Authority=Developer ID Application: ") for l in lines):
        faults.append("no Developer ID signature")
    if f"TeamIdentifier={team}" not in lines:
        faults.append(f"not signed by team {team}")
    if not any(l.startswith("CodeDirectory ") and "(runtime)" in l for l in lines):
        faults.append("no hardened runtime")
    if not any(l.startswith("Timestamp=") for l in lines):
        faults.append("no secure timestamp")
    return faults


def check(root, team):
    found = machos(root)
    if not found:
        sys.exit("build.sh: the package holds no program (its Python?)")
    bad = []
    for path, _, _ in found:
        for fault in signature_faults(path, team):
            bad.append(f"{os.path.relpath(path, root)}: {fault}")
    if bad:
        failing = len({b.split(": ")[0] for b in bad})
        listed = "\n  ".join(bad)
        sys.exit(f"build.sh: {failing} of the package's {len(found)} Mach-O files are not ready for Apple's notary service:\n  {listed}")
    print(f"package code: all {len(found)} Mach-O files are arm64, Developer ID ({team}), hardened runtime, timestamped")


if __name__ == "__main__":
    if len(sys.argv) == 4 and sys.argv[1] == "prepare":
        prepare(sys.argv[2], sys.argv[3])
    elif len(sys.argv) == 4 and sys.argv[1] == "check":
        check(sys.argv[2], sys.argv[3])
    else:
        sys.exit("usage: package_code.py prepare <package> <work> | check <package> <team>")
