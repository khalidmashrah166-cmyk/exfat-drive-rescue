"""After the rebuild is written: read-only proof on the real, mounted drive.

  verify_mounted.py <raw device> <mount point> <plan.json> <outdir> <jobs.json> <recover_log.jsonl>

1. Walks the folder tree straight off the raw device (my parser) and through the mount (Apple's driver) and
   compares both with the approved plan.
2. Finds every rescued file (jobs.json) in the rebuilt tree by its first cluster + size, reads it through
   the mount and compares its md5 with the md5 taken when it was rescued (recover_log.jsonl).
Opens everything read-only."""
import sys, os, json, hashlib, collections, time, unicodedata
from concurrent.futures import ThreadPoolExecutor
here = os.path.dirname(os.path.abspath(__file__))
from xf import *
from tree import *
import fix

dev, mnt, planf, out, jobsf, copylog = sys.argv[1:7]
N = lambda x: unicodedata.normalize('NFC', x)
MACMAP = {0xF020: '"', 0xF021: '*', 0xF022: ':', 0xF023: '<', 0xF024: '>', 0xF025: '?', 0xF026: '\\', 0xF027: '|', 0xF028: ' ', 0xF029: '.'}
MACMAP.update({0xF000 + i: chr(i) for i in range(1, 32)})
MAC = lambda x: x.translate(MACMAP)
logf = open(out + '/verify_mounted.log', 'a')


def log(*a):
    s = ' '.join(str(x) for x in a)
    print(time.strftime('%H:%M:%S'), s, flush=True)
    logf.write(time.strftime('%H:%M:%S ') + s + '\n')
    logf.flush()


log('=== verify', time.strftime('%Y-%m-%d'), dev, mnt)
st = os.statvfs(mnt)
assert st.f_flag & os.ST_RDONLY, 'mount is not read-only'

# 1a. tree straight off the device
v = Vol(dev)
rcls, rok = fix.chain_all(v, v.root)
rbuf = b''.join(v.cl(c) for c in rcls)
items = walk(v, rbuf, rcls)
prob = [(it['path'], it['prob']) for it in items if it['prob']]
raw = {N(MAC(it['path'].lstrip('/'))): (it['kind'], it['size']) for it in items[1:]}
log('raw device: root chain clean %s, %d folders, %d files, %.1f GB | entries with problems: %d' % (
    rok, sum(1 for it in items[1:] if it['kind'] == 'd'), sum(1 for it in items if it['kind'] == 'f'),
    sum(it['size'] for it in items if it['kind'] == 'f') / 1e9, len(prob)))
for p in prob[:10]:
    log('    ?', p)
ov = overlaps(items)
log('raw device: pairs of files/folders sharing clusters:', len(ov))

# 1b. tree through the mount
seen = {}
real = {}
for dp, dn, fn in os.walk(mnt):
    for x in dn:
        seen[N(os.path.relpath(os.path.join(dp, x), mnt))] = ('d', None)
    for x in fn:
        p = os.path.join(dp, x)
        k = N(os.path.relpath(p, mnt))
        seen[k] = ('f', os.lstat(p).st_size)
        real[k] = p
sysn = ('.fseventsd', '.Spotlight-V100', '.Trashes', '.TemporaryItems')
seen = {k: val for k, val in seen.items() if not k.startswith(sysn)}
plan = json.load(open(planf))
live = {k: tuple(val) for k, val in plan['live']}


def cmp(name, a, b):
    missing = [k for k in a if k not in b]
    extra = [k for k in b if k not in a]
    wrong = [k for k, (kind, size) in a.items() if k in b and kind == 'f' and b[k][1] != size]
    log('%s: %d entries | missing %d | extra %d | wrong size %d' % (name, len(b), len(missing), len(extra), len(wrong)))
    for k in (missing + extra + wrong)[:10]:
        log('    ?', k)
    return not (missing or extra or wrong)


ok_tree = cmp('plan vs raw device tree', live, raw) & cmp('plan vs mounted tree', live, seen)
log('top level:', sorted(x for x in os.listdir(mnt) if not x.startswith(sysn)))

# 2. rescued files: md5 through the mount vs md5 taken at rescue time
want = {}
for fn in (copylog,):
    for line in open(fn):
        r = json.loads(line)
        if r.get('md5'):
            want[r['rel']] = r['md5']
jobs = json.load(open(jobsf))
bykey = collections.defaultdict(list)
for it in items[1:]:
    if it['kind'] == 'f':
        bykey[(it['first'], it['size'])].append(N(MAC(it['path'].lstrip('/'))))
todo, notfound, nomd5 = [], [], []
used = set()
for j in jobs:
    cands = [p for p in bykey.get((j['first'], j['size']), []) if p not in used]
    base = N(MAC(os.path.basename(j['rel'])))
    same = [p for p in cands if os.path.basename(p) == base]
    pick = (same or cands or [None])[0]
    if pick is None or pick not in real:
        notfound.append(j['rel'])
        continue
    if j['rel'] not in want:
        nomd5.append(j['rel'])
        continue
    used.add(pick)
    todo.append((j['rel'], pick, j['size'], want[j['rel']]))
log('rescued files: %d jobs | found in the rebuilt tree %d (%.1f GB) | not in the tree %d | no md5 on record %d' % (
    len(jobs), len(todo), sum(t[2] for t in todo) / 1e9, len(notfound), len(nomd5)))
for r in notfound[:10]:
    log('    not in the tree:', r[-120:])
renamed = sum(1 for rel, pick, _, _ in todo if N(MAC(os.path.basename(rel))) != os.path.basename(pick))
log('of those, file name differs from the rescued copy:', renamed)


def md5(t):
    rel, pick, size, w = t
    h = hashlib.md5()
    n = 0
    try:
        with open(real[pick], 'rb') as f:
            for b in iter(lambda: f.read(8 << 20), b''):
                h.update(b)
                n += len(b)
        return t, n, h.hexdigest(), None
    except Exception as e:
        return t, n, None, repr(e)


t0 = time.time()
res = open(out + '/verify_mounted.jsonl', 'w')
same = diff = err = 0
nbytes = 0
bad = []
todo.sort(key=lambda t: t[1])
with ThreadPoolExecutor(4) as ex:
    for k, (t, n, m, e) in enumerate(ex.map(md5, todo), 1):
        nbytes += n
        if e:
            err += 1
            bad.append((t[1], 'read error ' + e))
        elif m == t[3] and n == t[2]:
            same += 1
        else:
            diff += 1
            bad.append((t[1], 'md5 %s, at rescue %s, %d of %d bytes' % (m, t[3], n, t[2])))
        res.write(json.dumps(dict(rel=t[0], path=t[1], size=n, md5=m, want=t[3], err=e)) + '\n')
        if k % 3000 == 0:
            log('   %d / %d files, %.1f GB, %.0f MB/s' % (k, len(todo), nbytes / 1e9, nbytes / 1e6 / max(time.time() - t0, 1)))
res.close()
log('MD5 through the mount vs rescue: identical %d | different %d | read errors %d | %.1f GB in %.1f min' % (
    same, diff, err, nbytes / 1e9, (time.time() - t0) / 60))
for b in bad[:20]:
    log('    ?', b)
okall = ok_tree and not prob and not ov and diff == 0 and err == 0
json.dump(dict(tree_ok=ok_tree, problems=prob[:50], overlaps=len(ov), jobs=len(jobs), found=len(todo), notfound=notfound,
               identical=same, different=diff, read_errors=err, bad=bad[:200], bytes=nbytes), open(out + '/verify_mounted_result.json', 'w'), indent=1)
log('VERIFY', 'PASSED' if okall else 'FAILED')
