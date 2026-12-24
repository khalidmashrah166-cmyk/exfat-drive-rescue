"""TEST ONLY: damage a copy of the healthy test image, rebuild it, run Apple's checker, mount it and compare every file."""
import sys, os, json, shutil, subprocess, hashlib, stat, unicodedata
N = lambda x: unicodedata.normalize('NFC', x)
from xf import *
from tree import *
import fix

S = sys.argv[1]
here = os.path.dirname(os.path.abspath(__file__))
good, bad, fixed = S + '/t_good.img', S + '/t_bad.img', S + '/t_fixed.img'


def sh(*a, check=True):
    r = subprocess.run(a, capture_output=True, text=True)
    if check and r.returncode:
        raise SystemExit('FAILED %s\n%s%s' % (a, r.stdout, r.stderr))
    return r


def attach(img, *opt):
    out = sh('hdiutil', 'attach', '-imagekey', 'diskimage-class=CRawDiskImage', *opt, img).stdout
    return out.split()[0]


def fsck(img):
    dev = attach(img, '-nomount', '-readonly')
    r = sh('fsck_exfat', '-n', dev.replace('/dev/disk', '/dev/rdisk'), check=False)
    sh('hdiutil', 'detach', dev)
    return r.returncode, (r.stdout + r.stderr).strip().splitlines()


shutil.copyfile(good, bad)
sh(sys.executable, here + '/damage.py', bad, S + '/info.json')
info = json.load(open(S + '/info.json'))
rc, out = fsck(bad)
print('checker on the damaged image: rc', rc, '|', ' / '.join(l for l in out if 'corrupt' in l or 'No ' in l or 'OK' in l))

v = Vol(bad)
tbl = open(here + '/upcase_apple.bin', 'rb').read()
up = expand_upcase(tbl)
# find orphaned folders the way scan.py does: any cluster that starts like a directory and is not already reachable
rbuf = v.cl(v.root)
claimed = set()
for it in walk(v, rbuf, [v.root], up):
    claimed.update(runs_clusters(it.get('runs', [])))
cands = {}
for c in range(v.root + 1, v.ncl + 2):
    if c in claimed:
        continue
    b = v.rd(v.cloff(c), 96)
    if (b[0] == 0x85 and 2 <= b[1] <= 18 and b[32] == 0xC0 and b[64] == 0xC1) or (b[0] == 0x05 and b[32] == 0x40 and b[64] == 0x41):
        ents = list(parse(v.cl(c)))
        if any(e['ok'] for e in ents):
            cands[c] = ents
ref = set(e['first'] for ents in cands.values() for e in ents if e['dir'])
tops = [dict(name=info['tops'].get(str(c), 'Unnamed folder (cluster %d)' % c), first=c) for c in sorted(cands) if c not in ref]
print('orphaned top-level folders found:', [(t['name'], t['first']) for t in tops])

# put one orphan back under two folders that no longer exist anywhere, like Backup C/Projects Archive
fill = [t for t in tops if t['name'] == 'fill']
tops = [t for t in tops if t['name'] != 'fill'] + [dict(name='Backup C', children=[dict(name='Projects Archive', children=fill)])]
man = {('Backup C/Projects Archive/' + k if k.startswith('fill/') else k): val for k, val in json.load(open(S + '/manifest0.json')).items()}
spare = fix.pick_spare(v, 2)
print('spare clusters for the two new folders:', spare)
patch, rep, items, dead = fix.build(v, tops, 'PRACTICE', tbl, prefer=('Cache', 'Newest Copy'), spare=spare)
ch, sha = patch.save(S + '/patch.pkl')
print('plan: %d folders, %d files, %.1f MB kept | retired %d | patch %d runs, %d bytes | sha %s' % (
    rep['folders'], rep['files'], rep['bytes'] / 1e6, len(rep['retired']), len(ch), sum(len(n) for _, _, n in ch), sha[:12]))
for r in rep['retired']:
    print('   retired:', r)
if info.get('expect_retired_folder'):
    print('   empty folder with stale data after its end marker was dropped:', any(r[0] == info['expect_retired_folder'] and r[1] == 'd' for r in rep['retired']))
print('   space that was marked used and becomes free:', rep['freed'])
print('   space newly marked used:', rep['added'][:6], '... %d runs' % len(rep['added']))
print('   name-hash mismatches:', rep['hash_mismatch'], '| FAT fixes:', rep['fat_fix'])

shutil.copyfile(bad, fixed)
print('applied:', apply_patch(fixed, S + '/patch.pkl'))
rc, out = fsck(fixed)
print('checker on the rebuilt image: rc', rc)
for l in out:
    print('   ', l)

# mount read-only and compare with what was written before the damage
mnt = S + '/mnt_fixed'
os.makedirs(mnt, exist_ok=True)
dev = attach(fixed, '-readonly', '-nobrowse', '-mountpoint', mnt)
okc = bad_c = miss = 0
mset = set(N(k) for k in man)
missing = []
for rel, (n, md5) in man.items():
    p = os.path.join(mnt, rel)
    if not os.path.isfile(p):
        miss += 1
        missing.append(rel)
        continue
    if hashlib.md5(open(p, 'rb').read()).hexdigest() == md5:
        okc += 1
    else:
        bad_c += 1
        print('   CONTENT DIFFERS', rel)
extra = []
for dp, dn, fn in os.walk(mnt):
    for f in fn:
        rel = os.path.relpath(os.path.join(dp, f), mnt)
        if N(rel) not in mset and not rel.startswith('.fseventsd') and not rel.startswith('.Spotlight'):
            extra.append(rel)
print('mounted volume name:', sh('diskutil', 'info', dev).stdout.split('Volume Name:')[1].split('\n')[0].strip())
print('files identical: %d | different: %d | missing: %d %s | unexpected: %s' % (okc, bad_c, miss, missing, extra[:5]))
print('expected to be missing:', sorted(info['expect_lost']) == sorted(missing))
sh('hdiutil', 'detach', dev)

# use the rebuilt volume: mount it writable, add files, check again, confirm nothing old was touched
rw = S + '/t_rw.img'
shutil.copyfile(fixed, rw)
mnt2 = S + '/mnt_rw'
os.makedirs(mnt2, exist_ok=True)
dev = attach(rw, '-nobrowse', '-mountpoint', mnt2)
import random
rnd = random.Random(7)
for i in range(30):
    os.makedirs(mnt2 + '/new stuff/sub%d' % (i % 3), exist_ok=True)
    open(mnt2 + '/new stuff/sub%d/n%02d.bin' % (i % 3, i), 'wb').write(rnd.randbytes(700000))
os.sync()
sh('hdiutil', 'detach', dev)
rc, out = fsck(rw)
print('after writing 30 new files to the rebuilt volume, checker rc', rc, '|', out[-1])
dev = attach(rw, '-readonly', '-nobrowse', '-mountpoint', mnt2)
same = sum(1 for rel, (n, md5) in man.items() if os.path.isfile(os.path.join(mnt2, rel)) and hashlib.md5(open(os.path.join(mnt2, rel), 'rb').read()).hexdigest() == md5)
print('old files still identical after the new writes: %d of %d that were kept' % (same, okc))
sh('hdiutil', 'detach', dev)

# undo: put the damaged state back and prove it is byte-identical
print('undo:', apply_patch(fixed, S + '/patch.pkl', reverse=True))
h = lambda p: hashlib.md5(open(p, 'rb').read()).hexdigest()
print('after undo the image equals the damaged one:', h(fixed) == h(bad))
