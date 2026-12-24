"""Plan the rebuild of a wiped exFAT root directory. Reads the volume, writes only a patch file.

The patch holds, for every 512-byte sector it would change, the bytes there now and the bytes to put there,
so the same file is both the change and its undo."""
import sys, json, struct, os, collections
from xf import *
from tree import *

FATAL = ('chain incomplete', 'folder chain incomplete', 'folder entry unusable', 'entry checksum bad', 'same folder cluster')


def chain_all(vol, first, cap=1 << 16):
    F = vol.F
    out = []
    c = first
    seen = set()
    while vol.valid(c) and c not in seen and len(out) < cap:
        out.append(c)
        seen.add(c)
        nx = F[c]
        if nx == EOC:
            return out, True
        if nx == 0:
            return out, False
        c = nx
    return out, False


def top_extent(vol, first):
    """Size and allocation type of an orphaned top-level folder, worked out from the volume."""
    F = vol.F
    b = vol.cl(first)
    full = b[-32] != 0                      # last slot used: the folder may continue in another cluster
    if vol.valid(F[first]):
        cs, ok = chain_all(vol, first)
        return dict(nclus=len(cs), nofat=False, note='' if ok else 'FAT chain does not end cleanly')
    return dict(nclus=1, nofat=True, note='first cluster is full, may continue' if full else '')


def newest_times(vol, first):
    best = None
    for e in parse(vol.cl(first)):
        t = e['raw'][8:25]
        key = struct.unpack_from('<I', t, 4)[0]
        if best is None or key > best[0]:
            best = (key, t)
    return best[1] if best else None


def build(vol, tops, label, tbl, prefer=(), verified=None, log=print, strict=True, spare=None, zone=None):
    up = expand_upcase(tbl)
    CL = vol.CL
    F = vol.F
    nbm = -(-vol.ncl // 8)
    nb = -(-nbm // CL)
    bm_first, up_first = 2, 2 + nb
    assert vol.root == up_first + 1, 'layout is not bitmap, up-case table, root in a row; stop and look'
    bm_cls, bm_ok = chain_all(vol, bm_first)
    fat_fix = {}
    if not (bm_ok and bm_cls == list(range(bm_first, bm_first + nb))):
        log('bitmap FAT chain not as expected (%s...), will rewrite it' % bm_cls[:10])
        bm_cls = list(range(bm_first, bm_first + nb))
        for i, c in enumerate(bm_cls):
            fat_fix[c] = bm_cls[i + 1] if i + 1 < nb else EOC
    if F[up_first] != EOC:
        fat_fix[up_first] = EOC
    rcls, rok = chain_all(vol, vol.root)
    if not rok:
        log('root FAT chain not clean (%s), treating root as one cluster' % rcls[:5])
        rcls = [vol.root]
        fat_fix[vol.root] = EOC
    rbuf = b''.join(vol.cl(c) for c in rcls)
    surv = [e for e in parse(rbuf)]
    log('root now: %d cluster(s), surviving entries: %s' % (len(rcls), [e['name'] for e in surv]))
    for e in surv:
        if not e['ok']:
            raise SystemExit('a surviving root entry has a bad checksum: ' + e['name'])

    # entry sets for the orphaned folders; a spec with 'children' is a folder that has to be created anew
    synth = {}                 # new folder cluster -> dict(name, kids=[(name, entry set, times)])
    spare_it = iter(spare or [])

    def make_children(specs, taken):
        out = []
        for t in specs:
            if t['name'].upper() in taken:
                raise SystemExit('duplicate name in one folder: ' + t['name'])
            taken.add(t['name'].upper())
            if 'children' in t:
                try:
                    c = next(spare_it)
                except StopIteration:
                    raise SystemExit('no spare cluster for new folder ' + t['name'])
                kids = make_children(t['children'], set())
                times = kids[0][2] if kids else None
                synth[c] = dict(name=t['name'], kids=kids)
                out.append((t['name'], make_set(t['name'], up, c, CL, True, True, times), times))
            else:
                ext = top_extent(vol, t['first'])
                if ext['note']:
                    log('  NOTE %s (cluster %d): %s' % (t['name'], t['first'], ext['note']))
                times = newest_times(vol, t['first'])
                out.append((t['name'], make_set(t['name'], up, t['first'], ext['nclus'] * CL, ext['nofat'], True, times), times))
        return out
    new_sets = make_children(tops, set(e['name'].upper() for e in surv))

    def synth_buf(c, skip=()):
        b = b''.join(s for name, s, _ in synth[c]['kids'] if (c, name) not in skip)
        assert len(b) <= CL - 32, 'new folder too big for one cluster'
        return b + bytes(CL - len(b))

    def root_buf(skip=()):
        b = label_entry(label) + bitmap_entry(bm_first, nbm) + upcase_entry(up_first, tbl)
        for e in surv:
            if (vol.root, e['name']) not in skip:
                b += e['raw']
        for name, s, _ in new_sets:
            if (vol.root, name) not in skip:
                b += s
        assert len(b) <= len(rcls) * CL - 32, 'root too small'
        return b + bytes(len(rcls) * CL - len(b))

    vol.overlay = {c: synth_buf(c) for c in synth}
    nroot = root_buf()
    items = walk(vol, nroot, rcls, up)
    log('walked: %d folders, %d files' % (sum(1 for i in items if i['kind'] == 'd'), sum(1 for i in items if i['kind'] == 'f')))
    probs = collections.Counter(p.split(' (')[0] for it in items for p in it['prob'])
    log('problems found: %s' % dict(probs))

    dead = set()
    why = {}
    sys_end = vol.root + len(rcls) if rcls == list(range(vol.root, vol.root + len(rcls))) else vol.root + 1
    nkids = collections.Counter(it['parent'] for it in items[1:])
    INV = 'folder content invalid: '
    if any(p.startswith(INV) for p in items[0]['prob']):
        raise SystemExit('the rebuilt root itself would not pass the checker: %s' % items[0]['prob'])
    for it in items[1:]:
        fatal = [p for p in it['prob'] if p.startswith(FATAL)]
        inv = [p[len(INV):] for p in it['prob'] if p.startswith(INV)]
        if inv:
            # Apple's checker rejects the whole volume for such a folder. An empty one is simply dropped (nothing in
            # it to lose, and nothing is written into its cluster). One with files in it needs a decision first.
            if nkids[it['id']]:
                log('FOLDER WITH FILES HAS INVALID CONTENT: %s (%d entries) %s' % (it['path'], nkids[it['id']], inv))
                if strict:
                    raise SystemExit('stopping: a folder that holds files would fail the checker: ' + it['path'])
            else:
                fatal.append('empty folder with ' + inv[0])
        if any(a < sys_end for a, n in it.get('runs', [])):
            fatal.append('claims system clusters')
        if any(a + n > vol.ncl + 2 for a, n in it.get('runs', [])):
            fatal.append('runs past the end of the volume')
        if fatal:
            for j in descendants(items, [it['id']]):
                dead.add(j)
            why[it['id']] = '; '.join(fatal)

    def rank(it):
        if it['top'] in prefer:
            return 3
        if verified is not None and it['kind'] == 'f' and (it['first'], it['size']) in verified:
            return 2
        return 1
    unresolved = []
    while True:
        ov = overlaps([it for it in items if it['id'] not in dead])
        if not ov:
            break
        for a, b in ov:
            for x in (a, b):
                if items[x]['kind'] == 'd' and items[x]['first'] in synth:
                    raise SystemExit('a spare cluster picked for a new folder is in use: %d' % items[x]['first'])
        progress = False
        unresolved = []
        for a, b in ov:
            if a in dead or b in dead:
                continue
            ra, rb = rank(items[a]), rank(items[b])
            if ra == rb:
                in_zone = zone is not None and all(min(x for x, _ in items[i]['runs']) >= zone for i in (a, b))
                if ra == 1 and in_zone:          # two unverified files in the part of the disk that lost its records: trust neither
                    for i, o in ((a, b), (b, a)):
                        for j in descendants(items, [i]):
                            dead.add(j)
                        why[i] = 'collides with %s, neither was verified' % items[o]['path']
                    progress = True
                    continue
                unresolved.append((a, b))
                continue
            loser, winner = (a, b) if ra < rb else (b, a)
            for j in descendants(items, [loser]):
                dead.add(j)
            why[loser] = 'overwritten by ' + items[winner]['path']
            progress = True
        if not progress:
            break
    if unresolved:
        log('UNRESOLVED overlaps (%d):' % len(unresolved))
        for a, b in unresolved[:40]:
            log('   %s  <->  %s' % (items[a]['path'], items[b]['path']))
        if strict:
            raise SystemExit('stopping: overlaps need a decision')

    # which entries to retire
    patch = Patch(vol)
    skip = set()
    retired = []
    for i in sorted(why):
        it = items[i]
        retired.append((it['path'], it['kind'], it['size'], why[i]))
        pf = items[it['parent']]['first']
        if it['parent'] == 0 or pf in synth:
            skip.add((pf, it['name']))
        elif it['parent'] not in dead:
            for o in it['ents']:
                cur = vol.rd(o, 1)[0]
                patch.poke(o, bytes([cur & 0x7F]))
    nroot = root_buf(skip)

    bm = build_bitmap(vol, items, dead, [(c, 1) for c in bm_cls] + [(up_first, 1)])
    old_bm = b''.join(vol.cl(c) for c in bm_cls)[:nbm]
    freed = bm_runs(bytes(a & ~b for a, b in zip(old_bm, bm)), vol.ncl)
    added = bm_runs(bytes(b & ~a for a, b in zip(old_bm, bm)), vol.ncl)

    for i, c in enumerate(rcls):
        patch.poke(vol.cloff(c), nroot[i * CL:(i + 1) * CL])
    for c in synth:
        patch.poke(vol.cloff(c), synth_buf(c, skip))
    patch.poke(vol.cloff(up_first), tbl + bytes(CL - len(tbl)))
    bmpad = bytes(bm) + bytes(nb * CL - nbm)
    for i, c in enumerate(bm_cls):
        patch.poke(vol.cloff(c), bmpad[i * CL:(i + 1) * CL])
    for c, v in fat_fix.items():
        patch.poke(vol.FAT_OFF + 4 * c, struct.pack('<I', v))
    used = sum(bin(x).count('1') for x in bm)
    patch.poke(106, struct.pack('<H', vol.flags & ~0x0002))
    patch.poke(112, bytes([min(100, used * 100 // vol.ncl)]))

    live_f = [it for it in items if it['kind'] == 'f' and it['id'] not in dead]
    rep = dict(folders=sum(1 for it in items if it['kind'] == 'd' and it['id'] not in dead),
               files=len(live_f), bytes=sum(it['size'] for it in live_f), retired=retired,
               freed=freed, added=added, used_clusters=used, fat_fix=fat_fix,
               hash_mismatch=sum(1 for it in items for p in it['prob'] if p == 'name hash differs'),
               new_folders={c: d['name'] for c, d in synth.items()},
               tops=[(n, struct.unpack_from('<I', s, 52)[0], struct.unpack_from('<Q', s, 56)[0], bool(s[33] & 2)) for n, s, _ in new_sets if (vol.root, n) not in skip])
    return patch, rep, items, dead


def pick_spare(vol, n):
    """n clusters for new folders: the highest-numbered ones that are free in the current bitmap and completely blank."""
    nbm = -(-vol.ncl // 8)
    bm = vol.rd(vol.cloff(2), nbm)
    out = []
    c = vol.ncl + 1
    blank = bytes(vol.CL)
    while len(out) < n and c > vol.root:
        if not (bm[(c - 2) >> 3] >> ((c - 2) & 7) & 1) and vol.cl(c) == blank:
            out.append(c)
        c -= 1
    return out
