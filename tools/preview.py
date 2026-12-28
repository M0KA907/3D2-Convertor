# SPDX-License-Identifier: MIT
"""Private native integration experiment for the inspected US layout."""
import argparse
import hashlib
import subprocess
import json
import os
from pathlib import Path
import struct
import tempfile

from . import maps, music, probe
from .cels import logo_screen
from .inputs import inspect, iso, require

BLOCK = 2048
# Doom II level names in MAP01–MAP32 order for menus and intermissions.
TITLES = {1:"Entryway",2:"Underhalls",3:"The Gantlet",4:"The Focus",5:"The Waste Tunnels",
          6:"The Crusher",7:"Dead Simple",8:"Tricks and Traps",9:"The Pit",10:"Refueling Base",
          11:"Circle of Death",12:"The Factory",13:"Downtown",14:"The Inmost Dens",
          15:"Industrial Zone",16:"Suburbs",17:"Tenements",18:"The Courtyard",19:"The Citadel",
          20:"Gotcha",21:"Nirvana",22:"The Catacombs",23:"Barrels of Fun",24:"The Chasm",
          25:"Bloodfalls",26:"The Abandoned Mines",27:"Monster Condo",28:"The Spirit World",
          29:"The Living End",30:"Icon of Sin",31:"Wolfenstein",32:"Grosse"}
LEVELS = tuple(f"MAP{i:02d}" for i in TITLES)


def split_group(data, target=32768):
    """Keep each frame's rotations together and preserve its table index."""
    header = struct.unpack_from(">I",data)[0] & 0x3fffffff
    require(0 < header <= 1024 and header%4==0 and header<len(data),"sprite table")
    count = header//4
    offsets = struct.unpack_from(">%dI"%count,data)
    starts = [offset & 0x3fffffff for offset in offsets]+[len(data)]
    require(all(a<b and not b%4 for a,b in zip(starts,starts[1:])),"sprite offsets")
    first = 0
    while first<count:
        end = first+1
        while end<count and header+starts[end+1]-starts[first]<=target:
            end += 1
        bank = bytearray(header)
        for i in range(first,end):
            struct.pack_into(">I",bank,4*i,offsets[i]-starts[first]+header)
        bank.extend(data[starts[first]:starts[end]])
        yield first,end,bytes(bank)
        first = end


def sprite_banks(folder, groups):
    extra = 385+len(groups)
    banks = []
    cases = []
    for item in groups.values():
        rid = item["resource"]
        data = (folder/"sprites"/str(rid)).read_bytes()
        require(hashlib.sha256(data).hexdigest()==item["sha256"],"changed sprite group")
        ids = []
        for first,end,chunk in split_group(data):
            number = rid if not first else extra
            if first:
                require(rid>=393,"weapon frame group split")
                extra += 1
            banks.append((number,chunk))
            ids.extend([str(number)]*(end-first))
        if first:
            cases.append("case %d: { static const Word ids[]={%s}; return ids[frame & FF_FRAMEMASK]; }" %
                         (rid,",".join(ids)))
    return sorted(banks),"\n".join(cases).encode()


# Patch targets and C adaptations refer to Olde-Skuul/doom3do
# (MIT, see NOTICE and the revision in sources.json).
def runtime(walls, diagnostics=False, lookup=None, compressed=False, cases=b"", exercise=None):
    numbers = b",".join(str(i).encode() for i in TITLES)
    names = b",".join(b'(Byte *)"'+TITLES.get(i,"").encode()+b'"' for i in range(1,33))
    pairs = []
    for name, wall in walls.items():
        if name.startswith("SW1"):
            pairs.extend([wall["index"], walls["SW2"+name[3:]]["index"]])
    require(pairs and len(walls)<512, "unsupported wall table")

    def bind(name, data):
        def replace(old,new):
            nonlocal data
            require(data.count(old)==1, "unexpected source in "+name)
            data = data.replace(old,new)

        def table(start, rows):
            i = data.index(start)+len(start)
            replace(data[i:data.index(b"};",i)],rows)

        if name=="doom.h":
            replace(b"raiseFloor24,",b"raiseFloor512, raiseFloor24,")
            replace(b"extern viswall_t viswalls[MAXWALLCMDS];",b"""extern viswall_t *viswalls,*WallEnd;
extern void GrowWallList(void);
extern void ReleaseWallList(void);""")
            replace(b"line_t ***BlockMapLines;",b"unsigned short *BlockMapLines;")
            replace(b"Word toptexture,bottomtexture,midtexture;",
                    b"unsigned toptexture:9,bottomtexture:9,midtexture:9;")
            start = data.index(b"sector_t *frontsector;",data.index(b"typedef struct seg_s"))
            data = data[:start]+data[data.index(b"\n",start):]
            data += b"\nextern Word SpriteBank(Word frame);\n"
            # Each span is two 8-bit screen coordinates, including OPENMARK.
            replace(b"Word open[MAXSCREENWIDTH+1]",b"unsigned short open[MAXSCREENWIDTH+1]")
        if name=="phase1.c":
            # Disjoint covered ranges need a gap between neighbors. Include
            # the two offscreen sentinels at the largest supported viewport.
            replace(b"#define\tMAXSEGS\t32",b"#define MAXSEGS (MAXSCREENWIDTH/2+2)")
            start = data.index(b"if (next != newend)",data.index(b"crunch:"))
            end = data.index(b"newend = start+1;",start)
            data = data[:start]+b"""while (++next < newend) {
            ++start;
            *start = *next;
        }
        """+data[end:]
            replace(b"lump = StatePtr->SpriteFrame>>FF_SPRITESHIFT;",
                    b"lump = SpriteBank(StatePtr->SpriteFrame);")
            data += (b"\nWord SpriteBank(Word frame) { switch(frame>>FF_SPRITESHIFT) {\n"+
                     cases+b"\ndefault: return frame>>FF_SPRITESHIFT; } }\n")
        if name=="phase2.c":
            replace(b"CurWallPtr = lastwallcmd;", b"""if (lastwallcmd==WallEnd) GrowWallList();
    CurWallPtr = lastwallcmd;""")
            for side in (b"BottomSil",b"TopSil"):
                assign = b"CurWallPtr->"+side+b" = lastopening - LeftX;"
                replace(assign,b'if (width>openings+MAXOPENINGS-lastopening) Fatal("Silhouette overflow");\n                '+assign)
            replace(b"FrontSecPtr = LineSeg->frontsector;",b"FrontSecPtr = SidePtr->sector;")
        if name=="rmain.c":
            replace(b"viswall_t viswalls[MAXWALLCMDS];",b"""static viswall_t InitialWalls[MAXWALLCMDS];
viswall_t *viswalls=InitialWalls;
viswall_t *WallEnd=InitialWalls+MAXWALLCMDS;

void ReleaseWallList(void)
{
    if (viswalls!=InitialWalls) DeallocAPointer(viswalls);
    viswalls=InitialWalls;
    WallEnd=InitialWalls+MAXWALLCMDS;
    lastwallcmd=viswalls;
}

/* Called only from BSP collection, before draw passes take wall pointers. */
void GrowWallList(void)
{
    Word used = WallEnd-viswalls;
    Word count = used+(used>>1);
    viswall_t *next = (viswall_t *)AllocAPointer(count*sizeof(viswall_t));
    Word i;
    if (!next) Fatal("Wall list allocation failed");
    for (i=0;i<used;++i) next[i]=viswalls[i];
    if (viswalls!=InitialWalls) DeallocAPointer(viswalls);
    viswalls=next;
    lastwallcmd=next+used;
    WallEnd=next+count;
}
""")
        if name=="phase6.c":
            replace(b"check = lastvisplane;",b"""if (lastvisplane==visplanes+MAXVISPLANES) Fatal("Plane overflow");
    check = lastvisplane;""")
            replace(b"Word *set;",b"unsigned short *set;")
        if name=="phase7.c":
            replace(b"register Word *open;",b"register unsigned short *open;")
        if name=="setup.c":
            replace(b"DeallocAPointer(sectors);",b"ReleaseWallList();\n    DeallocAPointer(sectors);")
            replace(b"li->frontsector = li->sidedef->sector;",b"")
            replace(b"line_t ***BlockMapLines;",b"unsigned short *BlockMapLines;")
            start = data.index(b"Byte *MyLumpPtr;",data.index(b"static void LoadBlockMap"))
            end = data.index(b"Count = sizeof(*BlockLinkPtr)",start)
            data = data[:start]+b"""BlockMapLines = (unsigned short *)LoadAResource(lump);
    BlockMapOrgX = (Fixed)((short)BlockMapLines[0])*FRACUNIT;
    BlockMapOrgY = (Fixed)((short)BlockMapLines[1])*FRACUNIT;
    BlockMapWidth = BlockMapLines[2];
    BlockMapHeight = BlockMapLines[3];
    Entries = BlockMapWidth*BlockMapHeight;
    """+data[end:]
            # Build adjacency in original line order without scanning all lines
            # for each sector. Reuse linecount as each sector's insertion cursor.
            start = data.index(b"sector = sectors;",data.index(b"LineArrayBuffer = linebuffer;"))
            # Keep the pinned GroupLines sector loop, bounds initialization
            # and endpoint updates in place. Traverse only adjacent lines.
            scan = data.index(b"sector->lines = linebuffer;",start)
            points = data.index(b"AddToBox(",scan)
            advance = data.index(b"++li;",points)
            end = data.index(b"while (--j);",advance)+len(b"while (--j);")
            data = data[:start]+b"""for (i=0; i<numsectors; ++i) {
        sector = sectors+i;
        sector->lines = linebuffer;
        linebuffer += sector->linecount;
        sector->linecount = 0;
    }
    for (i=0; i<numlines; ++i) {
        li = lines+i;
        sector = li->frontsector;
        sector->lines[sector->linecount++] = li;
        sector = li->backsector;
        if (sector && sector != li->frontsector)
            sector->lines[sector->linecount++] = li;
    }
    """+data[start:scan]+b"""for (j=0; j<sector->linecount; ++j) {
            li = sector->lines[j];
            """+data[points:advance]+data[end:]
            replace(b"((map-1)*ML_TOTAL)+rMAP01",
                    b"map<=24 ? rMAP01+(map-1)*ML_TOTAL : FirstFlat+NumFlats+(map-25)*ML_TOTAL")
            replace(b"TextureLoadFlags[100]",b"TextureLoadFlags[512]")
            replace(b"if (TextureLoadFlags[sd->LastPicNum])",b"if (TextureLoadFlags[sd->BasePic])")
        if name=="inter.c":
            # KillMobj runs once per death, after health reaches zero.
            start = data.index(b"\n",data.index(b"Sub1RandomTick(target);"))
            data = data[:start]+b"""
    if (gamemap==30 && InfoPtr->doomednum==88) {
        G_ExitLevel();
    }
    if (gamemap==7 && (InfoPtr->doomednum==67 || InfoPtr->doomednum==68)) {
        line_t trigger = {0};
        for (mo=mobjhead.next; mo!=&mobjhead; mo=mo->next) {
            if (mo->InfoPtr==InfoPtr && mo->MObjHealth) return;
        }
        trigger.tag = InfoPtr->doomednum==67 ? 666 : 667;
        EV_DoFloor(&trigger,trigger.tag==666 ? lowerFloorToLowest : raiseToTexture);
    }
    """+data[start:]
        if name=="floor.c":
            replace(b"case raiseFloor24:",b"""case raiseFloor512:
            floor->direction = 1;
            floor->floordestheight = sec->floorheight + 512*FRACUNIT;
            break;
        case raiseFloor24:""")
            # Packed sides use zero for missing textures.
            require(data.count(b"!(side->bottomtexture&0x8000)")==2,"unexpected floor textures")
            data = data.replace(b"!(side->bottomtexture&0x8000)",b"side->bottomtexture")
        if name=="spec.c":
            replace(b"case 52:",b"""case 124:
        G_SecretExitLevel();
        line->special = 0;
        break;
    case 52:""")
            # One tab distinguishes the main switch from nested cases.
            for number, alias in ((2,109),(86,106),(88,120)):
                target = b"\n\tcase %d:"%number
                replace(target,b"\n\tcase %d:"%alias+target)
            replace(b"\n\tcase 10:",b"""
    case 141:
        EV_DoCeiling(line,crushAndRaise);
        line->special = 0;
        break;
    case 10:""")
            table(b"anim_t FlatAnims[] = {",b"{2,0,0},{6,3,3},{10,7,7}")
            replace(b"FlatTranslation[AnimPtr->LastPicNum]",b"FlatTranslation[AnimPtr->BasePic]")
        if name=="ceilng.c":
            replace(b"ceiling_e type;",b"Word silent;\n    ceiling_e type;")
            replace(b"ceiling->type = type;",b"ceiling->silent = line->special==141;\n    ceiling->type = type;")
            noise = b"S_StartSound(&ceiling->sector->SoundX,sfx_stnmov);"
            require(data.count(noise)==2,"unexpected ceiling sound")
            data = data.replace(noise,b"if (!ceiling->silent) "+noise)
        if name=="plats.c":
            replace(b"plat->speed = PLATSPEED * 4;",
                    b"plat->speed = PLATSPEED * ((line->special==120 || line->special==123) ? 8 : 4);")
        if name=="doors.c":
            replace(b"\n\t\tdoor->speed = VDOORSPEED;\t\t",
                    b"""
        door->speed = VDOORSPEED;
        if (line->special==99 || (line->special>=105 && line->special<=116) ||
            (line->special>=133 && line->special<=137)) door->speed *= 4;""")
            replace(b"\n\tdoor->speed = VDOORSPEED;\t\t",
                    b"\n\tdoor->speed = VDOORSPEED * (line->special==117 ? 4 : 1);")
            replace(b"case   1:",b"case 117:\n        case   1:")
            replace(b"case 28:\n\t\tdoor->type",b"case 28:\n    case 117:\n        door->type")
        if name=="switch.c":
            for number in (99,100,105,106,107,108):
                replace(b"case %d:"%number,b"")
            target = b"switch (line->special) {"
            replace(target,target+b"""
    case 99: case 133: case 134: case 135: case 136: case 137:
    {
        Word code = line->special;
        Word card = code==99 || code==133 ? it_bluecard :
                    code<=135 ? it_redcard : it_yellowcard;
        if (!thing->player) return FALSE;
        if (!thing->player->cards[card] && !thing->player->cards[card+3]) {
            stbar.tryopen[card] = TRUE;
            S_StartSound(&thing->x,sfx_oof);
            return FALSE;
        }
        if (EV_DoDoor(line,open)) P_ChangeSwitchTexture(line,code==99 || !(code&1));
        break;
    }
    case 114: case 115:
        if (EV_DoDoor(line,line->special==114 ? normaldoor : open))
            P_ChangeSwitchTexture(line,TRUE);
        break;
    case 123:
        if (EV_DoPlat(line,downWaitUpStay,1)) P_ChangeSwitchTexture(line,TRUE);
        break;
    case 138: case 139:
        EV_LightTurnOn(line,line->special==138 ? 255 : 35);
        P_ChangeSwitchTexture(line,TRUE);
        break;
    case 140:
        if (EV_DoFloor(line,raiseFloor512)) P_ChangeSwitchTexture(line,FALSE);
        break;
    case 117:""")
            table(b"Word SwitchList[] = {",",".join(map(str,pairs)).encode())
        if name=="mmain.c":
            replace(b"static Word playermap;",b"static Byte *d2Names[] = {"+names+b"};\n"
                    b"static Word levels[] = {"+numbers+b"};\nstatic Word choice;\nstatic Word playermap;")
            replace(b"DrawRezShape(0,0,rMAINDOOM);",b"DrawRezShape(0,0,rBACKGRNDBROWN);")
            replace(b"Shapes = LoadAResource(rMAINMENU);",b"""PrintBigFontCenter(160,10,(Byte *)"DOOM II");
        PrintBigFontCenter(160,36,d2Names[playermap-1]);
        Shapes = LoadAResource(rMAINMENU);""")
            replace(b"playermap = StartMap;",b"""choice = 0;
    while (choice+1<sizeof(levels)/sizeof(Word) && levels[choice]!=StartMap) ++choice;
    if (levels[choice]!=StartMap) choice=0;
    playermap=levels[choice];""")
            replace(b"playermap < MaxLevel",b"choice+1 < sizeof(levels)/sizeof(Word)")
            replace(b"++playermap;",b"playermap=levels[++choice];")
            replace(b"--playermap;",b"playermap=levels[--choice];")
        if name=="threedo.c":
            replace(b"LoadAResource(SpriteNum>>FF_SPRITESHIFT)",b"LoadAResource(SpriteBank(SpriteNum))")
            replace(b"ReleaseAResource(SpriteNum>>FF_SPRITESHIFT)",b"ReleaseAResource(SpriteBank(SpriteNum))")
            replace(b"} while (++x1<=x2);\n}",b"} while (++x1<=x2);\n    ReleaseAResource(vis->PatchLump);\n}")
            if compressed:
                replace(b'InitSoundPlayer("system/audio/dsp/varmono8.dsp",0);',
                        b'''if (LoadInstrument("system/audio/dsp/decodeadpcm.dsp",0,100)<0) goto FooBar;
    InitSoundPlayer("system/audio/dsp/adpcmvarmono.dsp",0);''')
            if lookup:
                replace(b"dcsqxdstereo.dsp",b"halfmono8.dsp")
            replace(b"/NVRAM/DoomPrefs", b"/NVRAM/3D2Prefs")
            replace(b"StartMap >= 27",b"StartMap > 32")
            # DrawASpan emits whole words. Keep pending source data until
            # DrawCels completes, then reuse the same buffer for the next batch.
            replace(b"SpanArray[MAXSCREENWIDTH*MAXSCREENHEIGHT]",b"SpanArray[8192]")
            replace(b"DestPtr = SpanPtr;",b"""if ((Word)(SpanPtr-SpanArray)+((Count+3)&~3U)>sizeof(SpanArray)) {
        FlushCCBs();
        DestCCB=CCBArray;
    }
    DestPtr = SpanPtr;""")
        if name=="maputl.c":
            replace(b"line_t **list;",b"unsigned short *list;")
            replace(b"list = BlockMapLines[y];",b"list = BlockMapLines+BlockMapLines[4+y];")
            replace(b"ld = list[0];",b"ld = *list==65535 ? 0 : lines+*list;")
            # PointToDist keeps three fractional bits before multiplying by
            # 16.16 sine. At 4096 units that intermediate overflows signed ARM32.
            begin = data.index(b"x = (x>>(FRACBITS-3))")
            end = data.index(b"return x;",begin)
            data = data[:begin]+b"""if (x >= 2896*FRACUNIT) {
        Fixed u = IMFixMul(x,finecosine[angle]);
        Fixed v = IMFixMul(y,finesine[angle]);
        return (v>MAXINT-u) ? MAXINT : u+v;
    }
    """+data[begin:]
        if name=="slide.c":
            replace(b"static line_t **list;",b"static unsigned short *list;")
            replace(b"BlockMapLines[(by*BlockMapWidth)+bx] ;list[0];",
                    b"BlockMapLines+BlockMapLines[4+(by*BlockMapWidth)+bx]; *list!=65535;")
            replace(b"ld = list[0];",b"ld = lines+*list;")
        if name=="map.c":
            anchor = b"if (!(thing->flags & MF_SHOOTABLE) )"
            replace(anchor,b"if (thing->InfoPtr->doomednum==16) return TRUE;\n    "+anchor)
        if name in ("base.c","move.c"):
            src = b"mo" if name=="base.c" else b"tmthing"
            a = src+b"->target->InfoPtr"
            b = b"thing->InfoPtr"
            replace(a+b" == "+b,b"("+a+b" == "+b+b" || (("+a+b"->doomednum==69 || "+
                    a+b"->doomednum==3003) && ("+b+b"->doomednum==69 || "+b+b"->doomednum==3003)))")
        if name=="dmain.c":
            # The menu replaces the attract loop, including RunCredits.
            # Retaining the graphics in REZFILE does not display those credits.
            replace(b"RunTitle();",b"S_StartSong(Song_intro,TRUE); RunMenu();")
            for i in (1,2):
                replace(b"RunDemo(rDEMO%d);"%i,b"")
            replace(b"RunCredits();",b"")
        if name=="sound.c":
            if lookup:
                table(b"static Byte SongLookup[] = {",",".join(map(str,lookup)).encode())
            else:
                replace(b"PlaySong(SongLookup[music_id]);",b"return;")
        if name=="game.c":
            begin = data.index(b"if (gamemap < 9")
            data = data[:begin]+b"Sky = FirstTexture+(gamemap<=11 ? 1 : gamemap<=20 ? 2 : 3);\n\t"+data[data.index(b"SkyTexture = &",begin):]
            begin = data.index(b"if (gameaction == ga_secretexit)")
            # End the regular campaign before the secret maps.
            data = data[:begin]+b"""if (gameaction==ga_secretexit && gamemap==31) nextmap=32;
        else if (gameaction==ga_secretexit && gamemap==15) nextmap=31;
        else if (gamemap==31 || gamemap==32) nextmap=16;
        else if (gamemap==30) nextmap=30;
        else nextmap=gamemap+1;
        switch (nextmap) {
        """+b" ".join(b"case %d:"%i for i in TITLES)+b""" break;
        default: return;
        }
        """+data[data.index(b"MiniLoop(IN_Start",begin):]
            replace(b"if (gamemap == 23)",b"if (gamemap == 30)")
        if name=="inmain.c":
            table(b"static Byte *mapnames[] = {",names)
            replace(b"if (nextmap != 23)",b"if (gamemap != 30)")
        if diagnostics and exercise:
            if name=="fmain.c":
                replace(b"Word F_Ticker(void)",b"volatile Word ProbeFinale;\nWord F_Ticker(void)")
                pos = data.index(b"Word Temp;",data.index(b"Word F_Ticker(void)")) + len(b"Word Temp;")
                data = data[:pos]+b"\n    ++ProbeFinale;"+data[pos:]
            if name=="tick.c":
                # Feed events through the engine without writing gameaction or nextmap.
                replace(b"Word P_Ticker(void)",b"""
volatile Word ProbeExitMap,ProbeExitLine,ProbeLowered,ProbeStep,ProbeLift,ProbeRockets,ProbeDoor;
static void ExerciseExit(void)
{
    Word i,action,secret;
    mobj_t *mo;
    sector_t *sec;
    static mobj_t launcher;
    static Fixed lastHeight;
    if (TotalGameTicks<45 || gameaction!=ga_nothing) return;
    if (gamemap==7 || gamemap==32) {
        for (mo=mobjhead.next; mo!=&mobjhead; mo=mo->next) {
            i=mo->InfoPtr->doomednum;
            if ((gamemap==7 && (i==67 || i==68)) || (gamemap==32 && i==72))
                DamageMObj(mo,0,players.mo,mo->MObjHealth);
        }
        if (gamemap==7) {
            ProbeLowered=0;
            for (i=0;i<numsectors;++i) {
                sec=&sectors[i];
                if (sec->tag==666 && sec->ceilingheight-sec->floorheight>=56*FRACUNIT) ++ProbeLowered;
                if (sec->tag==667) ProbeStep=sec->floorheight/FRACUNIT;
                if ((sec->tag==666 || sec->tag==667) && sec->specialdata) return;
            }
            if (ProbeLowered!=4 || ProbeStep!=24) return;
            launcher=*players.mo;
            launcher.x=-608*FRACUNIT; launcher.y=-224*FRACUNIT;
            launcher.angle=ANG90;
            mo=players.mo;
            players.mo=&launcher;
            P_UseLines(&players);
            players.mo=mo;
            return;
        } else {
            ProbeDoor=0;
            for (i=0;i<numsectors;++i) {
                sec=&sectors[i];
                if (sec->tag==666 && sec->ceilingheight-sec->floorheight>=56*FRACUNIT)
                    ProbeDoor=1;
            }
            if (!ProbeDoor) return;
        }
    }
    if (gamemap==30) {
        for (i=0;i<numlines;++i)
            if (lines[i].special==140) P_UseSpecialLine(players.mo,&lines[i]);
        for (i=0;i<numsectors;++i) {
            sec=&sectors[i];
            if (sec->tag!=2) continue;
            if (!sec->specialdata && sec->floorheight==416*FRACUNIT) {
                Word j;
                ProbeLift=1;
                for (j=0;j<numlines;++j) {
                    if (lines[j].special==62 && lines[j].tag==2) {
                        P_UseSpecialLine(players.mo,&lines[j]);
                        break;
                    }
                }
            }
            if (ProbeLift && lastHeight<sec->floorheight && sec->floorheight==368*FRACUNIT) {
                launcher=*players.mo;
                launcher.x=2880*FRACUNIT; launcher.y=832*FRACUNIT;
                launcher.z=sec->floorheight; launcher.angle=ANG90;
                SpawnPlayerMissile(&launcher,&mobjinfo[MT_ROCKET]);
                ++ProbeRockets;
            }
            lastHeight=sec->floorheight;
        }
        return;
    }
    secret=%d && (gamemap==15 || gamemap==31);
    for (i=0;i<numlines;++i) {
        action=lines[i].special;
        if (secret ? (action==51 || action==124) : (action==11 || action==52)) {
            ProbeExitMap=gamemap;
            ProbeExitLine=action;
            if (action==11 || action==51) P_UseSpecialLine(players.mo,&lines[i]);
            else P_CrossSpecialLine(&lines[i],players.mo);
            return;
        }
    }
}
Word P_Ticker(void)""" % (exercise=="secret"))
                replace(b"P_UpdateSpecials();",b"P_UpdateSpecials(); ExerciseExit();")
        if diagnostics:
            if name=="setup.c":
                replace(b"void SetupLevel(Word map)", b"volatile Word ProbeStage,ProbeResource;\nvoid SetupLevel(Word map)")
                stages = (b"vertexes = (vertex_t *)LoadAResource", b"LoadSectors(lumpnum",
                          b"LoadSideDefs(lumpnum", b"LoadLineDefs(lumpnum", b"LoadBlockMap(lumpnum",
                          b"LoadSegs(lumpnum", b"LoadSubsectors(lumpnum", b"LoadNodes(lumpnum",
                          b"RejectMatrix = (Byte", b"GroupLines();", b"LoadThings(lumpnum",
                          b"SpawnSpecials();", b"PreloadWalls();", b"gamepaused = FALSE;")
                for stage, call in enumerate(stages,1):
                    replace(call,b"ProbeStage=%d; "%stage+call)
                replace(b"static void PreloadWalls(void)",b"""extern volatile Word ProbeResource;
volatile Word ProbeFree,ProbeStart,ProbeLoaded;
static void **ProbeLoad(Word id)
{
    ProbeFree=GetTotalFreeMem();
    ProbeResource=id;
    return LoadAResourceHandle(id);
}
static void PreloadWalls(void)""")
                replace(b"ProbeStage=1;",b"ProbeStart=GetTotalFreeMem(); ProbeStage=1;")
                replace(b"ProbeStage=14;",b"ProbeLoaded=GetTotalFreeMem(); ProbeStage=14;")
                for expr in (b"i+FirstTexture",b"i+FirstFlat",b"PreLoadTable[i]"):
                    replace(b"LoadAResourceHandle("+expr+b")",b"ProbeLoad("+expr+b")")
            if name=="threedo.c":
                replace(b"static void LowMemCode(Word Type);",b"""static void LowMemCode(Word Type);
volatile Word ProbeDRAM,ProbeVRAM,ProbeAfterDRAM,ProbeAfterVRAM;
static Word ProbeAvailable(Word kind)
{
    MemInfo info;
    AvailMem(&info,kind);
    return info.minfo_SysFree+info.minfo_TaskFree;
}""")
                replace(b"InitMemory();",b"""ProbeDRAM=ProbeAvailable(MEMTYPE_DRAM);
    ProbeVRAM=ProbeAvailable(MEMTYPE_VRAM);
    InitMemory();
    ProbeAfterDRAM=ProbeAvailable(MEMTYPE_DRAM);
    ProbeAfterVRAM=ProbeAvailable(MEMTYPE_VRAM);""")
                replace(b"static void FlushCCBs(void);",b"volatile Word ProbeFlush,ProbeCCB,ProbeCompact,ProbePurge;\nstatic void FlushCCBs(void);")
                replace(b"NewCCB = CurrentCCB;",b"""NewCCB = CurrentCCB;
    if (NewCCB!=CCBArray) ++ProbeFlush;
    if (NewCCB-CCBArray>ProbeCCB) ProbeCCB=NewCCB-CCBArray;""")
                replace(b"static void LowMemCode(Word Stage)\n{",b"static void LowMemCode(Word Stage)\n{\n    if (Stage) ++ProbePurge; else ++ProbeCompact;")
            if name=="rmain.c":
                replace(b"void R_RenderPlayerView (void)",b"volatile Word ProbeFrames,ProbeWalls,ProbePlanes,ProbeOpenings,ProbeSprites;\nvoid R_RenderPlayerView (void)")
                replace(b"DrawWeapons();",b"""DrawWeapons();
    ++ProbeFrames;
    if (lastwallcmd-viswalls>ProbeWalls) ProbeWalls=lastwallcmd-viswalls;
    if (lastvisplane-visplanes>ProbePlanes) ProbePlanes=lastvisplane-visplanes;
    if (lastopening-openings>ProbeOpenings) ProbeOpenings=lastopening-openings;
    if (vissprite_p-vissprites>ProbeSprites) ProbeSprites=vissprite_p-vissprites;""")
        return data
    return bind


def pack(entries):
    n = len(entries)
    result = bytearray(struct.pack(">4s5I",b"BRGR",1,12+12*n,1,1,n)+bytes(12*n))
    for i,(flags,data) in enumerate(entries):
        result.extend(bytes(-len(result)%4))
        struct.pack_into(">III",result,24+12*i,flags|len(result),len(data),0)
        result.extend(data)
    return result


def resources(image, folder, report):
    at = 76305*BLOCK
    require(struct.unpack_from(">4s5I",image,at)==(b"BRGR",1,5688,1,1,473),"unsupported REZFILE")
    entries = [(0,b"")]*384
    # Retain masks, logo and credit graphics, menu and HUD resources.
    for rid in range(119,143):
        off,n,_ = struct.unpack_from(">III",image,at+12+12*rid)
        pos = off & 0x3fffffff
        require(5700<=pos and pos+n<=4694831,"invalid interface offset")
        entries[rid-1] = off & 0xc0000000,image[at+pos:at+pos+n]
    # The pinned engine expects sprites at 385. Keep its original 24 map slots
    # and append the eight additional maps after the variable material table.
    overflow = []
    for index in range(32):
        level = f"MAP{index+1:02d}"
        if level in LEVELS:
            # SpawnMapThing skips these unsupported monsters and boss objects.
            require(set(report["unknown_single_player_types"][level]) <= {7,64,66,71,87,89},
                    "unexpected objects on "+level)
        for i,name in enumerate(maps.ORDER):
            data = (folder/level/name).read_bytes()
            item = report["maps"][level][name]
            require(hashlib.sha256(data).hexdigest()==item["sha256"],"changed map resource")
            if name=="THINGS":
                count, = struct.unpack_from(">I",data)
                require(count*10==report["maps"][level][name]["source"][1]
                        and len(data)==4+20*count,"placement count mismatch")
            if index<24:
                item["resource"] = 145+10*index+i
                entries[item["resource"]-1] = 0,data
            else:
                overflow.append((item,data))
    banks,_ = sprite_banks(folder,report["sprite_frames"])
    report["sprite_bank_sizes"] = {rid:len(chunk) for rid,chunk in banks}
    for rid,chunk in banks:
        require(rid==len(entries)+1,"sprite order")
        entries.append((0,chunk))
    walls,flats = (report["materials"][k] for k in ("wall","flat"))
    first = len(entries)+1
    require(len(flats)<=512,"flat table capacity")
    header = struct.pack(">4I",len(walls)+1,first,len(flats),first+len(walls)+1)
    # Zero is the no-texture sentinel, still requested by PreloadWalls.
    entries.append((0,bytes(256)))
    header += struct.pack(">3I",1,128,0)
    for kind,items in (("wall",walls),("flat",flats)):
        for index,item in enumerate(items.values(),int(kind=="wall")):
            require(index==item["index"],"material order")
            if kind=="wall":
                header += struct.pack(">3I",item["width"],item["height"],0)
            entries.append((0,(folder/kind/str(index)).read_bytes()))
    entries[0] = 0x80000000,header
    for item,data in overflow:
        item["resource"] = len(entries)+1
        entries.append((0,data))
    archive = pack(entries)
    verify_archive(archive,report["maps"])
    return archive


def verify_archive(archive,levels):
    require(len(levels)==32,"incomplete map set")
    seen = set()
    for index in range(1,33):
        for name in maps.ORDER:
            item = levels[f"MAP{index:02d}"][name]
            rid = item["resource"]
            require(rid>0 and rid not in seen,"duplicate map resource")
            seen.add(rid)
            pos,n,_ = struct.unpack_from(">III",archive,12+12*rid)
            require(n==item["bytes"] and pos+n<=len(archive)
                    and hashlib.sha256(archive[pos:pos+n]).hexdigest()==item["sha256"],
                    "map data lost in archive")


def readback(image, expected, with_music=False):
    block,count,_,span,unit,last,root = struct.unpack_from(">7I",image,76)
    require(block==unit==BLOCK and count*BLOCK==len(image) and span==1 and last==0
            and 0<root<count,"unsupported output volume")
    page = image[root*BLOCK:(root+1)*BLOCK]
    nxt,prev,_,end,p = struct.unpack_from(">iiIII",page)
    require(nxt==prev==-1 and p==20 and p<end<=BLOCK,"invalid output root")
    seen = set()
    while p<end:
        require(p+72<=end,"short output record")
        n,blocks,_,_,raw,last,start = struct.unpack_from(">4I32sII",page,p+16)
        name = raw.rstrip(b"\0")
        require(name not in seen and last==0 and start+blocks<=count,"invalid root extent")
        seen.add(name)
        if name in expected:
            require(blocks==(n+BLOCK-1)//BLOCK and image[start*BLOCK:start*BLOCK+n]==expected[name],
                    "disc readback mismatch")
        p += 72
    require(expected.keys()<=seen and b"Sounds" in seen and (b"Music" in seen)==with_music,"disc file set")


def master(kit,image,folder,report,exe,dest):
    """Build a new volume with the pinned development kit's standard packer."""
    pin = json.loads((probe.ROOT/"sources.json").read_text())["3do-devkit"]
    paths = pin["mastering"]
    # A separate mastering directory may contain files only. Authenticate
    # them against the pinned tree in the verified build checkout.
    tree = probe.local_git(probe.devkit(),"ls-tree","-r",pin["commit"],*paths).decode().splitlines()
    fs = folder/"filesystem"
    fs.mkdir(mode=0o700)
    require(len(tree)==132,"unexpected platform file set")
    for row in tree:
        meta,name = row.split("\t")
        source = kit/name
        require(source.is_file() and not source.is_symlink(),"missing platform file")
        data = source.read_bytes()
        blob = hashlib.sha1(b"blob %d\0"%len(data)+data).hexdigest()
        require(blob==meta.split()[2],"unverified devkit component")
        if name in ("takeme/System/Folios/debugger.privfolio","takeme/System/Programs/what",
                    "takeme/System/Devices/ns.privdevice"):
            continue
        if name==paths[0]:
            tool = source
            report["packer_sha256"] = hashlib.sha256(data).hexdigest()
        else:
            target = fs/Path(name).relative_to("takeme")
            target.parent.mkdir(parents=True,exist_ok=True)
            target.write_bytes(data)
    archive = resources(image,folder,report)
    (fs/"REZFILE").write_bytes(archive)
    (fs/"LaunchMe").write_bytes(exe.read_bytes())
    (folder/"Sounds").rename(fs/"Sounds")
    if "music" in report:
        (folder/"Music").rename(fs/"Music")
    # Check a private snapshot of the trusted source before extracting intro files.
    snapshot = folder/"source.iso"
    snapshot.write_bytes(image)
    subprocess.run([tool,"verify",snapshot],cwd=folder,check=True)
    intro = {"BannerScreen":(227,153688),"3do.logo.cel":(75386,9068),
             "AdiLogo.cine":(75391,1802240),"IDLogo":(76272,6936),
             "IDLogo.cel":(76276,6188),"Playmovie":(76283,43876),"logic.cine":(78716,1454080)}
    report["intro"] = {}
    root = struct.unpack_from(">I",image,100)[0]*BLOCK
    p = root+20
    for _ in range(17):
        size,_,_,_,raw,last,start = struct.unpack_from(">4I32sII",image,p+16)
        name = raw.rstrip(b"\0").decode("ascii")
        if name in intro:
            require(last==0 and (start,size)==intro[name],"unexpected intro resource")
            data = image[start*BLOCK:start*BLOCK+size]
            if name!="BannerScreen":
                (fs/name).write_bytes(data)
            report["intro"][name] = dict(block=start,bytes=size,sha256=hashlib.sha256(data).hexdigest())
        p += 72+4*last
    require(report["intro"].keys()==intro.keys(),"incomplete US intro")
    # Retain the screen descriptor only. The placeholder art is on the US source too.
    original = 227*BLOCK
    banner = image[original:original+24]+logo_screen((fs/"3do.logo.cel").read_bytes())
    require(banner!=image[original:original+len(banner)],"unchanged placeholder banner")
    (fs/"BannerScreen").write_bytes(banner)
    report["splash"] = dict(source="3do.logo.cel",operation="LRFORM",
                            sha256=hashlib.sha256(banner).hexdigest())
    subprocess.run([tool,"pack",fs,"-o",dest],cwd=folder,check=True)
    subprocess.run([tool,"verify",dest],cwd=folder,check=True)
    packed = dest.read_bytes()
    require(len(packed)<=200_000_000,"disc exceeds 200 MB")
    readback(packed,{b"LaunchMe":exe.read_bytes(),b"REZFILE":archive},"music" in report)
    require(banner in packed and image[original+24:original+153624] not in packed,
            "incorrect packed splash")
    return hashlib.sha256(archive).hexdigest()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--wad",required=True)
    parser.add_argument("--diagnostics",action="store_true")
    parser.add_argument("--exercise-exits",choices=("normal","secret"),
                        help="diagnostic builds only: simulate combat and activate map exit lines")
    parser.add_argument("--adp4",action="store_true")
    parser.add_argument("--soundfont",type=Path,help="local General MIDI SF2 for IWAD music")
    parser.add_argument("--reuse-music",type=Path,help="trusted prior local build with matching music")
    parser.add_argument("--iso",required=True)
    parser.add_argument("--output",required=True,type=Path)
    parser.add_argument("--kit",type=Path,default=probe.devkit(),
                        help="mastering files only, checked against the configured devkit")
    parser.add_argument("--reference",required=True,type=Path,help="trusted local inspection JSON")
    args = parser.parse_args()
    if not os.access(args.kit/"bin/tools/linux/3dt", os.X_OK):
        parser.error("The local mastering kit needs an executable 3dt.")
    if args.exercise_exits and not args.diagnostics:
        parser.error("--exercise-exits requires --diagnostics")
    if not args.soundfont and not args.diagnostics:
        parser.error("--soundfont is required outside diagnostics")
    ref = json.loads(args.reference.read_text())
    parent = args.output.parent.resolve(strict=True)
    require(not parent.is_relative_to(probe.ROOT),"output must be outside Git")
    require(not args.output.exists(),"output exists")
    def read(f,size):
        require(size==210636800,"unexpected disc size")
        iso(f,size)
        f.seek(0)
        return dict(image=bytearray(f.read()))
    disc = inspect(args.iso,read)
    require(disc["sha256"]==ref["iso"]["sha256"],"disc changed")
    with tempfile.TemporaryDirectory(dir=parent) as tmp:
        folder = Path(tmp)
        report = inspect(args.wad,lambda f,size: maps.stage(f,size,folder,args.adp4))
        report["adp4"] = args.adp4
        require(report["sha256"]==ref["wad"]["sha256"],"WAD changed")
        lookup = None
        if args.soundfont:
            songs = inspect(args.wad,lambda f,size: music.stage(f,size,folder,
                            args.soundfont.resolve(strict=True),args.reuse_music))
            require(songs["sha256"]==report["sha256"],"WAD changed during music conversion")
            report["music"] = songs
            lookup = songs["lookup"]
        output = folder/"preview"
        output.mkdir(mode=0o700)
        exe = output/"Doom.aif"
        flags = ["--extra-objects","--strip-debug","--movie-intro","--capacity","229376"]
        report["diagnostics"] = args.diagnostics
        if args.exercise_exits:
            report["exercise_exits"] = args.exercise_exits
        _,cases = sprite_banks(folder,report["sprite_frames"])
        binding = runtime(report["materials"]["wall"],args.diagnostics,lookup,args.adp4,cases,args.exercise_exits)
        require(probe.main(flags+["--output",str(exe)],binding,
                           output/"Doom.map")==0,"ARM build failed")
        binary = exe.read_bytes()
        require((b"system/audio/dsp/adpcmvarmono.dsp" in binary)==args.adp4,"sound DSP mismatch")
        require((b"system/audio/dsp/halfmono8.dsp" in binary)==bool(lookup),"music DSP mismatch")
        image = disc.pop("image")
        dest = output/"D2-preview.iso"
        archive = master(args.kit.resolve(strict=True),image,folder,report,exe,dest)
        digest = hashlib.sha256(dest.read_bytes()).hexdigest()
        report.update(runtime_binding=LEVELS,disc=disc,archive_sha256=archive,output_sha256=digest,
                      flags=flags,exe_sha256=hashlib.sha256(exe.read_bytes()).hexdigest())
        (output/"manifest.json").write_text(json.dumps(report,indent=2))
        for name in ("LICENSE", "NOTICE"):
            exe.with_name(exe.name+"."+name).rename(output/name)
        args.output.mkdir(mode=0o700)
        for path in output.iterdir():
            path.chmod(0o600)
            os.link(path,args.output/path.name)
        print(*LEVELS,"validation ISO",digest)


if __name__=="__main__":
    main()
