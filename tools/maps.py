# SPDX-License-Identifier: MIT
"""Stage big-endian map records privately. Material indices need runtime binding."""
import argparse
import hashlib
import json
import re
import shutil
from pathlib import Path
import struct
import tempfile

from .inputs import inspect, require, wad_directory
from .materials import materials
from .probe import engine
from .actors import ACTORS, ENEMIES
from .cels import sprites
from .shotgun import stage_sounds

# Native resource order follows doom3do source/setup.c (MIT, see NOTICE).
# FORMATS describes the input WAD. The patched loader keeps 16-bit BLOCKMAP words.
ORDER = "THINGS LINEDEFS SIDEDEFS VERTEXES SEGS SSECTORS SECTORS NODES REJECT BLOCKMAP".split()
FORMATS = dict(THINGS="<hhHHH", LINEDEFS="<7H", SIDEDEFS="<hh8s8s8sH",
               VERTEXES="<hh", SEGS="<5Hh", SSECTORS="<2H", NODES="<12h2H",
               SECTORS="<hh8s8sHHH")


def records(data, name):
    fmt = struct.Struct(FORMATS[name])
    require(0 < len(data) <= fmt.size * 65535 and len(data) % fmt.size == 0,
            "invalid record size for " + name)
    return list(fmt.iter_unpack(data))


def array(fmt, rows):
    pack = struct.Struct(">" + fmt).pack
    return struct.pack(">I", len(rows)) + b"".join(pack(*row) for row in rows)


def blockmap(data, lines):
    require(10 <= len(data) <= 131072 and len(data) % 2 == 0, "invalid BLOCKMAP length")
    x, y, w, h = struct.unpack_from("<hhHH", data)
    end = 4 + w*h
    require(w*h and end < len(data)//2, "invalid block grid")
    words = struct.unpack("<%dH" % (len(data)//2), data)
    require(words[-1] == 65535, "unterminated block list")
    for offset in words[4:end]:
        require(end <= offset < len(words) and words[offset] == 0, "bad block offset")
    for line in words[end:]:
        require(line == 65535 or line < lines, "bad block line")
    # Keep 16-bit indices, including line zero and the distinct end marker.
    return struct.pack(">%dH"%len(words),*words)


def convert(lumps, walls, flats):
    rows = {name: records(lumps[name], name) for name in FORMATS}
    verts, lines, sides = (rows[n] for n in ("VERTEXES", "LINEDEFS", "SIDEDEFS"))
    sectors, segs, subs = (rows[n] for n in ("SECTORS", "SEGS", "SSECTORS"))
    def material(table, raw):
        name = raw.rstrip(b"\0").upper()
        require(name and b"\0" not in name and name.isascii() and len(table) < 65536,
                "invalid material reference")
        return table.setdefault(name, len(table))

    result = {"VERTEXES": b"".join(struct.pack(">ii", x << 16, y << 16) for x, y in verts)}
    output = []
    for a,b,flags,special,tag,front,back in lines:
        require(max(a,b) < len(verts), "bad linedef vertex")
        require(front < len(sides) and (back < len(sides) or (back == 65535 and not flags & 4)),
                "bad linedef side")
        require(all(-32768 <= v-u <= 32767 for u,v in zip(verts[a], verts[b])),
                "fixed-point line delta overflow")
        output.append((a,b,flags,special,tag,front,0xffffffff if back == 65535 else back))
    result["LINEDEFS"] = array("7I", output)
    output = []
    for x,y,top,bottom,mid,sector in sides:
        require(sector < len(sectors), "bad sidedef sector")
        output.append((x << 16, y << 16, material(walls, top), material(walls, bottom),
                       material(walls, mid), sector))
    result["SIDEDEFS"] = array("ii4I", output)
    output = []
    for floor,ceil,lower,upper,light,special,tag in sectors:
        sky = upper.rstrip(b"\0").upper() == b"F_SKY1"
        output.append((floor << 16, ceil << 16, material(flats,lower),
                       0xffffffff if sky else material(flats,upper), light, special, tag))
    result["SECTORS"] = array("ii5I", output)
    output = []
    for a,b,angle,line,side,offset in segs:
        require(max(a,b) < len(verts) and line < len(lines) and side < 2
                and lines[line][5+side] < len(sides), "bad seg reference")
        output.append((a,b,angle << 16,offset << 16,line,side))
    result["SEGS"] = array("IIIiII", output)
    for count,start in subs:
        require(count and start+count <= len(segs), "invalid subsector")
    result["SSECTORS"] = array("II", subs)
    output = []
    for index, node in enumerate(rows["NODES"]):
        for child in node[-2:]:
            require((child & 32767) < len(subs) if child & 32768 else child < index,
                    "invalid or forward BSP reference")
        output.append((*[v << 16 for v in node[:12]], *node[-2:]))
    result["NODES"] = array("12i2I", output)
    require(len(lumps["REJECT"])*8 >= len(sectors)**2, "short REJECT matrix")
    result["REJECT"] = lumps["REJECT"]
    result["BLOCKMAP"] = blockmap(lumps["BLOCKMAP"], len(lines))
    output = []
    for x,y,angle,kind,flags in rows["THINGS"]:
        require(angle <= 360, "unsupported thing angle")
        output.append((x << 16,y << 16,(angle % 360) * (1 << 32) // 360,kind,flags))
    result["THINGS"] = array("ii3I", output)
    return result


def verify_things(source, native):
    """Require one corresponding native record for every input, in source order."""
    original = records(source, "THINGS")
    require(len(native)==4+20*len(original) and int.from_bytes(native[:4],"big")==len(original),
            "placement count mismatch")
    decoded = struct.iter_unpack(">ii3I",memoryview(native)[4:])
    for (x,y,angle,kind,flags),(a,b,direction,actor,options) in zip(original,decoded,strict=True):
        require((x*65536,y*65536,kind,flags)==(a,b,actor,options)
                and 0 <= (angle%360)*4294967296-direction*360 < 360,
                "changed thing position, angle, type or flags")
    return len(original)


def original_types():
    source = (engine()/"source/info.c").read_bytes()
    require(hashlib.sha256(source).hexdigest() ==
            "d578f2bdf023a28cdbdfd0819392ccc77c9102fe13077ec9f8544143a5eedc05",
            "expected pinned doom3do/source/info.c")
    numbers = re.findall(rb"(?m)^(-?\d+),\s*/\* Spawn number", source)
    require(len(numbers) == 82, "unexpected original actor table")
    # source/mobj.c SpawnMapThing handles start spots before the actor table.
    return {int(n) for n in numbers if int(n) > 0} | {1,2,3,4,11}


def stage(f, size, directory, compressed=False):
    known = original_types() | set(ACTORS) | ENEMIES
    unresolved, counts = {}, {}
    _, maps, entries_by_name = wad_directory(f, size)
    walls, flats, report = {b"-": 0, b"SKY1": 1, b"SKY2": 2, b"SKY3": 3}, {}, {}
    for prefix, count in ((b"NUKAGE",3),(b"FWATER",4),(b"LAVA",4)):
        for i in range(1,count+1):
            flats[prefix+str(i).encode()] = len(flats)
    for marker, entries in maps.items():
        try:
            lumps = {}
            for name,(pos,length) in entries.items():
                require(length <= 2**21, "oversized map lump")
                f.seek(pos)
                data = f.read(length)
                require(len(data) == length, "truncated lump")
                lumps[name.decode()] = data
            converted = convert(lumps, walls, flats)
            counts[marker] = verify_things(lumps["THINGS"],converted["THINGS"])
            unresolved[marker] = sorted({kind for _,_,_,kind,flags in records(lumps["THINGS"], "THINGS")
                                         if not flags & 16 and kind not in known})
        except ValueError as exc:
            raise ValueError(f"{marker} {exc}") from exc
        folder = directory/marker
        folder.mkdir(mode=0o700)
        report[marker] = {}
        for name in ORDER:
            data = converted[name]
            with (folder/name).open("xb") as out:
                out.write(data)
            report[marker][name] = dict(source=entries[name.encode()], bytes=len(data),
                                        sha256=hashlib.sha256(data).hexdigest())
    for wall in list(walls):
        if wall.startswith((b"SW1",b"SW2")):
            for prefix in (b"SW1",b"SW2"):
                walls.setdefault(prefix+wall[3:],len(walls))
    textures = materials(f, entries_by_name, directory, walls, flats)
    return dict(format=4, maps=report, materials=textures, runtime_binding="pending",
                sprite_frames=sprites(f, entries_by_name, directory),
                sounds=stage_sounds(f, entries_by_name, directory,compressed),
                placements=counts, unknown_single_player_types=unresolved)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--wad", required=True)
    parser.add_argument("--output", type=Path, required=True, help="existing private external parent")
    args = parser.parse_args()
    parent = args.output.resolve(strict=True)
    if parent.is_relative_to(Path(__file__).resolve().parents[1]):
        parser.error("use a directory outside the checkout")
    try:
        with tempfile.TemporaryDirectory(dir=parent, prefix="3d2-maps-", delete=False) as tmp:
            folder = Path(tmp)
            try:
                result = inspect(args.wad, lambda f, size: stage(f, size, folder))
                (folder/"manifest.json").write_text(json.dumps(result, indent=2))
            except BaseException:
                shutil.rmtree(folder)
                raise
            missing = set().union(*result["unknown_single_player_types"].values())
            print(folder.name, len(result["maps"]), "maps staged,", len(missing),
                  "unresolved object types, runtime binding pending")
    except (ValueError, OSError, struct.error) as exc:
        parser.error(exc.strerror if isinstance(exc, OSError) else str(exc))
