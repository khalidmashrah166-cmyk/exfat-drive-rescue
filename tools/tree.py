"""Walk a directory tree on an exFAT volume from a list of top-level folders and account for every cluster."""
from xf import *


def read_dir(vol, first, size, nofat):
    ov = getattr(vol, 'overlay', None)
    if ov and first in ov:                       # a folder that only exists in the plan so far
        return [first], True, ov[first]
    runs, ok = vol.extent(first, size, nofat)
    cls = list(runs_clusters(runs))
    return cls, ok, b''.join(vol.cl(a, n) for a, n in runs)


def walk(vol, root_buf, root_cls, up=None):
    """Walk the whole tree starting from a root directory buffer (which may be a proposed one, not yet on disk).
    Returns items: one dict per folder/file with its clusters, where its entry set sits on disk, and problems.
    items[0] is the root."""
    CL = vol.CL
    items = [dict(id=0, kind='d', name='', path='', parent=None, first=vol.root, size=len(root_cls) * CL, nofat=False,
                  ents=[], ok=True, top='', prob=[], runs=to_runs(root_cls))]
    stack = [items[0]]
    seen_dirs = {}
    while stack:
        d = stack.pop()
        if d['id'] == 0:
            cls, ok, buf = list(root_cls), True, root_buf
        elif d['first'] in seen_dirs:
            d['prob'].append('same folder cluster as ' + items[seen_dirs[d['first']]]['path'])
            d['runs'] = []
            continue
        else:
            cls, ok, buf = read_dir(vol, d['first'], d['size'], d['nofat'])
            d['runs'] = to_runs(cls)
            if not ok:
                d['prob'].append('folder chain incomplete')
                continue
        seen_dirs[d['first']] = d['id']
        bad = dir_problems(buf, d['id'] == 0)
        if bad:
            d['prob'].append('folder content invalid: ' + bad)
        for e in parse(buf):
            ents = [vol.cloff(cls[(e['pos'] + 32 * k) // CL]) + (e['pos'] + 32 * k) % CL for k in range(e['sc'] + 1)]
            it = dict(id=len(items), kind='d' if e['dir'] else 'f', name=e['name'], path=d['path'] + '/' + e['name'],
                      parent=d['id'], first=e['first'], size=e['size'], nofat=e['nofat'], ents=ents, ok=e['ok'],
                      top=d['top'] or e['name'], prob=[], times=e['raw'][8:25])
            if not e['ok']:
                it['prob'].append('entry checksum bad')
            if up is not None and name_hash(e['name'], up) != e['nhash']:
                it['prob'].append('name hash differs')
            items.append(it)
            if e['dir']:
                if e['ok'] and e['size'] > 0 and e['size'] % CL == 0:
                    stack.append(it)
                else:
                    it['runs'] = []
                    it['prob'].append('folder entry unusable')
            else:
                runs, okx = vol.extent(e['first'], e['size'], e['nofat'])
                it['runs'] = runs
                if not okx:
                    it['prob'].append('chain incomplete (%d of %d clusters)' % (sum(n for _, n in runs), -(-e['size'] // CL)))
    return items


def overlaps(items):
    """Pairs of items whose clusters collide."""
    ev = []
    for it in items:
        for a, n in it.get('runs', []):
            ev.append((a, a + n, it['id']))
    ev.sort()
    out = set()
    active = []      # (end, id)
    for a, b, i in ev:
        active = [(e, j) for e, j in active if e > a]
        for e, j in active:
            if j != i:
                out.add((min(i, j), max(i, j)))
        active.append((b, i))
    return sorted(out)


def descendants(items, ids):
    kids = {}
    for it in items:
        kids.setdefault(it['parent'], []).append(it['id'])
    out = set()
    st = list(ids)
    while st:
        i = st.pop()
        if i in out:
            continue
        out.add(i)
        st.extend(kids.get(i, []))
    return out


def build_bitmap(vol, items, dead, extra_runs):
    bm = bytearray(-(-vol.ncl // 8))

    def setrun(a, n):
        for c in range(a, a + n):
            c -= 2
            bm[c >> 3] |= 1 << (c & 7)
    for a, n in extra_runs:
        setrun(a, n)
    for it in items:
        if it['id'] in dead:
            continue
        for a, n in it.get('runs', []):
            setrun(a, n)
    return bm


def bm_runs(bm, ncl):
    """Runs of set bits as (first cluster, count)."""
    runs = []
    c = 0
    n = ncl
    while c < n:
        byte = bm[c >> 3]
        if byte == 0 and c & 7 == 0:
            c += 8
            continue
        if byte >> (c & 7) & 1:
            s = c
            while c < n and bm[c >> 3] >> (c & 7) & 1:
                c += 1
            runs.append((s + 2, c - s))
        else:
            c += 1
    return runs
