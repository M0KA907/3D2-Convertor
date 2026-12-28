# SPDX-License-Identifier: MIT
"""Read-only structural inspection. Output is local provenance, never game data."""
import argparse
import hashlib
import json
import os
import stat
import struct

MAP = b"THINGS LINEDEFS SIDEDEFS VERTEXES SEGS SSECTORS NODES SECTORS REJECT BLOCKMAP".split()


def require(condition, message):
    if not condition:
        raise ValueError(message)


def wad_directory(f, size):
    magic, count, offset = struct.unpack("<4sii", f.read(12))
    require(magic == b"IWAD" and 0 < count <= 100000, "invalid IWAD header")
    require(12 <= offset <= size - 16 * count, "invalid directory bounds")
    f.seek(offset)
    names, locations = [], []
    for _ in range(count):
        pos, length, name = struct.unpack("<ii8s", f.read(16))
        require(0 <= pos <= size and 0 <= length <= size-pos, "invalid lump bounds")
        names.append(name.rstrip(b"\0"))
        locations.append((pos, length))
    maps = {}
    for i in range(1, 33):
        marker = b"MAP%02d" % i
        require(names.count(marker) == 1, "missing or duplicate map")
        start = names.index(marker) + 1
        require(names[start:start+10] == MAP, "unexpected map directory")
        maps[marker.decode()] = dict(zip(MAP, locations[start:start+10]))
    return count, maps, dict(zip(names, locations))


def wad(f, size):
    count, maps, _ = wad_directory(f, size)
    return dict(lumps=count, maps=len(maps))


def root_directory(data, count):
    nxt, prev, _, end, off = struct.unpack_from(">iiIII", data)
    require(nxt == prev == -1 and 20 <= off < end <= len(data), "unsupported root layout")
    entries = {}
    while off < end:
        require(off + 72 <= end, "truncated root record")
        flags, _, _, block, length, span, _, _, raw, last = struct.unpack_from(">8I32sI", data, off)
        name = raw.split(b"\0", 1)[0].lower()
        require(name and name not in entries, "duplicate or empty root name")
        require(block == 2048 and 0 < span <= count and length <= block*span, "invalid extent")
        require(last < 8 and off + 72 + 4*last <= end, "invalid replica list")
        for start in struct.unpack_from(f">{last+1}I", data, off+68):
            require(start <= count-span, "extent outside volume")
        entries[name] = (length, span, flags & 15)
        off += 72 + 4*last
        require(bool(flags & 0x80000000) == (off == end), "wrong end marker")
    for name in (b"launchme", b"rezfile", b"appstartup"):
        require(name in entries and entries[name][0] and entries[name][2] == 2, "missing Doom file")
    for name in (b"system", b"sounds", b"music"):
        require(name in entries and entries[name][2] == 7, "missing Doom directory")
    length, span, _ = entries[b"launchme"]
    return dict(root_entries=len(entries), launch_bytes=length, launch_capacity=span*2048)


def iso(f, size):
    label = f.read(132)
    require(size % 2048 == 0 and label.startswith(b"\x01ZZZZZ\x01"), "expected cooked Opera ISO")
    block, count, _, span, root_block, last, *roots = struct.unpack_from(">14I", label, 76)
    require(block == root_block == 2048 and 0 < count <= size // block, "invalid volume")
    require(last < 8 and span == 1, "expected single-block root")
    first = None
    for root in roots[:last+1]:
        require(0 < root <= count-span, "root outside volume")
        f.seek(root*block)
        data = f.read(block)
        require(first is None or first == data, "root copies differ")
        first = data
    return dict(root_directory(first, count), volume_blocks=count, root_copies=last+1,
                trailing_blocks=size//block-count)


def inspect(path, check):
    # Traverse one component at a time so O_NOFOLLOW also protects parents.
    parts = os.path.abspath(path).split("/")[1:]
    directory = os.open("/", os.O_DIRECTORY)
    try:
        for part in parts[:-1]:
            child = os.open(part, os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=directory)
            os.close(directory)
            directory = child
        fd = os.open(parts[-1], os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW, dir_fd=directory)
    finally:
        os.close(directory)
    with os.fdopen(fd, "rb") as f:
        before = os.fstat(fd)
        require(stat.S_ISREG(before.st_mode) and before.st_size <= 2**30, "expected regular file up to 1 GiB")
        report = check(f, before.st_size)
        f.seek(0)
        digest = hashlib.file_digest(f, "sha256").hexdigest()
        after = os.fstat(fd)
        require((before.st_size, before.st_ctime_ns) == (after.st_size, after.st_ctime_ns), "input changed")
        return dict(report, sha256=digest, bytes=before.st_size, revision="unverified")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--wad", required=True)
    parser.add_argument("--iso", required=True)
    args = parser.parse_args()
    try:
        print(json.dumps(dict(schema=1, wad=inspect(args.wad, wad), iso=inspect(args.iso, iso)), indent=2))
    except OSError as exc:
        parser.error(exc.strerror)
    except struct.error:
        parser.error("truncated input")
    except ValueError as exc:
        parser.error(str(exc))
