# SPDX-License-Identifier: MIT
"""Transcode only the supplied IWAD's MUS events to native Song files."""
import ctypes as c
import hashlib
import json
import struct

from .inputs import require, wad_directory

# Doom II MUS lump identifiers without D_, in map order.
MAPS = """RUNNIN STALKS COUNTD BETWEE DOOM THE_DA SHAWN DDTBLU IN_CIT DEAD
STLKS2 THEDA2 DOOM2 DDTBL2 RUNNI2 DEAD2 STLKS3 ROMERO SHAWN2 MESSAG
COUNT2 DDTBL3 AMPIE THEDA3 ADRIAN MESSG2 ROMER2 TENSE SHAWN3 OPENIN EVIL ULTIMA""".split()
RATE = 22050
# MUS controller numbers index MIDI CC values. Slot 0 uses program_change,
# 1–9 select bank through soft pedal, 10–14 are channel mode messages.
CONTROLS = (0,0,1,7,10,11,91,93,64,67,120,123,126,127,121)


def events(score):
    """Yield original MUS timestamps (140 Hz) and FluidSynth actions."""
    pos = ticks = 0
    velocity = [64]*16
    def take():
        nonlocal pos
        require(pos < len(score), "truncated MUS event")
        pos += 1
        return score[pos-1]

    while True:
        tag = take()
        kind, ch = (tag >> 4) & 7, tag & 15
        ch = 9 if ch == 15 else ch + (ch >= 9)
        if kind == 6:
            require(ticks > 0 and pos == len(score), "invalid MUS end")
            yield ticks, None, ()
            return
        a = take()
        if kind == 0:
            action = "noteoff", (ch,a & 127)
        elif kind == 1:
            if a & 128:
                velocity[ch] = take() & 127
            action = "noteon", (ch,a & 127,velocity[ch])
        elif kind == 2:
            action = "pitch_bend", (ch,a*64)
        elif kind == 3:
            require(10 <= a <= 14, "unknown MUS system event")
            action = "cc", (ch,CONTROLS[a],0)
        else:
            require(kind == 4 and a <= 9, "unknown MUS controller")
            b = take() & 127
            action = ("cc",(ch,CONTROLS[a],b)) if a else ("program_change",(ch,b))
        yield ticks, *action
        if tag & 128:
            delay = 0
            while True:
                value = take()
                delay = delay*128 + (value & 127)
                require(ticks+delay <= 140*900, "MUS duration limit")
                if value < 128:
                    break
            ticks += delay


def render(lib, bank, score):
    ptr = c.c_void_p
    lib.new_fluid_settings.restype = lib.new_fluid_synth.restype = ptr
    settings = ptr(lib.new_fluid_settings())
    require(settings.value, "FluidSynth settings")
    synth = ptr()
    try:
        lib.fluid_settings_setnum(settings,b"synth.sample-rate",c.c_double(RATE))
        lib.fluid_settings_setint(settings,b"synth.chorus.active",0)
        lib.fluid_settings_setint(settings,b"synth.reverb.active",0)
        synth = ptr(lib.new_fluid_synth(settings))
        require(synth.value and lib.fluid_synth_sfload(synth,bytes(bank),1) >= 0,"sound bank load")
        samples = (c.c_short * 8192)()
        pcm = bytearray()
        for tick, op, args in events(score):
            remaining = tick*RATE//140 - len(pcm)
            while remaining:
                n = min(remaining,4096)
                require(lib.fluid_synth_write_s16(synth,n,samples,0,2,samples,1,2)==0,"music conversion")
                pcm.extend(((samples[j]+samples[j+1])>>9)&255 for j in range(0,2*n,2))
                remaining -= n
            if op:
                getattr(lib,"fluid_synth_"+op)(synth,*args)
        require(any(pcm), "silent MUS conversion")
        # Signed mono PCM for the native halfmono8 instrument.
        pcm.extend(bytes(-len(pcm)%4))
        comm = struct.pack(">HIHHQ",1,len(pcm),8,16383+14,RATE<<49)
        return (b"FORM"+struct.pack(">I",46+len(pcm))+b"AIFFCOMM"+struct.pack(">I",18)+comm
                +b"SSND"+struct.pack(">III",8+len(pcm),0,0)+pcm)
    finally:
        if synth.value:
            lib.delete_fluid_synth(synth)
        lib.delete_fluid_settings(settings)


def cached_songs(build, bank_hash, version):
    """Read a trusted private preview, accepting only verified Song payloads."""
    manifest = json.loads((build/"manifest.json").read_text())
    source = manifest["music"]
    require(source["bank_sha256"]==bank_hash and source["fluidsynth"]==version,"music cache configuration")
    image = (build/"D2-preview.iso").read_bytes()
    require(hashlib.sha256(image).hexdigest()==manifest["output_sha256"],"music cache disc changed")
    result = {}
    for offset in range(0,len(image)-12,2048):
        if image[offset:offset+4]!=b"FORM" or image[offset+8:offset+12]!=b"AIFF":
            continue
        size = struct.unpack_from(">I",image,offset+4)[0]+8
        song = image[offset:offset+size]
        result[hashlib.sha256(song).hexdigest()] = song
    return {k:(item["source_sha256"],result[item["sha256"]]) for k,item in source["songs"].items()}


def stage(f, size, folder, bank, reuse=None):
    import sys
    require(sys.byteorder=="little","expected little-endian conversion host")
    lib = c.CDLL("libfluidsynth.so.3")
    lib.fluid_version_str.restype = c.c_char_p
    version = lib.fluid_version_str().decode()
    bank_hash = hashlib.sha256(bank.read_bytes()).hexdigest()
    cache = cached_songs(reuse,bank_hash,version) if reuse else {}
    dest = folder/"Music"
    dest.mkdir(mode=0o700)
    entries = wad_directory(f,size)[2]
    songs, unique = {}, {}
    total = 0
    for key in ["DM2TTL","READ_M","DM2INT",*MAPS]:
        name = "D_"+key
        offset,n = entries[name.encode()]
        require(16 <= n <= 131072,"MUS lump size")
        f.seek(offset)
        data = f.read(n)
        magic,length,start,channels,_,count = struct.unpack_from("<4s5H",data)
        require(magic==b"MUS\x1a" and 16+2*count<=start and start+length==n and channels<=15,
                "invalid MUS header "+name)
        score = data[start:]
        if score not in unique:
            number = len(unique)+1
            reused = name in cache and cache[name][0]==hashlib.sha256(data).hexdigest()
            if reused:
                song = cache[name][1]
            else:
                song = render(lib,bank,score)
            total += len(song)
            require(total <= 200_000_000,"music alone exceeds image budget")
            (dest/f"Song{number}").write_bytes(song)
            unique[score] = dict(number=number,bytes=len(song),sha256=hashlib.sha256(song).hexdigest(),
                                 reused=reused)
        songs[name] = dict(unique[score],source_sha256=hashlib.sha256(data).hexdigest())
    lookup = [0,1,2,0,3]+[songs["D_"+k]["number"] for k in MAPS]
    # Filename and hash identify the selected input, not its license or authors.
    return dict(lookup=lookup,songs=songs,song_bytes=total,fluidsynth=version,
                bank_filename=bank.name,bank_sha256=bank_hash)
