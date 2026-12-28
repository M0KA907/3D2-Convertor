# SPDX-License-Identifier: MIT
"""Offline ARM object probe. Local AIF link test with automatic cleanup."""
import argparse
from contextlib import ExitStack
import hashlib
import os
import json
from pathlib import Path
import re
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
CACHE = Path.home() / ".cache/3d2"


def engine():
    config = CACHE / "engine-path"
    return Path(config.read_text()) if config.is_file() else CACHE / "doom3do"


def devkit():
    config = CACHE / "devkit-path"
    return Path(config.read_text()) if config.is_file() else CACHE / "3do-devkit"


def local_git(base, *args):
    # Partial checkouts must fail on missing Git objects, never fetch SDK files.
    env = dict(os.environ, GIT_NO_LAZY_FETCH="1", GIT_ALLOW_PROTOCOL="")
    return subprocess.check_output(["git", "-C", base, *args], env=env)


def verify(name, pin, base=None):
    if base is None:
        base = devkit() if name == "3do-devkit" else engine()
    def git(*args):
        return local_git(base, *args)
    if git("rev-parse", "HEAD", "HEAD^{tree}").decode().split() != [pin["commit"], pin["tree"]]:
        raise SystemExit("Wrong revision: " + name)
    files = []
    for row in git("ls-tree", "-r", "HEAD").decode().splitlines():
        meta, path = row.split("\t", 1)
        if not any(path == p or path.startswith(p + "/") or (Path("/") / path).match("/" + p)
                   for p in pin["paths"]):
            continue
        file = base / path
        if file.is_symlink() or not file.is_file():
            raise SystemExit("Missing or unsafe source: " + path)
        data = file.read_bytes()
        blob = hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()
        if blob != meta.split()[2]:
            raise SystemExit("Modified source: " + path)
        files.append(file)
    return files


# Menu and intro patch targets from Olde-Skuul/doom3do source/mmain.c
# and source/threedo.c (MIT, see NOTICE).
def unlock_original_menu(data):
    """Allow all 24 original maps without changing stored progression."""
    changes = [
        (b"playermap = StartMap;", b"playermap = (StartMap >= 1 && StartMap <= 24) ? StartMap : 1;"),
        (b"playermap < MaxLevel", b"playermap < 24"),
    ]
    for before, after in changes:
        if data.count(before) != 1:
            raise ValueError("unexpected original menu source")
        data = data.replace(before, after)
    return data


def movie_intro(data):
    """Use the startup sequence found on the inspected movie-based disc."""
    command = b'RunAProgram("IdLogo IDLogo.cel");'
    branch = command + b"\n#if 1\t\t\t"
    if data.count(branch) != 1 or data.count(command) != 1:
        raise ValueError("unexpected original intro source")
    start = data.index(branch)
    end = data.index(b"\n", start+len(branch))
    return data[:start]+b'RunAProgram("IdLogo");\n#if 0'+data[end:]


def main(argv=None, binding=None, symbols=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, help="new local AIF outside the checkout with .LICENSE and .NOTICE sidecars")
    parser.add_argument("--strip-debug", action="store_true", help="exclude linker debug data from the AIF")
    parser.add_argument("--extra-objects", action="store_true",
                        help="compile scenery, Megasphere and Super Shotgun support (requires matching resources)")
    parser.add_argument("--movie-intro", action="store_true",
                        help="use IdLogo followed by Logic.cine and AdiLogo.cine")
    parser.add_argument("--all-original-levels", action="store_true",
                        help="enable levels 1 through 24 in the original 3DO Level menu")
    parser.add_argument("--capacity", type=int, help="fail before saving if AIF exceeds this byte limit")
    args = parser.parse_args(argv)
    if args.extra_objects:
        if not __package__:
            import sys
            sys.path.insert(0, str(ROOT))
        from tools.actors import extend
    output = args.output
    if output and output.resolve().is_relative_to(ROOT):
        parser.error("choose a private location outside the checkout")
    pins = json.loads((ROOT / "sources.json").read_text())
    src, kit = engine(), devkit()
    sources = verify("doom3do", pins["doom3do"], src)
    sdk = verify("3do-devkit", pins["3do-devkit"], kit)
    make = next(p for p in sources if p.name == "doom.make").read_bytes()
    units = re.findall(rb'\{objectdir\}(\w+\.[cs])\.o"', make.lower())
    compiler = kit / "bin/compiler/linux"
    flags = ["-bi", "-zps1", "-za1", "-wn", "-ff", "-fa", "-DBoolean=boolean"]
    with tempfile.TemporaryDirectory(prefix="3d2-") as tmp:
        work = Path(tmp)
        headers = {p.name: p for p in sdk + sources if p.suffix == ".h"}
        def normalize(p):
            return re.sub(rb'(?m)^(\s*#\s*include\s*)[<"]([\w.]+)[>"]',
                          lambda m: m[1] + b'"' + m[2].lower() + b'"', p.read_bytes())
        for name, p in headers.items():
            data = normalize(p)
            if args.extra_objects and name in ("states.h", "doom.h", "sounds.h"):
                data = extend(name, data)
            if binding and name == "doom.h":
                data = binding(name, data)
            if name == "string.h":
                data = data.replace(b"strcasecmp(char *s1", b"strcasecmp(const char *s1")
            if name == "displayutils.h":
                data = data.replace(b"FadeToBlack(", b"(FadeToBlack)(")
            if name == "burger.h":
                data = data.replace(b"} Rect;", b"} BurgerRect;")
            (work / name).write_bytes(data)
        objects = {}
        for unit in units:
            name = unit.decode()
            data = normalize(src/"source"/name)
            if args.extra_objects and name in ("info.c", "inter.c", "pspr.c", "data.c", "stmain.c"):
                data = extend(name, data)
            if args.all_original_levels and name == "mmain.c":
                data = unlock_original_menu(data)
            if args.movie_intro and name == "threedo.c":
                data = movie_intro(data)
            if binding:
                data = binding(name, data)
            (work / name).write_bytes(data)
            cmd = [compiler/"armcc", *flags, "-c"] if name.endswith(".c") else [compiler/"armasm", "-bi"]
            # The default compiler target emitted ARMv4 halfword loads in DrawAWeapon.
            result = subprocess.run(cmd + ["-arch", "3", "-I.", "-o", name+".o", name],
                                    cwd=work, capture_output=True)
            if result.returncode:
                errors = (result.stdout + result.stderr).decode(errors="replace").splitlines()
                print(name, next((s for s in errors if "error" in s.lower()), errors[:2]))
            else:
                data = (work / (name+".o")).read_bytes()
                objects[name] = hashlib.sha256(data).hexdigest()
        print(len(objects), "of", len(units), "objects")
        print(hashlib.sha256(json.dumps(objects, sort_keys=True).encode()).hexdigest())
        if len(objects) != 44:
            return 1
        libs = [kit/p for p in pins["3do-devkit"]["paths"] if p.startswith("lib/")]
        link_flags = ["-nodebug"] if args.strip_debug else []
        if symbols:
            link_flags.extend(["-symbols", str(symbols)])
        result = subprocess.run([compiler/"armlink", *link_flags, "-match", "0x1", "-noscanlib", "-aif", "-r", "-b", "0x00", "-o", "Doom",
                                 libs[0], *(n+".o" for n in objects), *libs[1:]], cwd=work)
        if result.returncode:
            return result.returncode
        subprocess.run([kit/"bin/tools/linux/modbin", "--stack=10000",
                        "Doom", "Doom.stack"], cwd=work, check=True)
        data = (work/"Doom.stack").read_bytes()
        print("AIF bytes", len(data), "SHA256", hashlib.sha256(data).hexdigest())
        if args.capacity is not None:
            if len(data) > args.capacity:
                raise SystemExit(f"AIF exceeds allocation by {len(data)-args.capacity} bytes")
            print("Free bytes", args.capacity-len(data))
        if output:
            # Export the executable last. Never overwrite a pre-existing file.
            exports = [(output.with_name(output.name+"."+name), (ROOT/name).read_bytes())
                       for name in ("LICENSE", "NOTICE")]
            exports.append((output, data))
            for path, _ in exports:
                if os.path.lexists(path):
                    parser.error(f"file already exists: {path}")
            # Finish every write before making any file visible at its destination.
            with ExitStack() as stack:
                staged = []
                for path, payload in exports:
                    tmpfile = stack.enter_context(tempfile.NamedTemporaryFile(dir=output.parent))
                    tmpfile.write(payload)
                    tmpfile.flush()
                    staged.append((tmpfile.name, path))
                for source, path in staged:
                    os.link(source, path)
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
