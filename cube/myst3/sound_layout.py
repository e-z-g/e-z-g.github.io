#!/usr/bin/env python3
"""Myst III: how an age's sound is laid out, from ScummVM's myst3.dat (the game's scripts, engines/myst3/database.cpp):
for each room, the ambient sound scripts (run on arriving at a node: which looping sounds play, how loud, from which
heading, and the cue sheets of occasional sounds) and the background sound scripts (the music: ScummVM runs them per
room and stops the music when the script changes), with every sound's name from the dat's sound-name tables. The
opcode names and argument meanings are ScummVM's (script.cpp, ambient.cpp); conditions as ScummVM's console
describes them (variable & 2047, value (cond >> 11) - 1); a negative argument where a value may stand is a variable.

    python3 sound_layout.py MYST3_DAT [--rooms MACA,MAIS,MALL,MASS,MAWW,MATO] [--state SCUMMVM/engines/myst3/state.cpp]
                            [--script SCUMMVM/engines/myst3/script.cpp]

--state names the variables, --script the other opcodes (ScummVM's tables).
"""
import argparse, re, struct, sys
from collections import defaultdict

ap = argparse.ArgumentParser(); ap.add_argument('dat'); ap.add_argument('--rooms', default='MACA,MAIS,MALL,MASS,MAWW,MATO')
ap.add_argument('--state', default=''); ap.add_argument('--script', default=''); a = ap.parse_args()
b = open(a.dat, 'rb').read()
if b[:4] != b'TSYM': sys.exit('not myst3.dat')
p = 8
def u32():
    global p; v = struct.unpack_from('<I', b, p)[0]; p += 4; return v
idx = []
for _ in range(7):
    e = []
    for _ in range(u32()):
        name = b[p:p + 4].decode('ascii', 'replace'); p += 5; e.append((name, u32(), u32(), u32()))
    idx.append(e)
names = {}
for t in range(2):                                       # the PC and Mac table, then the Xbox one (not used: its ids name other sounds)
    for _ in range(u32()):
        i = u32(); n_ = b[p:p + 32].split(b'\0')[0].decode('latin-1'); p += 32
        if t == 0: names[i] = n_
start = p
scripts = {(n, t): b[start + o:start + o + s] for n, t, o, s in idx[0]}
varname = {}
if a.state:
    for m in re.finditer(r'VAR\(\s*(\d+),\s*(\w+)', open(a.state).read()): varname[int(m.group(1))] = m.group(2)

class R:
    def __init__(s, d): s.d, s.p = d, 0
    def u16(s): v = struct.unpack_from('<H', s.d, s.p)[0]; s.p += 2; return v
    def s16(s): v = struct.unpack_from('<h', s.d, s.p)[0]; s.p += 2; return v
    def eos(s): return s.p >= len(s.d)

def opcodes(r):
    out = []
    while not r.eos():
        c = r.u16(); op, n = c & 0xFF, c >> 8
        if op == 0 and n == 0: break
        out.append((op, [r.s16() for _ in range(n)]))
    return out

def cond_scripts(r):
    out = []
    while not r.eos():
        c = r.s16()
        if c == 0: break
        out.append((c, opcodes(r)))
    return out

def walk(d):                                             # node id -> [(cond, ops)], as NodeWalker reads it
    r = R(d); nodes = defaultdict(list)
    while not r.eos():
        nid = r.s16()
        if nid == 0: break
        if nid > 0: ids = [nid]
        elif nid == -10:
            ids = []
            while True:
                x = r.s16()
                if x == 0: break
                ids += list(range(-x, r.u16() + 1)) if x < 0 else [x]
        else: ids = [r.u16() for _ in range(-nid)]
        cs = cond_scripts(r)
        for i in ids: nodes[i] += cs
    return nodes

def var(v): return f'var {v}' + (f' ({varname[v]})' if v in varname else '')
def val(x): return var(-x) if x < 0 else str(x)
def snd(x): return var(-x) if x < 0 else f'{x} {names.get(x, "?")}'
def cond(c):
    u = abs(c); v = u & 2047; value = (u >> 11) - 1
    if c == 1: return 'always'
    eq = (c >= 0 and value >= 0) or (c < 0 and value < 0)
    return f'{var(v)} {"==" if eq else "!="} {max(value, 0)}'

OPS = {198: 'ambientLoadNode', 199: 'ambientReloadCurrentNode', 200: 'ambientPlayCurrentNode', 201: 'ambientApply', 202: 'ambientApplyWithFadeDelay',
       205: 'soundPlay', 206: 'soundPlayVolume', 207: 'soundPlayVolumeDirection', 208: 'soundPlayVolumeDirectionAtt', 209: 'soundStopEffect',
       210: 'soundFadeOutEffect', 212: 'soundPlayLooping', 213: 'soundPlayFadeInOut', 214: 'soundChooseNext', 215: 'soundRandomizeNext',
       216: 'soundChooseNextAfterOther', 217: 'soundRandomizeNextAfterOther', 218: 'ambientSetFadeOutDelay', 219: 'ambientAddSound1',
       220: 'ambientAddSound2', 222: 'ambientAddSound3', 223: 'ambientAddSound4', 224: 'ambientAddSound5', 225: 'ambientSetCue1',
       226: 'ambientSetCue2', 227: 'ambientSetCue3', 228: 'ambientSetCue4', 229: 'runAmbientScriptNode', 230: 'runAmbientScriptNodeRoomAge',
       231: 'runSoundScriptNode', 232: 'runSoundScriptNodeRoom', 233: 'runSoundScriptNodeRoomAge', 234: 'soundStopMusic'}

if a.script:
    for m in re.finditer(r'OP\(\s*(\d+),\s*(\w+)', open(a.script).read()): OPS.setdefault(int(m.group(1)), m.group(2))


def describe(op, g):
    n = OPS.get(op, f'op {op}')
    if op == 234: return f'{n}, fade {val(g[0])}'
    if op in (219, 220, 222, 223, 224) and len(g) < {219: 2, 220: 3, 222: 3, 223: 4, 224: 3}[op]: return f'{n} ' + ' '.join(map(str, g))
    if op in (219, 220, 222, 223, 224):                  # id, volume, [fade | heading | heading angle | u1]
        extra = (f', fade out {g[2]}' if op == 220 else f', from heading {g[2]} (spread 85)' if op == 222 else
                 f', from heading {g[2]} spread {g[3]}' if op == 223 else f', u1 {val(g[2])}' if op == 224 else '')
        return f'loop {snd(g[0])} volume {val(g[1])}{extra}'
    if op in (225, 226, 227, 228):
        extra = f', from heading {g[2]}' if op == 226 and len(g) > 2 else f', from heading {g[2]} spread {g[3]}' if op == 227 and len(g) > 3 else ''
        return f'cue sheet {g[0]} volume {val(g[1])}{extra}'
    if op in (214, 215, 216, 217):
        first, cnt = g[1], g[2]
        tracks = ', '.join(f'{i} {names.get(i, "?")}' for i in range(first, first + cnt))
        return f'{n}: control {var(g[0])}, {cnt} sounds from {first} [{tracks}], delay {val(g[3])}-{val(g[4])}' + (f', after {snd(g[5])} by {g[6]}' if len(g) > 6 else '')
    if op in (205, 206, 207, 208, 209, 210, 212, 213):
        return f'{n} {snd(g[0])} ' + ' '.join(val(x) for x in g[1:])
    return f'{n} ' + ' '.join(snd(x) if x in names else str(x) for x in g)

# the cue sheets (INIT, type 4): id, min and max frames between, the sounds
cues = {}
if ('INIT', 4) in scripts:
    r = R(scripts[('INIT', 4)])
    while not r.eos():
        i = r.u16()
        if not i: break
        mn, mx = r.u16(), r.u16(); t = []
        while True:
            x = r.u16()
            if not x: break
            t.append(x)
        cues[i] = (mn, mx, t)

used_cues = set()
for room in a.rooms.split(','):
    print(f'\n######## {room}')
    for t, label in ((2, 'music (background sound scripts)'), (1, 'ambient sound scripts, by node')):
        d = scripts.get((room, t))
        if not d: print(f'-- {label}: none'); continue
        print(f'-- {label}')
        nodes = walk(d)
        groups = defaultdict(list)                       # nodes sharing the same scripts listed together
        for nid in sorted(nodes): groups[repr(nodes[nid])].append(nid)
        for k, ids in sorted(groups.items(), key=lambda kv: kv[1][0]):
            runs = []; s = ids[0]; prev = s
            for i in ids[1:] + [None]:
                if i != prev + 1 if i is not None else True:
                    runs.append(f'{s}' if s == prev else f'{s}-{prev}'); s = i
                prev = i if i is not None else prev
            print(f'  nodes {", ".join(runs)}:')
            for c, ops in nodes[ids[0]]:
                print(f'    if {cond(c)}:')
                for op, g in ops:
                    print(f'      {describe(op, g)}')
                    if op in (225, 226, 227, 228): used_cues.add(g[0])
print('\n######## cue sheets used')
for i in sorted(used_cues):
    mn, mx, t = cues.get(i, (None, None, []))
    print(f'  {i}: every {mn}-{mx} frames one of: ' + ', '.join(f'{x} {names.get(x, "?")}' for x in t))
