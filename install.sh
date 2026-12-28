#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
set -euo pipefail
umask 077
root=$(cd -- "$(dirname -- "$0")" && pwd -P)
exec python3 -B - "$root" "$@" <<'PY'
import argparse
import ctypes
import json
import os
from pathlib import Path
import platform
import shutil
import sys

sys.path.insert(0, sys.argv.pop(1))
from tools.probe import CACHE, ROOT, devkit, engine, verify

parser = argparse.ArgumentParser(prog="./install.sh", allow_abbrev=False,
    description="Check separately installed local dependencies and remember their paths. No downloads or sudo.",
    epilog="See NOTICE and sources.json for required tools and revisions. Use only authorized copies.")
parser.add_argument("--engine", type=Path, help="local doom3do Git checkout")
parser.add_argument("--devkit", type=Path, help="local 3do-devkit Git checkout including disc tools")
parser.add_argument("--soundfont", type=Path, help="local General MIDI SF2 (default FluidR3 GM if installed)")
args = parser.parse_args()
if os.geteuid() == 0 or platform.system() != "Linux" or platform.machine() != "x86_64":
    parser.error("Run as a regular user on x86-64 Linux.")
if sys.version_info < (3, 11) or not shutil.which("git"):
    parser.error("Install Python 3.11+ and Git first.")
if not os.access("/lib/ld-linux.so.2", os.X_OK):
    parser.error("Install the 32-bit runtime loader first.")
try:
    lib = ctypes.CDLL("libfluidsynth.so.3")
except OSError as exc:
    parser.error(f"Install FluidSynth first ({exc}).")

bank = args.soundfont
if bank is None:
    saved = CACHE / "soundfont-path"
    if saved.is_file():
        bank = Path(saved.read_text())
    else:
        bank = next((p for p in (Path("/usr/share/soundfonts/FluidR3_GM.sf2"),
                                 Path("/usr/share/sounds/sf2/FluidR3_GM.sf2")) if p.is_file()), None)
if bank is None or not bank.expanduser().is_file():
    parser.error("Supply an installed General MIDI bank with --soundfont.")
bank = bank.expanduser().resolve(strict=True)
lib.new_fluid_settings.restype = lib.new_fluid_synth.restype = ctypes.c_void_p
settings = ctypes.c_void_p(lib.new_fluid_settings())
if not settings.value:
    parser.error("Cannot initialize FluidSynth settings.")
synth = ctypes.c_void_p()
try:
    synth = ctypes.c_void_p(lib.new_fluid_synth(settings))
    if not synth.value or lib.fluid_synth_sfload(synth, bytes(bank), 1) < 0:
        parser.error("FluidSynth could not load the supplied sound bank.")
finally:
    if synth.value:
        lib.delete_fluid_synth(synth)
    lib.delete_fluid_settings(settings)

src = (args.engine or engine()).expanduser().resolve()
kit = (args.devkit or devkit()).expanduser().resolve()
pins = json.loads((ROOT / "sources.json").read_text())
for flag, base, key in (("--engine", src, "doom3do"), ("--devkit", kit, "3do-devkit")):
    if not (base / ".git").exists():
        parser.error(f"Supply the pinned local {key} Git checkout with {flag}.")
    pin = pins[key]
    verified = verify(key, dict(pin, paths=pin["paths"] + pin.get("mastering", [])), base)
    for path in verified:
        if path.name in {"armcc", "armasm", "armlink", "modbin", "3dt"} and not os.access(path, os.X_OK):
            parser.error(f"Tool is not executable: {path}")

CACHE.mkdir(parents=True, exist_ok=True)
for name, path in (("engine", src), ("devkit", kit), ("soundfont", bank)):
    (CACHE / (name + "-path")).write_text(str(path))
print('Ready. Run ./convert --wad "/path/to/DOOM2.WAD" --iso "/path/to/3DO Doom.iso"')
PY
