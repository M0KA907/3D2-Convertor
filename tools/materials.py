# SPDX-License-Identifier: MIT
"""Local wall and flat staging for the original 3DO draw routines."""
from collections import Counter
import hashlib
import struct

from .inputs import require
from .cels import picture


def palette_pixels(pixels, palette, limit):
    """Deterministic weighted median cuts in 5-bit RGB."""
    counts = Counter(pixels)
    groups = [sorted(counts)]
    while len(groups) < limit:
        choices = []
        for i, group in enumerate(groups):
            if len(group) < 2:
                continue
            for axis in range(3):
                values = [palette[v][axis] for v in group]
                choices.append((max(values)-min(values), len(group), i, axis))
        if not choices:
            break
        _, _, i, axis = max(choices)
        group = sorted(groups.pop(i), key=lambda v: palette[v][axis])
        half = sum(counts[v] for v in group)
        for j, v in enumerate(group[:-1], 1):
            half -= 2*counts[v]
            if half <= 0:
                break
        groups.extend((group[:j], group[j:]))
    table = bytearray(2*limit)
    trans = bytearray(256)
    for i, group in enumerate(groups):
        total = sum(counts[v] for v in group)
        r,g,b = [(sum(counts[v]*palette[v][a] for v in group)+total//2)//total
                 for a in range(3)]
        struct.pack_into(">H", table, i*2, (r<<10)|(g<<5)|b)
        for v in group:
            trans[v] = i
    return bytes(table), bytes(pixels).translate(trans)


def paint(target, mask, width, height, patch, x, y, budget):
    require(len(patch) >= 8, "short picture")
    w,h = struct.unpack_from("<HH", patch)
    require(0 < w <= 1024 and 0 < h <= 254 and 8+w*4 <= len(patch), "bad patch dimensions")
    budget[0] -= w*h
    require(budget[0] >= 0, "picture work limit")
    for col in range(w):
        p, = struct.unpack_from("<I", patch, 8+4*col)
        require(8+4*w <= p < len(patch), "invalid patch offset")
        last = 0
        while True:
            require(p < len(patch), "unterminated patch")
            top = patch[p]
            if top == 255:
                break
            require(p+4 <= len(patch), "short post")
            length = patch[p+1]
            require(length and last <= top and top+length <= h and p+4+length <= len(patch),
                    "bad picture post")
            last = top + length
            lo, hi = max(0, -y-top), min(length, height-y-top)
            if 0 <= x+col < width and lo < hi:
                start = (x+col)*height + y+top+lo
                target[start:start+hi-lo] = patch[p+3+lo:p+3+hi]
                mask[start:start+hi-lo] = b"\1"*(hi-lo)
            p += length + 4


def materials(f, entries, directory, walls, flats):
    remaining = 128 << 20
    def read(name):
        nonlocal remaining
        require(name in entries, "missing material or patch")
        pos, length = entries[name]
        remaining -= length
        require(0 < length <= 2**21 and remaining >= 0, "material read limit")
        f.seek(pos)
        data = f.read(length)
        require(len(data) == length, "short material")
        return data

    colors = read(b"PLAYPAL")
    require(len(colors) >= 768, "short palette")
    palette = [tuple(v >> 3 for v in row) for row in struct.iter_unpack("BBB", colors[:768])]
    names = read(b"PNAMES")
    count, = struct.unpack_from("<I", names)
    require(0 < count <= 65535 and len(names) == 4+8*count, "bad PNAMES")
    patches = [v.rstrip(b"\0").upper() for v, in struct.iter_unpack("8s", names[4:])]
    textures = read(b"TEXTURE1")
    count, = struct.unpack_from("<I", textures)
    require(0 < count <= 4096 and 4+4*count <= len(textures), "bad TEXTURE1")
    definitions = {}
    for i in range(count):
        off, = struct.unpack_from("<I", textures, 4+4*i)
        require(4+4*count <= off <= len(textures)-22, "bad texture position")
        name, _, w, h, _, n = struct.unpack_from("<8sIHHIH", textures, off)
        require(0 < n <= 512 and off+22+10*n <= len(textures), "bad texture patch count")
        definitions.setdefault(name.rstrip(b"\0").upper(), (w,h,off+22,n))
    budget = [64 << 20]
    report = {}
    for kind, ids in (("wall",walls), ("flat",flats)):
        path = directory/kind
        path.mkdir(mode=0o700)
        report[kind] = {}
        for name, index in ids.items():
            if kind == "wall" and name == b"-":
                continue
            # PLUT offsets match doom3do blitasm.s and threedo.c (see NOTICE).
            if kind == "flat":
                pixels = read(name)
                require(len(pixels) == 4096, "nonstandard flat")
                table, coded = palette_pixels(pixels,palette,32)
                data = table + coded
                w,h,holes = 64,64,0
            else:
                require(name in definitions, "missing texture")
                w,h,start,n = definitions[name]
                require(0 < w <= 512 and w & (w-1) == 0 and 0 < h <= 128 and h%2 == 0,
                        "unsupported wall dimensions")
                pixels = bytearray(w*h)
                mask = bytearray(w*h)
                for i in range(n):
                    x,y,p,_,_ = struct.unpack_from("<hhHHH", textures, start+10*i)
                    require(p < len(patches), "invalid PNAMES index")
                    paint(pixels,mask,w,h,read(patches[p]),x,y,budget)
                holes = mask.count(0)
                if holes:
                    (path/f"{index}.mask").write_bytes(mask)
                    masked = picture(w,h,0,0,pixels,mask,palette)
                    (path/f"{index}.cel").write_bytes(masked)
                table, coded = palette_pixels(pixels,palette,16)
                packed = bytes((a<<4)|b for a,b in zip(coded[::2],coded[1::2]))
                data = table + packed + (packed[-(h//2):]*160)[:160]
            (path/str(index)).write_bytes(data)
            item = dict(index=index,width=w,height=h,masked_pixels=holes,
                        sha256=hashlib.sha256(data).hexdigest())
            if holes:
                item["mask_sha256"] = hashlib.sha256(mask).hexdigest()
                item["cel_sha256"] = hashlib.sha256(masked).hexdigest()
            report[kind][name.decode()] = item
    return report
