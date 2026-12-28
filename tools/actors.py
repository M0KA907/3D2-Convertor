# SPDX-License-Identifier: MIT
"""Generate additions to the original 3DO state, object and pickup tables."""
from dataclasses import dataclass
from hashlib import sha256
from .probe import engine
from .shotgun import FRAMES, SEQUENCE, weapon_source, weapon_states

# The inspected BRGR archive has resource IDs 1..473.
FIRST_EXTRA = 474
ENEMIES = {65,67,68,69,84,72,16,88}


# Generate D2Volley locally from Olde-Skuul/doom3do, source/enemy.c.
# Copyright (c) 2014 Olde Skuul, id Software and ZeniMax Media. MIT, see NOTICE.
def volley_source():
    source = (engine() / "source/enemy.c").read_bytes()
    if sha256(source).hexdigest() != "078539a8aefa6e12f5e9ef2a4ec89db559260a1d429e6b0febc0a80250441bfa":
        raise ValueError("unexpected pinned engine source in enemy.c")
    start = source.index(b"void A_CyberAttack(")
    attack = source[start:source.index(b"\n}", start)+2]
    projectile = b"actor->InfoPtr->doomednum==67 ? MT_BRUISERSHOT : MT_PLASMA"
    return b"\nstatic " + attack.replace(b"A_CyberAttack", b"D2Volley").replace(b"MT_ROCKET", projectile) + b"\n"


HEAVY_ACTIONS = b"""
static void D2KeenDie(mobj_t *actor)
{
    mobj_t *other;
    line_t trigger = {0};
    A_Fall(actor);
    for (other=mobjhead.next; other!=&mobjhead; other=other->next) {
        if (other!=actor && other->InfoPtr==actor->InfoPtr && other->MObjHealth) return;
    }
    trigger.tag = 666;
    EV_DoDoor(&trigger,open);
}

static void D2Burst(mobj_t *gunner)
{
    Word jitter, damage;
    Fixed slope;
    angle_t yaw;
    if (!gunner->target) return;
    A_FaceTarget(gunner);
    S_StartSound(&gunner->x,sfx_shotgn);
    slope = AimLineAttack(gunner,gunner->angle,MISSILERANGE);
    jitter = GetRandom(255);
    yaw = gunner->angle + (jitter - GetRandom(255))*1048576U;
    damage = 3*(1+GetRandom(255)%5);
    LineAttack(gunner,yaw,MISSILERANGE,slope,damage);
}

static void D2ContinueBurst(mobj_t *gunner)
{
    mobj_t *victim = gunner->target;
    if (victim) A_FaceTarget(gunner);
    if (GetRandom(255)<40) return;
    if (victim && victim->MObjHealth && CheckSight(gunner,victim)) return;
    SetMObjState(gunner,gunner->InfoPtr->seestate);
}
"""


def monster(states,objects,names,kind):
    """Generate native state graphs, including references to rotated sprite groups."""
    sprite = FIRST_EXTRA+len(names)
    names.append({65:"CPOSABCDEFGHIJKLMNOPQRST",69:"BOS2ABCDEFGHIJKLMNO",
                  84:"SSWVABCDEFGHIJKLMNOPQRSTUV",72:"KEENABCDEFGHIJKLM",
                  67:"FATTABCDEFGHIJKLMNOPQRST",68:"BSPIABCDEFGHIJKLMNOP",
                  88:"BBRNAB",16:"CYBRABCDEFGHIJKLMNOP"}[kind])
    base = len(states)
    def link(index):
        return f"&states[D2_STATE_BASE+{base+index}]"

    def sequence(letters,durations,actions,repeat):
        # Convert cumulative 35 Hz boundaries to native 60 Hz ticks.
        elapsed = 0
        for i,(frame,duration) in enumerate(zip(letters,durations,strict=True)):
            ticks = ((elapsed+duration)*60+17)//35 - (elapsed*60+17)//35
            elapsed += duration
            next_state = link(len(states)+1-base)
            if i==len(letters)-1:
                next_state = link(repeat) if repeat is not None else "0"
                if repeat is None:
                    ticks = -1
            shape = f"Spr({sprite},{ord(frame.upper())-65})"
            if frame.islower():
                shape += "|FF_FULLBRIGHT"
            states.append(f"{{{shape},{ticks},{actions.get(i,'0')},{next_state}}}")

    if kind==88:
        sequence("A",[1],{},None)
        sequence("B",[1],{0:"A_Fall"},None)
        objects.append(f"{{{link(0)},0,0,0,0,{link(1)},0,"
                       "16*FRACUNIT,16*FRACUNIT,88,250,0,10000000,"
                       "MF_SOLID|MF_SHOOTABLE,0,0,0,0,0,0,0,0}")
        return
    if kind==72:
        sequence("A",[1],{},None)
        sequence("ABCDEFGHIJKL",[6]*12,{2:"A_Scream",10:"D2KeenDie"},None)
        sequence("MM",[4,8],{1:"A_Pain"},0)
        objects.append(f"{{{link(0)},0,{link(13)},0,0,{link(1)},0,"
                       "16*FRACUNIT,72*FRACUNIT,72,100,256,10000000,"
                       "MF_SOLID|MF_SHOOTABLE|MF_COUNTKILL|MF_SPAWNCEILING|MF_NOGRAVITY,"
                       "0,8,0,0,0,sfx_keenpn,sfx_keendt,0}")
        return
    sequence("AB",[10]*2,{0:"A_Look",1:"A_Look"},0)
    walk = dict.fromkeys(range(8),"A_Chase")
    if kind==16:
        walk.update({0:"A_Hoof",6:"A_Metal"})
    sequence("AABBCCDD",[3]*8,walk,2)
    if kind==16:
        sequence("EFEFEF",[6,12,12,12,12,12],
                 {i:"A_CyberAttack" if i%2 else "A_FaceTarget" for i in range(6)},2)
        sequence("G",[10],{0:"A_Pain"},2)
        sequence("HIJKLMNOPP",[10]*8+[30,1],{1:"A_Scream",5:"A_Fall"},None)
        objects.append(f"{{{link(0)},{link(2)},{link(16)},0,{link(10)},{link(17)},0,"
                       "40*FRACUNIT,110*FRACUNIT,16,4000,20,1000,MF_SOLID|MF_SHOOTABLE|MF_COUNTKILL,"
                       "16,8,0,sfx_cybsit,0,sfx_dmpain,sfx_cybdth,sfx_dmact}")
        return
    if kind in (67,68):
        heavy = kind==67
        sequence("EfGfGf" if heavy else "EeEeEe",[10]+[5]*5,
                 {0:"A_FaceTarget",1:"D2Volley",3:"D2Volley",5:"D2Volley"},2)
        sequence("J" if heavy else "G",[4],{0:"A_Pain"},2)
        death = "KLMNOPQRST" if heavy else "HIJKLMNOP"
        sequence(death,[6]*len(death),{1:"A_Scream",3:"A_Fall"},None)
        radius,height,hp,speed = (48,64,600,8) if heavy else (64,64,500,12)
        objects.append(f"{{{link(0)},{link(2)},{link(16)},0,{link(10)},{link(17)},0,"
                       f"{radius}*FRACUNIT,{height}*FRACUNIT,{kind},{hp},80,1000,"
                       f"MF_SOLID|MF_SHOOTABLE|MF_COUNTKILL,{speed},8,0,"
                       "sfx_brssit,0,sfx_dmpain,sfx_brsdth,sfx_dmact}")
        return
    if kind==69:
        sequence("EFG",[8]*3,{0:"A_FaceTarget",1:"A_FaceTarget",2:"A_BruisAttack"},2)
        sequence("HH",[2]*2,{1:"A_Pain"},2)
        sequence("IJKLMNO",[8]*7,{1:"A_Scream",3:"A_Fall"},None)
        objects.append(f"{{{link(0)},{link(2)},{link(13)},{link(10)},{link(10)},{link(15)},0,"
                       "24*FRACUNIT,64*FRACUNIT,69,500,50,1000,MF_SOLID|MF_SHOOTABLE|MF_COUNTKILL,"
                       "8,8,0,sfx_kntsit,0,sfx_dmpain,sfx_kntdth,sfx_dmact}")
        return
    if kind==84:
        sequence("EFgFgF",[10,10,4,6,4,1],
                 {0:"A_FaceTarget",1:"A_FaceTarget",2:"D2Burst",3:"A_FaceTarget",
                  4:"D2Burst",5:"D2ContinueBurst"},12)
        sequence("HH",[3]*2,{1:"A_Pain"},2)
        sequence("IJKLM",[5]*5,{1:"A_Scream",2:"A_Fall"},None)
        sequence("NOPQRSTUV",[5]*9,{1:"A_XScream",2:"A_Fall"},None)
        objects.append(f"{{{link(0)},{link(2)},{link(16)},0,{link(10)},{link(18)},{link(23)},"
                       "20*FRACUNIT,56*FRACUNIT,84,50,170,100,MF_SOLID|MF_SHOOTABLE|MF_COUNTKILL,"
                       "8,8,0,sfx_sssit,0,sfx_popain,sfx_ssdth,sfx_posact}")
        return
    sequence("EfeF",[10,4,4,1],{0:"A_FaceTarget",1:"D2Burst",2:"D2Burst",3:"D2ContinueBurst"},11)
    sequence("GG",[3]*2,{1:"A_Pain"},2)
    sequence("HIJKLMN",[5]*7,{1:"A_Scream",2:"A_Fall"},None)
    sequence("OPQRST",[5]*6,{1:"A_XScream",2:"A_Fall"},None)
    objects.append(f"{{{link(0)},{link(2)},{link(14)},0,{link(10)},{link(16)},{link(23)},"
                   "20*FRACUNIT,56*FRACUNIT,65,70,170,100,MF_SOLID|MF_SHOOTABLE|MF_COUNTKILL,"
                   "8,8,0,sfx_posit2,0,sfx_popain,sfx_podth2,sfx_posact}")


@dataclass(frozen=True)
class Actor:
    sprite: str
    radius: int = 16
    height: int = 16
    flags: str = "MF_SOLID"
    frames: str = "A"
    # Durations are native 60 Hz ticks. Empty means a stationary object.
    ticks: tuple = ()
    bright: bool = False


HANG = "MF_SPAWNCEILING|MF_NOGRAVITY"
BLOCK = "MF_SOLID|" + HANG
ACTORS = {
    15: Actor("PLAY",20,16,"0","N"),
    26: Actor("POL6", frames="AB", ticks=(10,14)),
    29: Actor("POL3", frames="AB", ticks=(10,10), bright=True),
    30: Actor("COL1"),
    32: Actor("COL3"),
    36: Actor("COL5", frames="AB", ticks=(24,24)),
    37: Actor("COL6"),
    41: Actor("CEYE", frames="ABCB", ticks=(10,10,10,10), bright=True),
    49: Actor("GOR1",16,68,BLOCK,"ABCB",(17,26,14,10)),
    50: Actor("GOR2",16,84,BLOCK),
    51: Actor("GOR3",16,84,BLOCK),
    52: Actor("GOR4",16,68,BLOCK),
    54: Actor("TRE2",32),
    59: Actor("GOR2",20,84,HANG),
    60: Actor("GOR4",20,68,HANG),
    61: Actor("GOR3",20,52,HANG),
    63: Actor("GOR1",20,68,HANG,"ABCB",(17,26,14,10)),
    82: Actor("SGN2",20,16,"MF_SPECIAL"),
    83: Actor("MEGA",20,16,"MF_SPECIAL|MF_COUNTITEM","ABCD",(10,10,10,10),True),
}
for number, prefix in zip((44,45,46,85,86), ("TBLU","TGRN","TRED","TLMP","TLP2")):
    ACTORS[number] = Actor(prefix, frames="ABCD", ticks=(7,7,7,7), bright=True)
for index in range(6):
    ACTORS[73+index] = Actor(f"HDB{index+1}",16,88 if index < 2 else 64,BLOCK)
for index, prefix in enumerate(("POB1","POB2","BRS1")):
    ACTORS[79+index] = Actor(prefix,20,16,"MF_NOBLOCKMAP")


def expanded_tables():
    states, objects, names = [], [], []
    for number, actor in sorted(ACTORS.items()):
        start = len(states)
        for frame in sorted(set(actor.frames)):
            if actor.sprite+frame not in names:
                names.append(actor.sprite+frame)
        for i, letter in enumerate(actor.frames):
            offset = names.index(actor.sprite+letter)
            sprite = f"Spr({FIRST_EXTRA + offset},0)"
            if actor.bright:
                sprite += "|FF_FULLBRIGHT"
            duration = actor.ticks[i] if actor.ticks else -1
            nxt = (i+1) % len(actor.frames)
            link = f"&states[D2_STATE_BASE+{start+nxt}]" if actor.ticks else "0"
            states.append(f"{{{sprite},{duration},0,{link}}}")
        objects.append(f"{{&states[D2_STATE_BASE+{start}],0,0,0,0,0,0,"
                       f"{actor.radius}*FRACUNIT,{actor.height}*FRACUNIT,{number},"
                       f"1000,0,100,{actor.flags},0,8,0,0,0,0,0,0}}")
    for kind in sorted(ENEMIES):
        monster(states,objects,names,kind)
    states.extend(weapon_states(FIRST_EXTRA+len(names)))
    return names+FRAMES, states, objects


def extend(name, data):
    names, states, objects = expanded_tables()
    def replace(before, after):
        nonlocal data
        if data.count(before) != 1:
            raise ValueError("unexpected pinned engine structure in " + name)
        data = data.replace(before, after)
    if name == "states.h":
        extra = ",".join("D2_"+s[0] for s in SEQUENCE)
        replace(b"NUMSTATES", f"D2_STATE_BASE, D2_SSG_OFFSET=D2_STATE_BASE+{len(states)-len(SEQUENCE)-1},{extra},NUMSTATES".encode())
        replace(b"NUMMOBJTYPES", f"D2_OBJECT_BASE, NUMMOBJTYPES=D2_OBJECT_BASE+{len(objects)}".encode())
    elif name == "info.c":
        replace(b"state_t\tstates[NUMSTATES]",volley_source()+HEAVY_ACTIONS+b"state_t\tstates[NUMSTATES]")
        for anchor, items in ((b"states[NUMSTATES] = {", states),
                              (b"mobjinfo[NUMMOBJTYPES] = {", objects)):
            if data.count(anchor) != 1:
                raise ValueError("unexpected actor table")
            end = data.index(b"\n};", data.index(anchor))
            data = data[:end] + b"\n," + ",\n".join(items).encode() + data[end:]
    elif name == "inter.c":
        drop = b"if (InfoPtr == &mobjinfo[MT_POSSESSED]) {"
        replace(drop,b"if (InfoPtr->doomednum==65) { InfoPtr = &mobjinfo[MT_CHAINGUN]; } else "
                b"if (InfoPtr->doomednum==84 || InfoPtr == &mobjinfo[MT_POSSESSED]) {")
        replace(b"GiveWeapon(player,wp_chaingun,FALSE)",
                b"GiveWeapon(player,wp_chaingun,(special->flags&MF_DROPPED) ? TRUE : FALSE)")
        marker = b"case rSPR_SOULSPHERE:"
        case = f"""case {FIRST_EXTRA + names.index("MEGAA")}:
    case {FIRST_EXTRA + names.index("MEGAB")}:
    case {FIRST_EXTRA + names.index("MEGAC")}:
    case {FIRST_EXTRA + names.index("MEGAD")}:
        player->health = 200;
        toucher->MObjHealth = 200;
        player->armortype = 2;
        player->armorpoints = 200;
        player->message = "Megasphere";
        break;
    """
        replace(marker, case.encode()+marker)
    return weapon_source(name, data, FIRST_EXTRA+names.index("SGN2A"))
