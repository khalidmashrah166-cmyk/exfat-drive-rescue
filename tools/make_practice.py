"""Make a small healthy exFAT image with made-up files for selftest.py. Touches no real drive.
  make_practice.py <empty scratch folder outside Downloads/Documents/Desktop>
Also saves this Mac's standard exFAT up-case table as upcase_apple.bin next to the tools; the rebuild needs it."""
import sys, os, json, subprocess, random, hashlib
S = os.path.abspath(sys.argv[1]); os.makedirs(S, exist_ok=True)
here = os.path.dirname(os.path.abspath(__file__))
img = S + '/t_good.img'; mnt = S + '/mnt'; os.makedirs(mnt, exist_ok=True)
assert not os.path.exists(img), 'already there: ' + img
sh = lambda *a: subprocess.run(a, check=True, capture_output=True, text=True).stdout
with open(img, 'wb') as f: f.truncate(1 << 30)
raw = ('hdiutil', 'attach', '-imagekey', 'diskimage-class=CRawDiskImage')
d = sh(*raw, '-nomount', img).split()[0]
try: sh('newfs_exfat', '-v', 'PRACTICE', '-b', '262144', d.replace('/dev/disk', '/dev/rdisk'))
finally: sh('hdiutil', 'detach', d)
from xf import *
v = Vol(img); b = v.cl(v.root)
e = next(b[i:i + 32] for i in range(0, 4096, 32) if b[i] == 0x82)
c, n = struct.unpack_from('<I', e, 20)[0], struct.unpack_from('<Q', e, 24)[0]
open(here + '/upcase_apple.bin', 'wb').write(v.cl(c)[:n]); os.close(v.fd)
d = sh(*raw, '-nobrowse', '-mountpoint', mnt, img).split()[0]
rnd = random.Random(1); man = {}
def put(rel, size):
    p = os.path.join(mnt, rel); os.makedirs(os.path.dirname(p), exist_ok=True)
    data = rnd.randbytes(size); open(p, 'wb').write(data); man[rel] = [size, hashlib.md5(data).hexdigest()]
try:
    for j in range(3):
        put('PROJECTS/client/job %d/clip%d.mp4' % (j, j), 787666); put('PROJECTS/client/job %d/notes \u2014 caf\u00e9 \u00f1 \U0001f3a5.txt' % j, 900)
    for i in range(3000): put('PROJECTS/many/a file with a fairly long name so the folder needs two clusters %04d.txt' % i, 40)
    put('PROJECTS/empty.txt', 0)
    for i in range(6): put('Backup A/Downloads/pic_%d.jpg' % i, 300000)
    for i in range(10): put('fill/f%02d.bin' % i, 600000)
    put('loose root file.bin', 5000)
    put('Backup B/loose files/keep.jpg', 50000)
    # two files grown in turns, so that their pieces interleave and they need a FAT chain
    parts = {k: b'' for k in ('FRAG1.mov', 'FRAG2.mov')}
    fh = {k: open(mnt + '/Backup B/loose files/' + k, 'wb', buffering=0) for k in parts}
    for _ in range(12):
        for k in parts:
            x = rnd.randbytes(262144); fh[k].write(x); os.fsync(fh[k].fileno()); parts[k] += x
    for k in parts: fh[k].close(); man['Backup B/loose files/' + k] = [len(parts[k]), hashlib.md5(parts[k]).hexdigest()]
    for i in range(3): put('Cache/c%d.bin' % i, 200000)
    for i in range(4): put('Newest Copy/C%d.MP4' % (1000 + i), 2000000)
    os.sync()
finally: sh('hdiutil', 'detach', d)
json.dump(man, open(S + '/manifest0.json', 'w'))
v = Vol(img); r = [v.cl(v.root)]
from tree import walk
fr = [i for i in walk(v, r[0], [v.root]) if i['name'] == 'FRAG2.mov'][0]
assert not fr['nofat'] and len(fr['runs']) > 1, 'FRAG2.mov did not come out fragmented; delete the folder and try again'
print('practice image ready:', img, '|', len(man), 'files')
