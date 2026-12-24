"""Read-only. Save the volume's own used-space map as bitmap.bin (scan.py, audit.py and pass2.py need it)."""
import struct
from exfat import *
n = -(-NCL // 8); first = 2; src = 'assumed at cluster 2'
b = cl(ROOT)
for i in range(0, len(b), 32):
    if b[i] == 0: break
    if b[i] == 0x81:
        first, = struct.unpack_from('<I', b, i + 20); src = 'from the root entry'; break
open('bitmap.bin', 'wb').write(rd(cloff(first), n))
print('bitmap: cluster %d (%s), %d bytes | cluster size %d | %d clusters | root at cluster %d' % (first, src, n, CL, NCL, ROOT))
