"""TEST ONLY: break a healthy test image the way a real drive broke. Refuses anything that is not a plain file."""
import sys, os, stat, struct, json
from xf import *
from tree import *

path = sys.argv[1]
assert stat.S_ISREG(os.stat(path).st_mode), 'test images only'
v = Vol(path, write=True)
CL = v.CL
tbl = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'upcase_apple.bin'), 'rb').read()
up = expand_upcase(tbl)
rbuf = v.cl(v.root)
items = walk(v, rbuf, [v.root], up)
by = {it['path']: it for it in items}
info = dict(tops={it['first']: it['name'] for it in items if it['parent'] == 0 and it['kind'] == 'd'})

# 1. root: only the two folders written last survive
keep = b''.join(e['raw'] for e in parse(rbuf) if e['name'] in ('Cache', 'Newest Copy'))
os.pwrite(v.fd, keep + bytes(CL - len(keep)), v.cloff(v.root))
# 2. up-case table blank
os.pwrite(v.fd, bytes(CL), v.cloff(3))
# 3. stale allocation records: a fragmented file loses its FAT chain, and the bitmap forgets a whole backup
frag = by['/Backup B/loose files/FRAG2.mov']
cs = list(runs_clusters(frag['runs']))
for c in cs[3:]:
    os.pwrite(v.fd, struct.pack('<I', 0), v.FAT_OFF + 4 * c)
bm = bytearray(v.rd(v.cloff(2), -(-v.ncl // 8)))
for it in items:
    if it['path'].startswith('/Backup B') or it['path'].startswith('/Newest Copy'):
        for c in runs_clusters(it['runs']):
            bm[(c - 2) >> 3] &= ~(1 << ((c - 2) & 7))
os.pwrite(v.fd, bytes(bm) + bytes(512 - len(bm) % 512 if len(bm) % 512 else 0), v.cloff(2))
# 4. an older file was overwritten by the newest copy: its record now points into a clip of the newest copy
old = by['/Backup B/loose files/keep.jpg']
newest = by['/Newest Copy/C1002.MP4']
raw = bytearray(b''.join(v.rd(o, 32) for o in old['ents']))
struct.pack_into('<I', raw, 52, newest['first'] + 1)
struct.pack_into('<H', raw, 2, set_checksum(raw))
for k, o in enumerate(old['ents']):
    so = o // 512 * 512
    sec = bytearray(v.rd(so, 512))
    sec[o - so:o - so + 32] = raw[32 * k:32 * k + 32]
    os.pwrite(v.fd, bytes(sec), so)
# 6. (found on a real drive) an empty folder whose cluster still holds stale text after its end marker.
#    A driver stops at the end marker and never sees it; Apple's checker rejects the whole volume for it.
par = by['/Backup B/loose files']
pcl = list(runs_clusters(par['runs']))
pbuf = bytearray(b''.join(v.cl(c) for c in pcl))
eod = next(i for i in range(0, len(pbuf), 32) if pbuf[i] == 0)
bm2 = bytearray(v.rd(v.cloff(2), -(-v.ncl // 8)))
jc = next(c for c in range(v.root + 1, v.ncl - 40) if not (bm2[(c - 2) >> 3] >> ((c - 2) & 7) & 1) and v.cl(c) == bytes(CL))
gone = bytearray(make_set('old.xml', up, 0, 0, False, False))
gone[0], gone[32], gone[64] = 0x05, 0x40, 0x41                     # a deleted entry, as on the real drive
junk = bytearray(CL)
junk[:len(gone)] = gone
text = (b'0260 stale profile text \xe2\x80\x94 left from an older file\r\n' * 2000)[:80000]
junk[8192:8192 + len(text)] = text
os.pwrite(v.fd, bytes(junk), v.cloff(jc))
st = make_set('stale tail', up, jc, CL, True, True)
assert eod + len(st) <= len(pbuf) - 32
pbuf[eod:eod + len(st)] = st
for k, c in enumerate(pcl):
    os.pwrite(v.fd, bytes(pbuf[k * CL:(k + 1) * CL]), v.cloff(c))
bm2[(jc - 2) >> 3] |= 1 << ((jc - 2) & 7)
os.pwrite(v.fd, bytes(bm2) + bytes(512 - len(bm2) % 512 if len(bm2) % 512 else 0), v.cloff(2))
info['expect_retired_folder'] = '/Backup B/loose files/stale tail'
# 5. volume left marked dirty
b0 = bytearray(v.rd(0, 512))
struct.pack_into('<H', b0, 106, v.flags | 2)
os.pwrite(v.fd, bytes(b0), 0)
os.fsync(v.fd)
info['expect_lost'] = ['Backup B/loose files/FRAG2.mov', 'Backup B/loose files/keep.jpg', 'loose root file.bin']
json.dump(info, open(sys.argv[2], 'w'))
print('damaged:', path)
