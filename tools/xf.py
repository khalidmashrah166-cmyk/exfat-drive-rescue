"""exFAT helpers for rebuilding a wiped root directory.
Reading is the default. Nothing here writes to a volume except Patch.apply(), which the caller has to invoke on purpose."""
import os, struct, array, pickle, hashlib

EOC = 0xFFFFFFFF


class Vol:
    def __init__(s, path, write=False, mirror=None):
        s.path = path
        s.fd = os.open(path, os.O_RDWR if write else os.O_RDONLY)
        s.mirror = mirror            # optional fd: every byte range read is copied there at the same offset
        s.bps = 512
        b = s.rd(0, 512)
        if b[3:11] != b'EXFAT   ':
            raise SystemExit('not an exFAT volume: ' + path)
        s.vol_len, = struct.unpack_from('<Q', b, 72)
        s.fat_sec, s.fat_len, s.heap_sec, s.ncl, s.root = struct.unpack_from('<IIIII', b, 80)
        s.serial, = struct.unpack_from('<I', b, 100)
        s.flags, = struct.unpack_from('<H', b, 106)
        assert 1 << b[108] == 512, 'only 512-byte sectors handled'
        s.spc = 1 << b[109]
        s.CL = s.bps * s.spc
        s.nfats = b[110]
        s.FAT_OFF = s.fat_sec * s.bps
        s.HEAP = s.heap_sec * s.bps
        s._F = None

    def rd(s, off, n):
        a = off // s.bps * s.bps
        e = -(-(off + n) // s.bps) * s.bps
        buf = os.pread(s.fd, e - a, a)
        if len(buf) != e - a:
            raise IOError('short read at %d (%d of %d)' % (a, len(buf), e - a))
        if s.mirror is not None:
            os.pwrite(s.mirror, buf, a)
        return buf[off - a:off - a + n]

    def cloff(s, c):
        return s.HEAP + (c - 2) * s.CL

    def cl(s, c, cnt=1):
        return s.rd(s.cloff(c), s.CL * cnt)

    def valid(s, c):
        return 2 <= c < s.ncl + 2

    @property
    def F(s):
        if s._F is None:
            s._F = array.array('I')
            assert s._F.itemsize == 4
            s._F.frombytes(s.rd(s.FAT_OFF, (s.ncl + 2) * 4))
        return s._F

    def chain(s, first, n):
        """Follow the FAT from `first` for at most n clusters. Returns (clusters, complete):
        complete means exactly n clusters and the last one is marked end-of-chain."""
        F = s.F
        out = []
        c = first
        seen = set()
        while s.valid(c) and len(out) < n and c not in seen:
            out.append(c)
            seen.add(c)
            nx = F[c]
            if nx == EOC:
                return out, len(out) == n
            if nx == 0:
                return out, False
            c = nx
        return out, False

    def extent(s, first, size, nofat):
        """Clusters of an allocation as runs [(start, count)], plus whether it is fully accounted for."""
        n = -(-size // s.CL)
        if n <= 0:
            return [], True
        if not s.valid(first):
            return [], False
        if nofat:
            if first + n > s.ncl + 2:
                return [(first, s.ncl + 2 - first)], False
            return [(first, n)], True
        cs, ok = s.chain(first, n)
        return to_runs(cs), ok


def to_runs(cs):
    runs = []
    for c in cs:
        if runs and runs[-1][0] + runs[-1][1] == c:
            runs[-1][1] += 1
        else:
            runs.append([c, 1])
    return [tuple(r) for r in runs]


def runs_clusters(runs):
    for a, n in runs:
        yield from range(a, a + n)


# ---------- directory entries ----------
def set_checksum(buf):
    c = 0
    for i, b in enumerate(buf):
        if i in (2, 3):
            continue
        c = ((((c << 15) | (c >> 1)) & 0xffff) + b) & 0xffff
    return c


def table_checksum(buf):
    c = 0
    for b in buf:
        c = ((((c << 31) | (c >> 1)) & 0xffffffff) + b) & 0xffffffff
    return c


def expand_upcase(tbl):
    """Compressed up-case table -> list of 65536 code units."""
    up = list(range(65536))
    vals = struct.unpack('<%dH' % (len(tbl) // 2), tbl)
    i = 0
    k = 0
    while k < len(vals) and i < 65536:
        v = vals[k]
        if v == 0xFFFF and k + 1 < len(vals):
            i += vals[k + 1]
            k += 2
        else:
            up[i] = v
            i += 1
            k += 1
    return up


def name_hash(name, up):
    h = 0
    raw = name.encode('utf-16le')
    for (u,) in struct.iter_unpack('<H', raw):
        u = up[u]
        for byte in (u & 0xff, u >> 8):
            h = ((((h << 15) | (h >> 1)) & 0xffff) + byte) & 0xffff
    return h


def parse(buf):
    """Yield every in-use file/folder entry set in a directory buffer, with its byte position."""
    i = 0
    n = len(buf)
    while i + 32 <= n:
        t = buf[i]
        if t == 0:
            break
        if t == 0x85:
            sc = buf[i + 1]
            if 2 <= sc <= 18 and i + 32 * (sc + 1) <= n and buf[i + 32] == 0xC0:
                s = buf[i:i + 32 * (sc + 1)]
                attr, = struct.unpack_from('<H', s, 4)
                gflags = s[33]
                nlen = s[35]
                nhash, = struct.unpack_from('<H', s, 36)
                vlen, _, first, dlen = struct.unpack_from('<QIIQ', s, 40)
                # the name length counts UTF-16 units, so cut the bytes, not the decoded text (emoji take two units)
                name = b''.join(s[64 + 32 * k + 2:64 + 32 * k + 32] for k in range(sc - 1))[:2 * nlen].decode('utf-16le', 'replace')
                names_ok = all(s[64 + 32 * k] == 0xC1 for k in range(sc - 1))
                yield dict(name=name, dir=bool(attr & 0x10), attr=attr, first=first, size=dlen, vsize=vlen,
                           nofat=bool(gflags & 2), nhash=nhash, sc=sc, pos=i, raw=s,
                           ok=names_ok and set_checksum(s) == struct.unpack_from('<H', s, 2)[0])
                i += 32 * (sc + 1)
                continue
        i += 32


def dir_problems(buf, is_root=False):
    """What Apple's fsck_exfat rejects in a folder and parse() silently steps over: an in-use entry that is not part
    of a well-formed file entry set, and anything but zeros after the end marker. '' when the folder is clean.
    (Compared with Apple's own checker on a real damaged volume: both flagged the same folder.)"""
    n = len(buf)
    i = 0
    stray = 0
    while i + 32 <= n:
        t = buf[i]
        if t == 0:
            tail = n - i - buf.count(0, i)
            out = []
            if stray:
                out.append('%d in-use entries outside any file entry set' % stray)
            if tail:
                out.append('%d bytes of stale data after its end marker' % tail)
            return '; '.join(out)
        if t == 0x85:
            sc = buf[i + 1]
            if 2 <= sc <= 18 and i + 32 * (sc + 1) <= n and buf[i + 32] == 0xC0 and all(buf[i + 64 + 32 * k] == 0xC1 for k in range(sc - 1)):
                i += 32 * (sc + 1)
                continue
            stray += 1
        elif t >= 0x80 and not (is_root and t in (0x81, 0x82, 0x83, 0xA0)):
            stray += 1
        i += 32
    return '%d in-use entries outside any file entry set' % stray if stray else ''


def make_set(name, up, first, size, nofat, is_dir, times=None):
    """A file/folder entry set. times = the 17 raw bytes at offset 8..24 of a file entry (timestamps + UTC offsets)."""
    nm = name.encode('utf-16le')
    nchars = len(nm) // 2
    assert 1 <= nchars <= 255
    nsec = -(-nchars // 15)
    e = bytearray(32 * (2 + nsec))
    e[0] = 0x85
    e[1] = 1 + nsec
    struct.pack_into('<H', e, 4, 0x10 if is_dir else 0x20)
    if times:
        e[8:8 + len(times)] = times
    e[32] = 0xC0
    e[33] = 0x01 | (0x02 if nofat else 0)
    e[35] = nchars
    struct.pack_into('<H', e, 36, name_hash(name, up))
    struct.pack_into('<Q', e, 40, size)
    struct.pack_into('<I', e, 52, first)
    struct.pack_into('<Q', e, 56, size)
    for k in range(nsec):
        o = 64 + 32 * k
        e[o] = 0xC1
        part = nm[30 * k:30 * k + 30]
        e[o + 2:o + 2 + len(part)] = part
    struct.pack_into('<H', e, 2, set_checksum(e))
    return bytes(e)


def label_entry(label):
    nm = label.encode('utf-16le')
    assert len(nm) // 2 <= 11
    e = bytearray(32)
    e[0] = 0x83
    e[1] = len(nm) // 2
    e[2:2 + len(nm)] = nm
    return bytes(e)


def bitmap_entry(first, nbytes):
    e = bytearray(32)
    e[0] = 0x81
    struct.pack_into('<I', e, 20, first)
    struct.pack_into('<Q', e, 24, nbytes)
    return bytes(e)


def upcase_entry(first, tbl):
    e = bytearray(32)
    e[0] = 0x82
    struct.pack_into('<I', e, 4, table_checksum(tbl))
    struct.pack_into('<I', e, 20, first)
    struct.pack_into('<Q', e, 24, len(tbl))
    return bytes(e)


# ---------- patch: every change is recorded with the bytes it replaces ----------
class Patch:
    def __init__(s, vol):
        s.vol = vol
        s.sec = {}      # sector offset -> [old bytes, bytearray new]

    def poke(s, off, data):
        bps = s.vol.bps
        p = 0
        while p < len(data):
            so = (off + p) // bps * bps
            if so not in s.sec:
                old = s.vol.rd(so, bps)
                s.sec[so] = [old, bytearray(old)]
            k = min(len(data) - p, so + bps - (off + p))
            s.sec[so][1][off + p - so:off + p - so + k] = data[p:p + k]
            p += k

    def changes(s):
        """[(offset, old, new)] merged into contiguous runs, unchanged sectors dropped."""
        out = []
        for so in sorted(s.sec):
            old, new = s.sec[so]
            new = bytes(new)
            if old == new:
                continue
            if out and out[-1][0] + len(out[-1][1]) == so:
                out[-1][1] += old
                out[-1][2] += new
            else:
                out.append([so, bytearray(old), bytearray(new)])
        return [(o, bytes(a), bytes(b)) for o, a, b in out]

    def save(s, path):
        ch = s.changes()
        h = hashlib.sha256()
        for o, a, b in ch:
            h.update(struct.pack('<Q', o) + a + b)
        pickle.dump(dict(serial=s.vol.serial, ncl=s.vol.ncl, changes=ch, sha=h.hexdigest()), open(path, 'wb'))
        return ch, h.hexdigest()


def apply_patch(path, patch_file, reverse=False):
    """Write a saved patch to `path`. Refuses unless every sector to be replaced still holds exactly the recorded bytes."""
    p = pickle.load(open(patch_file, 'rb'))
    fd = os.open(path, os.O_RDWR)
    b = os.pread(fd, 512, 0)
    assert b[3:11] == b'EXFAT   ' and struct.unpack_from('<I', b, 100)[0] == p['serial'], 'wrong volume'
    ch = [(o, new, old) for o, old, new in p['changes']] if reverse else p['changes']
    for o, old, new in ch:
        cur = os.pread(fd, len(old), o)
        if cur != old:
            raise SystemExit('volume differs from the recorded state at byte %d; nothing written' % o)
    for o, old, new in ch:
        assert os.pwrite(fd, new, o) == len(new)
    os.fsync(fd)
    for o, old, new in ch:
        assert os.pread(fd, len(new), o) == new, 'read-back mismatch at %d' % o
    os.close(fd)
    return len(ch), sum(len(n) for _, _, n in ch)
