#!/usr/bin/env python3
"""An age's ambient sound for the walking page (the maintainer, 1 December 2026: put Amateria's sound in the page), from
ScummVM's myst3.dat as sound_layout.py reads it: for every node of the rooms given, the loops its ambient script plays
in the game's starting state (sound, volume 0-100, heading and spread for a directional one) and its cue sheet of
occasional sounds; a node with none takes its room's default (node 32766), as ScummVM does. Scripts under a condition
other than "always" are left out (the base state), except the variable arithmetic the MASS stations use (the loop
var 26 = the station's variable + 1003), worked out from the starting values (INIT's node 1000: stations 434-438 at
3, 1, 5, 2, 4). Also the cue sheets used (min and max ticks of 1/30 s between, the sounds) and every sound's name.

    python3 sound_json.py MYST3_DAT OUT.json [--rooms MACA,MAIS,MALL,MASS,MAWW,MATO] [--extra ID ...]

--extra adds sound ids to the names list (the music's stems, which the page schedules itself).
"""
import argparse, json, struct, sys
from collections import defaultdict

ap = argparse.ArgumentParser(); ap.add_argument('dat'); ap.add_argument('out'); ap.add_argument('--rooms', default='MACA,MAIS,MALL,MASS,MAWW,MATO')
ap.add_argument('--extra', nargs='*', type=int, default=[]); a = ap.parse_args()
b = open(a.dat, 'rb').read(); p = 8
def u32():
    global p; v = struct.unpack_from('<I', b, p)[0]; p += 4; return v
idx = []
for _ in range(7):
    e = []
    for _ in range(u32()):
        name = b[p:p + 4].decode('ascii', 'replace'); p += 5; e.append((name, u32(), u32(), u32()))
    idx.append(e)
names = {}
for t in range(2):                                       # the PC table, then the Xbox one (not used)
    for _ in range(u32()):
        i = u32(); n_ = b[p:p + 32].split(b'\0')[0].decode('latin-1'); p += 32
        if t == 0: names[i] = n_
start = p
scripts = {(n, t): b[start + o:start + o + s] for n, t, o, s in idx[0]}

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
def walk(d):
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
        cs = []
        while not r.eos():
            c = r.s16()
            if c == 0: break
            cs.append((c, opcodes(r)))
        for i in ids: nodes[i] += cs
    return nodes

INIT = {434: 3, 435: 1, 436: 5, 437: 2, 438: 4}
used = set(a.extra); rooms = {}; cuesUsed = set()
for room in a.rooms.split(','):
    d = scripts.get((room, 1))
    nodes = walk(d) if d else {}
    out = {}
    for nid, cs in nodes.items():
        V = dict(INIT); loops = []; cue = None
        for c, ops in cs:
            if c != 1: continue                          # the base state: only what always runs
            for op, g in ops:
                val = lambda x: V.get(-x, 0) if x < 0 else x
                if op == 69 and len(g) == 2: V[g[1]] = V.get(g[0], 0)                      # varCopy src dst
                elif op == 86 and len(g) == 2: V[g[1]] = V.get(g[1], 0) + g[0]             # varAddValue value var
                elif op in (219, 220, 222, 223, 224) and len(g) >= 2:
                    sid, vol = val(g[0]), val(g[1])
                    head, ang = (g[2], 85) if op == 222 else (g[2], g[3]) if op == 223 else (None, 0)
                    loops.append([sid, vol, head, ang]); used.add(sid)
                elif op in (225, 226, 227, 228) and len(g) >= 2:
                    head, ang = (g[2], 85) if op == 226 and len(g) > 2 else (g[2], g[3]) if op == 227 and len(g) > 3 else (None, 0)
                    cue = [g[0], val(g[1]), head, ang]; cuesUsed.add(g[0])
        out[nid] = {'loops': loops, 'cue': cue}
    rooms[room] = out
# the cue sheets (INIT, type 4)
cues = {}
r = R(scripts[('INIT', 4)])
while not r.eos():
    i = r.u16()
    if not i: break
    mn, mx = r.u16(), r.u16(); t = []
    while True:
        x = r.u16()
        if not x: break
        t.append(x)
    if i in cuesUsed: cues[i] = [mn, mx, t]; used.update(t)
node = {}
for room, out in rooms.items():
    dflt = out.get(32766, {'loops': [], 'cue': None})
    for nid, e in out.items():
        if nid >= 32000: continue
        node[f'{room}-{nid:04d}'] = e if (e['loops'] or e['cue']) else dflt
    node[f'{room}-default'] = dflt
json.dump({'nodes': node, 'cues': {str(k): v for k, v in cues.items()}, 'names': {str(i): names.get(i, '') for i in sorted(used)}}, open(a.out, 'w'), indent=0)
print(len(node), 'nodes,', len(cues), 'cue sheets,', len(used), 'sounds:', ', '.join(names.get(i, '?') for i in sorted(used)))
