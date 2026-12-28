# SPDX-License-Identifier: MIT
"""Additional weapon hooks for the pinned 3DO player sprite system."""
import hashlib
import re
import struct

from .inputs import require
from .probe import engine

SOUNDS = ("DSDSHTGN", "DSDBOPN", "DSDBLOAD", "DSDBCLS", "DSKNTSIT", "DSKNTDTH",
          "DSSSSIT", "DSSSDTH", "DSKEENPN", "DSKEENDT")
FRAMES = ["SHT2"+c for c in "ABCDEFGHIJ"]
# Olde-Skuul/doom3do pspr.c table order (MIT, see NOTICE).
WEAPON_LISTS = ("UP", "DOWN", "READY", "START", "FLASH")
SEQUENCE = [
    ("UP","A",4,"A_Raise","UP"),
    ("DOWN","A",4,"A_Lower","DOWN"),
    ("READY","A",4,"A_WeaponReady","READY"),
    ("START","A",5,"0","FIRE"),
    ("FIRE","A",12,"D2Fire","KICK"),
    ("KICK","B",12,"0","CHECK"),
    ("CHECK","C",12,"D2Check","OPEN"),
    ("OPEN","D",12,"D2Open","EMPTY"),
    ("EMPTY","E",12,"0","LOAD"),
    ("LOAD","F",12,"D2Load","RETURN"),
    ("RETURN","G",10,"0","CLOSE"),
    ("CLOSE","H",10,"D2Close","REFIRE"),
    ("REFIRE","A",9,"A_ReFire","READY"),
    ("FLASH","I",9,"A_Light1","LIGHT"),
    ("LIGHT","J",7,"A_Light2",None),
]


def double_fire(source):
    """Adapt the supplied Olde-Skuul pspr.c pellet loop locally (MIT, see NOTICE)."""
    start = source.index(b"void A_FireShotgun(")
    fire = source[start:source.index(b"\n}", start)]
    # Keep the engine's declarations, aim, damage draw and line attack.
    # Preserve the double's ammo guard, fixed flash slot and two spread draws.
    prefix = fire[:fire.index(b"S_StartSound(")].rstrip()
    prefix = prefix.replace(b"A_FireShotgun", b"D2Fire").replace(b"int slope;", b"Fixed slope;")
    aim = fire[fire.index(b"SetPlayerSprite("):fire.index(b"i = 7;")]
    aim = aim.replace(b"player->readyweapon", b"wp_double")
    loop = fire[fire.index(b"do {"):fire.index(b"angle = mo->angle;")].rstrip()
    end = fire.index(b";", fire.index(b"while (--i)")) + 1
    hit = fire[fire.index(b"LineAttack(mo,angle,"):end]
    return (b"\n" + prefix + b"""
    if (player->ammo[am_shell] < 2) {
        CheckAmmo(player);
        return;
    }
    player->ammo[am_shell] -= 2;
    S_StartSound(&mo->x,sfx_d2fire);
    """ + aim + b"i = 20;\n    " + loop + b"""
        {
            Word left = GetRandom(255);
            angle = mo->angle + ((left-GetRandom(255)) * 524288U);
        }
        """ + hit + b"\n}\n")


ACTIONS = b"""
void D2Check(player_t *p, pspdef_t *psp) { CheckAmmo(p); }
void D2Open(player_t *p, pspdef_t *psp) { S_StartSound(&p->mo->x,sfx_d2open); }
void D2Load(player_t *p, pspdef_t *psp) { S_StartSound(&p->mo->x,sfx_d2load); }
void D2Close(player_t *p, pspdef_t *psp) { S_StartSound(&p->mo->x,sfx_d2close); }
"""


def weapon_states(base):
    result = []
    for name,frame,ticks,action,dest in SEQUENCE:
        spr = f"Spr({base+FRAMES.index('SHT2'+frame)},0)"
        if frame in "IJ":
            spr += "|FF_FULLBRIGHT"
        nxt = "D2_"+dest if dest else "S_LIGHTDONE"
        result.append(f"{{{spr},{ticks},{action},&states[{nxt}]}}")
    return result


def weapon_source(name, data, pickup):
    def sub(old, new):
        nonlocal data
        if data.count(old) != 1:
            raise ValueError("unexpected weapon source in "+name)
        data = data.replace(old,new)
    if name == "doom.h":
        sub(b"wp_chainsaw,", b"wp_chainsaw, wp_double,")
        for action in ("Fire","Check","Open","Load","Close"):
            data += f"\nextern void D2{action}(player_t *,pspdef_t *);".encode()
        data += b"\n"
    elif name == "sounds.h":
        sub(b"NUMSFX", b"sfx_d2fire,sfx_d2open,sfx_d2load,sfx_d2close,"
            b"sfx_kntsit,sfx_kntdth,sfx_sssit,sfx_ssdth,sfx_keenpn,sfx_keendt,NUMSFX")
    elif name == "pspr.c":
        for table, state in zip(("Up","Down","Ready","Attack","Flash"),WEAPON_LISTS):
            pos = data.index(f"Weapon{table}States[NUMWEAPONS]".encode())
            end = data.index(b"\n};",pos)
            data = data[:end]+f"\n,&states[D2_{state}]".encode()+data[end:]
        sub(b"Count = 1;", b"Count = (player->readyweapon == wp_double) ? 2 : 1;")
        # Insert ahead of the pinned engine's shotgun fallback, retaining its condition.
        old, = re.findall(rb"if \([^\n]*weaponowned\[wp_shotgun\][^\n]*\)(?= \{)", data)
        sub(old, b"if (player->weaponowned[wp_double] && player->ammo[am_shell]>=2) { Weapon=wp_double; } else "+old)
        data += double_fire(data) + ACTIONS
    elif name == "inter.c":
        marker = b"case rSPR_SHOTGUN:"
        sub(marker, f"""case {pickup}:
        if (!GiveWeapon(player,wp_double,(special->flags & MF_DROPPED)!=0)) return;
        player->message = "Super Shotgun";
        sound = sfx_wpnup;
        break;
    """.encode()+marker)
    elif name == "data.c":
        pos = data.index(b"WeaponAmmos[NUMWEAPONS]")
        end = data.index(b"\n};",pos)
        data = data[:end]+b"\n,am_shell"+data[end:]
    elif name == "stmain.c":
        owned = b"p->weaponowned[ind+1]"
        sub(owned, owned+b" || (ind+1 == wp_shotgun && p->weaponowned[wp_double])")
    return data


def aiff(data):
    require(len(data)>=8, "short DMX audio")
    fmt,rate,n = struct.unpack_from("<HHI",data)
    require(fmt == 3 and 8000 <= rate <= 44100 and 0 < n == len(data)-8, "invalid DMX audio")
    # AIFF uses an 80-bit extended sample rate and signed 8-bit PCM.
    power = rate.bit_length()-1
    common = struct.pack(">HIHHQ",1,n,8,16383+power,rate << (63-power))
    sound = bytes(8)+bytes(v ^ 128 for v in data[8:])
    body = b"AIFFCOMM"+struct.pack(">I",len(common))+common+b"SSND"+struct.pack(">I",len(sound))+sound
    body += bytes(len(body)%2)
    return b"FORM"+struct.pack(">I",len(body))+body


def adp4(data):
    """Encode existing DMX samples as raw Intel/DVI nibbles in AIFC."""
    aiff(data)  # Validate the same source format and rate.
    _,rate,n = struct.unpack_from("<HHI",data)
    steps = (7,8,9,10,11,12,13,14,16,17,19,21,23,25,28,31,34,37,41,45,50,55,
             60,66,73,80,88,97,107,118,130,143,157,173,190,209,230,253,279,
             307,337,371,408,449,494,544,598,658,724,796,876,963,1060,1166,
             1282,1411,1552,1707,1878,2066,2272,2499,2749,3024,3327,3660,
             4026,4428,4871,5358,5894,6484,7132,7845,8630,9493,10442,11487,
             12635,13899,15289,16818,18500,20350,22385,24623,27086,29794,32767)
    pred = index = 0
    packed = bytearray()
    for i,value in enumerate(data[8:]+b"\x80"*(-n%8)):
        diff = (value-128)*256-pred
        sign = 8 if diff<0 else 0
        diff = abs(diff)
        step = steps[index]
        delta = step>>3
        code = 0
        for bit in (4,2,1):
            if diff >= step:
                code |= bit
                diff -= step
                delta += step
            step >>= 1
        pred = max(-32768,min(32767,pred+(-delta if sign else delta)))
        index = max(0,min(88,index+(-1,-1,-1,-1,2,4,6,8)[code]))
        if i%2:
            packed[-1] |= sign|code
        else:
            packed.append((sign|code)<<4)
    power = rate.bit_length()-1
    comm = struct.pack(">HIHHQ",1,len(packed)*2,16,16383+power,rate<<(63-power))+b"ADP4\0\0"
    body = (b"AIFCFVER"+struct.pack(">II",4,0xa2805140)+b"COMM"+struct.pack(">I",len(comm))
            +comm+b"SSND"+struct.pack(">III",len(packed)+8,0,0)+packed)
    return b"FORM"+struct.pack(">I",len(body))+body


def stage_sounds(f, entries, directory, compressed=False):
    dest = directory/"Sounds"
    dest.mkdir(mode=0o700)
    report = {}
    # Keep the engine's enum numbering, including slots without an IWAD sample.
    header = (engine()/"source/sounds.h").read_bytes()
    require(hashlib.sha256(header).hexdigest() ==
            "0ac9a9aa1f3b75ff836550c21b75be6198e92fff12b45b4fc75d945216101e08",
            "expected pinned doom3do/source/sounds.h")
    slots = re.findall(r"(?m)^\s*sfx_(\w+),", header.decode("ascii"))
    require(len(slots)==65 and slots[0]=="None", "unexpected sound slots")
    slots = slots[1:]
    for num, name in enumerate(["DS"+s.upper() for s in slots]+list(SOUNDS),1):
        if name in ("DSRFLY", "DSFIRBAL"):
            continue
        require(name.encode() in entries, "missing sound "+name)
        pos,n = entries[name.encode()]
        require(n <= 1<<20, "oversized sound")
        f.seek(pos)
        audio = (adp4 if compressed else aiff)(f.read(n))
        filename = f"Sound{num:02d}.aiff"
        (dest/filename).write_bytes(audio)
        report[name] = dict(source=[pos,n],file=filename,sha256=hashlib.sha256(audio).hexdigest())
    return report
