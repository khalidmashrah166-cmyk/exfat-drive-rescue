"""Read-only. names.json -> jobs.json (every file to copy off, for recover.py) and spec.json (for dryrun.py).

  EXFAT_DEV=/dev/rdiskNsM build_jobs.py <volume label, at most 11 characters>

Files whose cluster map is incomplete are listed in broken.json instead: a plain copy of them would be wrong."""
import sys, os, json
from xf import *
from tree import *
import exfat
label = sys.argv[1]
assert len(label) <= 11
v = Vol(os.environ['EXFAT_DEV'])
names = json.load(open('names.json'))
root = v.cl(v.root)
surv = [e for e in parse(root) if e['ok']]
up = expand_upcase(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'upcase_apple.bin'), 'rb').read())
import fix
buf = b''.join(e['raw'] for e in surv)
for c, n in names.items():
    x = fix.top_extent(v, int(c))
    if x['note']: print('NOTE', n, x['note'])
    buf += make_set(n, up, int(c), x['nclus'] * v.CL, x['nofat'], True, fix.newest_times(v, int(c)))
buf += bytes(-len(buf) % v.CL or v.CL)
jobs, broken = [], []
for it in walk(v, buf, [v.root])[1:]:
    if it['kind'] != 'f': continue
    j = dict(rel=it['path'].lstrip('/'), first=it['first'], size=it['size'], nofat=int(it['nofat']))
    import struct
    j['mtime'] = exfat.ts(struct.unpack_from('<I', it['times'], 4)[0])
    if it['prob']: j['why'] = it['prob']; broken.append(j)
    else: jobs.append(j)
jobs.sort(key=lambda j: j['first'])
json.dump(jobs, open('jobs.json', 'w')); json.dump(broken, open('broken.json', 'w'), indent=1)
here = os.getcwd()
spec = dict(serial=hex(v.serial), label=label, prefer=[e['name'] for e in surv], verified_jobs=here + '/jobs.json', index_db=here + '/index.db',
            skip_tops=[], tops=[dict(name=n, first=int(c)) for c, n in names.items()])
json.dump(spec, open('spec.json', 'w'), indent=1, ensure_ascii=False)
print('jobs.json: %d files, %.1f GB | broken.json: %d files | spec.json: %d folders to re-attach' % (len(jobs), sum(j['size'] for j in jobs) / 1e9, len(broken), len(names)))
