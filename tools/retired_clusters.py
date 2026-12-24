"""Read-only. For every record the rebuild retires, list the clusters its (partial) chain still points at and say what
happens to each after the rebuild: released by the bitmap change (savefreed.py copies those), owned by a live file,
or free both before and after (nothing would copy those, so they are written out as extra runs for savefreed.py).

  retired_clusters.py <device> <outdir with plan.json> <spec.json> [more cluster lists .json ...]
Writes <outdir>/retired_clusters.json and <outdir>/extra_runs.json.
"""
import sys, os, json
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from xf import *
from tree import *
import fix

dev, out, specf = sys.argv[1:4]
more = sys.argv[4:]
spec = json.load(open(specf))
plan = json.load(open(out + '/plan.json'))
here = os.path.dirname(os.path.abspath(__file__))
tbl = open(here + '/upcase_apple.bin', 'rb').read()
v = Vol(dev)
assert v.serial == int(spec['serial'], 16)
verified = set((j['first'], j['size']) for j in json.load(open(spec['verified_jobs'])))


def count_new(specs):
    return sum(1 + count_new(t['children']) for t in specs if 'children' in t)


spare = fix.pick_spare(v, count_new(spec['tops']))
patch, rep, items, dead = fix.build(v, spec['tops'], spec['label'], tbl, log=lambda *a: None, strict=True,
                                    prefer=tuple(spec['prefer']), verified=verified, spare=spare, zone=spec.get('zone_start'))
ch, sha = patch.changes(), None
import hashlib, struct
h = hashlib.sha256()
for o, a, b in ch:
    h.update(struct.pack('<Q', o) + a + b)
assert h.hexdigest() == plan['sha'], 'the drive no longer gives the plan that passed the dry run'

nbm = -(-v.ncl // 8)
old = v.rd(v.cloff(2), nbm)
new = bytearray(nbm)
live = set()
for it in items:
    if it['id'] not in dead:
        for a, n in it.get('runs', []):
            live.update(range(a, a + n))
freed = set()
for a, n in plan['rep']['freed']:
    freed.update(range(a, a + n))
bit = lambda bm, c: bm[(c - 2) >> 3] >> ((c - 2) & 7) & 1
by = {it['path']: it for it in items}
res = []
extra = set()
print('%-9s %-9s %-9s %-9s  %s' % ('clusters', 'released', 'live-own', 'free-both', 'record'))
for path, kind, size, why in plan['rep']['retired']:
    it = by[path]
    cs = [c for a, n in it.get('runs', []) for c in range(a, a + n)]
    rel = [c for c in cs if c in freed]
    own = [c for c in cs if c in live]
    fb = [c for c in cs if c not in freed and c not in live]
    assert all(not bit(old, c) for c in fb)
    res.append(dict(path=path, kind=kind, size=size, why=why, first=it['first'], runs=it.get('runs', []),
                    released=len(rel), live_owned=len(own), free_both=len(fb)))
    print('%-9d %-9d %-9d %-9d  %s' % (len(cs), len(rel), len(own), len(fb), path[-70:]))
    extra.update(fb)
for f in more:                                   # e.g. pieces of a broken file found some other way
    cs = json.load(open(f))
    fb = [c for c in cs if c not in freed and c not in live]
    print('%-9d %-9d %-9d %-9d  %s' % (len(cs), sum(c in freed for c in cs), sum(c in live for c in cs), len(fb), os.path.basename(f)))
    extra.update(fb)
json.dump(res, open(out + '/retired_clusters.json', 'w'), indent=1)
runs = to_runs(sorted(extra))
json.dump(dict(plan_sha=plan['sha'], runs=runs), open(out + '/extra_runs.json', 'w'))
print('extra runs (free before and after, would not be copied otherwise): %d runs, %d clusters, %.2f GB' % (
    len(runs), len(extra), len(extra) * v.CL / 1e9))
