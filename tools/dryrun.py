"""Dry run of the root rebuild. Opens the drive READ-ONLY.

  dryrun.py <device> <outdir> <spec.json> [mount point outside Downloads/Documents/Desktop]

1. Copies every metadata block the plan looks at into a sparse stand-in image (<outdir>/standin.img).
2. Plans the rebuild and saves it as <outdir>/patch.pkl (old bytes + new bytes for every sector it would change).
3. Proves the stand-in is faithful: planning again from the image alone must give the identical patch.
4. Applies the patch to the IMAGE, runs Apple's fsck_exfat on it, mounts it read-only and compares the folder
   tree it shows with the plan.
Nothing is written to the drive."""
import sys, os, json, subprocess, time, unicodedata, sqlite3
from xf import *
from tree import *
import fix

dev, out, specf = sys.argv[1:4]
spec = json.load(open(specf))
os.makedirs(out, exist_ok=True)
here = os.path.dirname(os.path.abspath(__file__))
tbl = open(here + '/upcase_apple.bin', 'rb').read()
img = out + '/standin.img'
N = lambda x: unicodedata.normalize('NFC', x)
# macOS stores characters exFAT does not allow as private-use code points and shows them translated back
# (a colon, a trailing space or dot, and so on). Translate plan names the same way before comparing with a mounted tree.
MACMAP = {0xF020: '"', 0xF021: '*', 0xF022: ':', 0xF023: '<', 0xF024: '>', 0xF025: '?', 0xF026: '\\', 0xF027: '|', 0xF028: ' ', 0xF029: '.'}
MACMAP.update({0xF000 + i: chr(i) for i in range(1, 32)})
MAC = lambda x: x.translate(MACMAP)
logf = open(out + '/dryrun.log', 'a')


def log(*a):
    s = ' '.join(str(x) for x in a)
    print(s, flush=True)
    logf.write(s + '\n')
    logf.flush()


def sh(*a, check=True):
    r = subprocess.run(a, capture_output=True, text=True)
    if check and r.returncode:
        raise SystemExit('FAILED %s\n%s%s' % (a, r.stdout, r.stderr))
    return r


log('=== dry run', time.strftime('%Y-%m-%d %H:%M:%S'), dev)
if os.path.exists(img):
    os.remove(img)
mfd = os.open(img, os.O_RDWR | os.O_CREAT, 0o600)
v = Vol(dev, write=False, mirror=mfd)
assert v.serial == int(spec['serial'], 16), 'this is not the expected volume (serial %x)' % v.serial
os.ftruncate(mfd, v.vol_len * 512)
v.rd(0, 24 * 512)                       # both boot regions
v.F                                      # whole FAT
log('volume serial %x, %d clusters of %d KiB, root at cluster %d, flags %d' % (v.serial, v.ncl, v.CL // 1024, v.root, v.flags))

verified = None
if spec.get('verified_jobs'):
    verified = set((j['first'], j['size']) for j in json.load(open(spec['verified_jobs'])))
    log('files already rescued and verified:', len(verified))


def count_new(specs):
    return sum(1 + count_new(t['children']) for t in specs if 'children' in t)


spare = fix.pick_spare(v, count_new(spec['tops']))
log('blank spare clusters for new folders:', spare)
kw = dict(prefer=tuple(spec['prefer']), verified=verified, spare=spare, zone=spec.get('zone_start'))
patch, rep, items, dead = fix.build(v, spec['tops'], spec['label'], tbl, log=log, strict=True, **kw)
ch, sha = patch.save(out + '/patch.pkl')
live = {N(MAC(it['path'].lstrip('/'))): (it['kind'], it['size']) for it in items[1:] if it['id'] not in dead}
log('PLAN: %d folders, %d files, %.1f GB stay | %d records retired | patch: %d runs, %d bytes | sha256 %s' % (
    rep['folders'], rep['files'], rep['bytes'] / 1e9, len(rep['retired']), len(ch), sum(len(n) for _, _, n in ch), sha))
log('top-level folders re-attached:')
for n, first, size, nofat in rep['tops']:
    sub = [it for it in items if it['top'] == n and it['id'] not in dead and it['kind'] == 'f']
    log('   %-62s %6d files %9.2f GB' % (n, len(sub), sum(it['size'] for it in sub) / 1e9))
log('retired records (file data already overwritten or chain lost):')
for p, k, size, why in rep['retired']:
    log('   %s %10.1f MB  %s  [%s]' % (k, size / 1e6, p, why))
cl_gb = v.CL / 1e9
log('space marked used today that becomes free: %d runs, %.2f GB' % (len(rep['freed']), sum(n for _, n in rep['freed']) * cl_gb))
for a, n in sorted(rep['freed'], key=lambda r: -r[1])[:25]:
    log('   clusters %d..%d (%.3f GB)' % (a, a + n - 1, n * cl_gb))
log('space newly marked used: %d runs, %.2f GB' % (len(rep['added']), sum(n for _, n in rep['added']) * cl_gb))
log('name-hash mismatches against the Mac up-case table: %d | FAT entries fixed: %s' % (rep['hash_mismatch'], rep['fat_fix']))
json.dump(dict(rep=rep, sha=sha, live=sorted(live.items())), open(out + '/plan.json', 'w'))

if verified:
    have = set((it['first'], it['size']) for it in items if it['kind'] == 'f' and it['id'] not in dead)
    jobs = json.load(open(spec['verified_jobs']))
    lostj = [j for j in jobs if (j['first'], j['size']) not in have]
    log('rescued files that are back in the rebuilt tree: %d of %d' % (len(jobs) - len(lostj), len(jobs)))
    for j in lostj[:15]:
        log('    not re-attached:', j['rel'][-110:])

if spec.get('index_db'):                 # every folder the earlier scan found should be reached or deliberately left out
    db = sqlite3.connect('file:%s?mode=ro' % spec['index_db'], uri=True)
    reached = set(it['first'] for it in items if it['kind'] == 'd' and it['id'] not in dead)
    known = [r[0] for r in db.execute('select first from dirs')]
    miss = [c for c in known if c not in reached]
    skipset = set()
    for c in spec.get('skip_tops', []):
        skipset.update(r[0] for r in db.execute('with recursive t(c) as (select ? union select d.first from dirs d join t on d.parent=t.c) select c from t', (c,)))
    dropped = set(it['first'] for it in items if it['kind'] == 'd' and it['id'] in dead)     # listed above under retired records
    unexplained = [c for c in miss if c not in skipset and c not in dropped]
    log('folders known from the scan: %d | reached: %d | deliberately left out (system folders): %d | dropped (listed above): %d | NOT reached and unexplained: %d %s' % (
        len(known), len(known) - len(miss), len([c for c in miss if c in skipset]), len([c for c in miss if c in dropped and c not in skipset]), len(unexplained), unexplained[:20]))

# faithful stand-in? plan again from the image alone
os.fsync(mfd)
v2 = Vol(img)
p2, rep2, items2, dead2 = fix.build(v2, spec['tops'], spec['label'], tbl, log=lambda *a: None, strict=True, **kw)
tmp = out + '/patch_from_image.pkl'
ch2, sha2 = p2.save(tmp)
log('plan from the stand-in image alone gives the identical patch:', sha2 == sha)
assert sha2 == sha
os.remove(tmp)
os.close(v2.fd)

n, nbytes = apply_patch(img, out + '/patch.pkl')
log('applied to the STAND-IN IMAGE only: %d runs, %d bytes' % (n, nbytes))
d = sh('hdiutil', 'attach', '-imagekey', 'diskimage-class=CRawDiskImage', '-nomount', '-readonly', img).stdout.split()[0]
r = sh('fsck_exfat', '-n', d.replace('/dev/disk', '/dev/rdisk'), check=False)
sh('hdiutil', 'detach', d)
log("Apple's fsck_exfat on the rebuilt stand-in: exit code", r.returncode)
for l in (r.stdout + r.stderr).strip().splitlines():
    log('   ', l)

# macOS refuses to mount onto a folder inside Downloads/Documents/Desktop, so the mount point lives in a temp folder
import tempfile
mnt = sys.argv[4] if len(sys.argv) > 4 else tempfile.mkdtemp(prefix='exfat_standin_')
os.makedirs(mnt, exist_ok=True)
d = sh('hdiutil', 'attach', '-imagekey', 'diskimage-class=CRawDiskImage', '-readonly', '-nobrowse', '-mountpoint', mnt, img).stdout.split()[0]
try:
    seen = {}
    for dp, dn, fn in os.walk(mnt):
        for x in dn:
            seen[N(os.path.relpath(os.path.join(dp, x), mnt))] = ('d', None)
        for x in fn:
            p = os.path.join(dp, x)
            seen[N(os.path.relpath(p, mnt))] = ('f', os.lstat(p).st_size)
    sysn = ('.fseventsd', '.Spotlight-V100', '.Trashes', '.TemporaryItems')
    seen = {k: val for k, val in seen.items() if not k.startswith(sysn)}
    missing = [k for k in live if k not in seen]
    extra = [k for k in seen if k not in live]
    wrong = [k for k, (kind, size) in live.items() if k in seen and kind == 'f' and seen[k][1] != size]
    log('mounted read-only as "%s": %d folders and files shown | missing from the plan: %d | not in the plan: %d | wrong size: %d' % (
        sh('diskutil', 'info', d).stdout.split('Volume Name:')[1].split('\n')[0].strip(), len(seen), len(missing), len(extra), len(wrong)))
    for k in (missing + extra + wrong)[:15]:
        log('    ?', k)
    log('top level as Finder would show it:', sorted(x for x in os.listdir(mnt) if not x.startswith(sysn)))
finally:
    sh('hdiutil', 'detach', d)
ok = r.returncode == 0 and not missing and not extra and not wrong
log('DRY RUN', 'PASSED' if ok else 'FAILED')
