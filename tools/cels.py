# SPDX-License-Identifier: MIT
"""Packed, sideways 6-bit coded CELs for the native sprite path."""
import hashlib
import struct

from .actors import FIRST_EXTRA, expanded_tables
from .inputs import require


def logo_screen(cel):
    """Decode the inspected 16-bit 3DO logo into a 320x240 LRFORM screen."""
    require(len(cel)>=88 and struct.unpack_from(">4sI",cel)==(b"CCB ",80)
            and struct.unpack_from(">4sI",cel,80)==(b"PDAT",len(cel)-80)
            and struct.unpack_from(">II",cel,72)==(320,240)
            and struct.unpack_from(">I",cel,12)[0]&0x200
            and struct.unpack_from(">I",cel,64)[0]&23==22,"unexpected logo CEL")
    screen = bytearray(320*240*2)
    start = 88
    for y in range(240):
        require(start+2<=len(cel),"missing logo row")
        end = start+4*(2+int.from_bytes(cel[start:start+2],"big"))
        require(end<=len(cel),"overlong logo row")
        p,x = start+2,0
        while p<end and x<320:
            op,count = cel[p]>>6,1+(cel[p]&63)
            p += 1
            if not op:
                break
            require(x+count<=320,"logo run overflow")
            length = (0,2*count,0,2)[op]
            require(p+length<=end,"short logo run")
            if op!=2:
                for i in range(count):
                    src = p+2*i if op==1 else p
                    dest = ((y//2)*320+x+i)*4+(y%2)*2
                    screen[dest:dest+2] = cel[src:src+2]
            p += length
            x += count
        start = end
    require(start==len(cel),"unexpected trailing CEL data")
    return screen


def line(codes, mask):
    """One packed row, with a byte offset measured in words minus two."""
    require(len(codes) == len(mask) and 0 < len(codes) <= 1024, "invalid CEL row")
    value = bits = start = 0
    while start < len(codes):
        visible = mask[start]
        end = start+1
        while end < min(start+64,len(codes)) and mask[end] == visible:
            end += 1
        packet = (0x40 if visible else 0x80) | (end-start-1)
        value = (value << 8) | packet
        bits += 8
        if visible:
            for code in codes[start:end]:
                require(0 < code < 32, "invalid CEL palette index")
                value = (value << 6) | code
                bits += 6
        start = end
    # Leave a complete EOL byte, then round up to a minimum of two words.
    words = max(2, (bits+16+31)//32)
    require(words <= 257, "oversized CEL row")
    packed = value << (words*32-8-bits)
    return bytes([words-2]) + packed.to_bytes(words*4-1, "big")


def picture(w,h,left,top,pixels,mask,palette):
    from .materials import palette_pixels
    require(0 < w <= 256 and 0 < h <= 256 and len(pixels) == len(mask) == w*h,
            "invalid CEL size")
    opaque = bytes(p for p,m in zip(pixels,mask) if m)
    require(opaque, "empty CEL")
    table, coded = palette_pixels(opaque,palette,31)
    # Zero is reserved. Keep opaque black distinguishable from transparency.
    colors = struct.unpack(">31H",table)
    plut = struct.pack(">32H",0,*(color or 1 for color in colors))
    visible = iter(coded)
    indices = bytes(next(visible)+1 if m else 0 for m in mask)
    rows = [line(indices[i:i+h],mask[i:i+h]) for i in range(0,w*h,h)]
    pre0 = ((w-1)<<6) | 4
    pre1 = ((max(2,(h*6+31)//32)-2)<<24) | 0x1000 | (h-1)
    # Relative pointers from the next word. PLUT starts at 64, rows at 128.
    header = struct.pack(">hh15I",left,top,0x47e64210,0,112,44,0,0,
                         1<<20,0,0,1<<16,0,0,0x1f001f00,pre0,pre1)
    return header + plut + b"".join(rows)


# Match doom3do doomrez.h resource IDs and info.c frame slots (MIT, see NOTICE).
# The WAD labels below map to those slots, including split bodies and repeated frames.
GROUPS = """
PUNGABCD PISGABC+PISFA SHTGABCD+SHTFAB CHGGAB+CHGFAB MISGAB+MISFABCD
PLSGAB+PLSFAB BFGGAB+BFGFAB SAWGABCD
POSSABCDEFGHIJKMNOPQRST POSSLU SPOSABCDEFGHIJKLMNOPQRSTU
TROOABCDEFGHIJKLMNOPQRSTU+BAL1ABCDE SARGABCDEFGHIJKLMN HEADABCDEF HEADGHIJK HEADL
BAL2ABCDE SKULABCDEFGHIJK BOSSABCD BOSSEFGH BOSSIJKLMN BOSSO BAL7ABCDE
PLAYABCDEFGHIJKLMNPQRSSUV PLAYNW BAR1AB+BEXPABCDE IFOGABCDE FCANABC POL5A CANDA
CBRAA SHOTA MGUNA LAUNA CSAWA CLIPA SHELA ROCKA STIMA MEDIA ARM1AB ARM2AB
COLUA BPAKA BROKA AMMOA SBOXA ELECA BKEYAB YKEYAB RKEYAB SUITA PVISAB PMAPAB
PINSAB BON1ABCD SOULABCD BON2ABCD POL1A POL2A POL4A COL2A COL4A FSKUABC
TRE1A SMITA SMT2A BSKUAB RSKUAB YSKUAB PLASA BFUGA CELLA PSTRA CELPA GOR5A
SMRTABCD SMBTABCD SMGTABCD PINVABCD TFOGABCDEFGHIJ BFS1AB BFE1ABCDEF BFE2ABCD
PLSSAB PLSEABCDE MISLABCD BLUDABC PUFFABCD
""".split()


def group(frames, lookup, encode):
    # phase1.c uses offsets relative to the containing frame or rotation table.
    data = bytearray(4*len(frames))
    for i, frame in enumerate(frames):
        start = len(data)
        rotate = frame+"0" not in lookup
        struct.pack_into(">I",data,4*i,start | (0x40000000 if rotate else 0))
        if not rotate:
            data.extend(encode(lookup[frame+"0"][0]))
            continue
        data.extend(bytes(32))
        offsets = {}
        for j in range(8):
            key = frame+str(j+1)
            require(key in lookup, "missing rotation "+key)
            name, flip = lookup[key]
            if name not in offsets:
                offsets[name] = len(data)-start
                data.extend(encode(name))
            struct.pack_into(">I",data,start+4*j,offsets[name] | (flip<<31))
    return bytes(data)


def sprites(f, entries, directory):
    from .materials import paint
    folder = directory/"sprites"
    folder.mkdir(mode=0o700)
    pos,n = entries[b"PLAYPAL"]
    require(n >= 768, "missing PLAYPAL")
    f.seek(pos)
    palette = [tuple(c>>3 for c in rgb) for rgb in struct.iter_unpack("BBB",f.read(768))]
    result = {}
    lookup = {}
    for key in entries:
        if len(key) in (6,8) and key.isascii() and key[5:6].isdigit():
            lookup[key[:6].decode()] = key,0
            if len(key)==8:
                lookup[(key[:4]+key[6:]).decode()] = key,1

    def encode(key):
        pos,n = entries[key]
        require(8 <= n <= 1<<20, "invalid sprite lump")
        f.seek(pos)
        patch = f.read(n)
        w,h,left,top = struct.unpack_from("<HHhh",patch)
        require(0 < w <= 256 and 0 < h <= 254, "invalid sprite dimensions")
        pixels,mask = bytearray(w*h),bytearray(w*h)
        paint(pixels,mask,w,h,patch,0,0,[w*h])
        if rid < 393 or key.startswith(b"SHT2"):
            # Weapon CCBs are drawn horizontally, unlike world sprites.
            pixels,mask = (bytes(buf[x*h+y] for y in range(h) for x in range(w))
                           for buf in (pixels,mask))
            w,h,left,top = h,w,-left,-top
        sources[key.decode()] = [pos,n]
        return picture(w,h,left,top,pixels,mask,palette)

    require(len(GROUPS)==FIRST_EXTRA-385,"invalid sprite group count")
    for rid, spec in enumerate(GROUPS+expanded_tables()[0],385):
        sources = {}
        frames = [part[:4]+letter for part in spec.split("+") for letter in part[4:]]
        data = group(frames,lookup,encode)
        (folder/str(rid)).write_bytes(data)
        result[spec] = dict(resource=rid, source=sources, bytes=len(data),
                                  sha256=hashlib.sha256(data).hexdigest())
    return result
