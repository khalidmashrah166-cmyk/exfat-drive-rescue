"""Write the approved patch to a raw device, check it with Apple's fsck_exfat BEFORE letting go of the device,
and put the old bytes back by itself if the write or the check fails.

  EXPECT_UUID=<volume UUID> write_real.py <raw device> <patch.pkl> <sha256 of the approved patch file> <drive|image> [reverse]

<drive|image> must match what the device really is, so the stand-in image and the real drive can never be mixed up
(they carry the same exFAT serial and size).
A second handle on the device stays open for the whole run: macOS only looks at a volume again once the last
writer lets go, so nothing can mount the volume before the checker has passed (or the undo has run)."""
import sys, os, subprocess, pickle, hashlib, plistlib, fcntl, time
import xf

dev, patchf, want, kind = sys.argv[1:5]
reverse = len(sys.argv) > 5 and sys.argv[5] == 'reverse'
t0 = time.time()
say = lambda *a: print(time.strftime('%H:%M:%S'), *a, flush=True)

got = hashlib.sha256(open(patchf, 'rb').read()).hexdigest()
assert got == want, 'patch file is not the approved one (%s)' % got
p = pickle.load(open(patchf, 'rb'))
ch = p['changes']
assert all(o % 512 == 0 and len(a) == len(b) and len(b) % 512 == 0 for o, a, b in ch), 'patch is not sector-aligned'

assert dev.startswith('/dev/rdisk')
info = plistlib.loads(subprocess.run(['diskutil', 'info', '-plist', dev.replace('/dev/rdisk', '/dev/disk')], capture_output=True, check=True).stdout)
bus = info.get('BusProtocol')
say('device %s | bus %s | whole disk %s | size %d | mounted at %r | volume name %r' % (
    info.get('DeviceIdentifier'), bus, info.get('ParentWholeDisk'), info.get('Size', 0), info.get('MountPoint'), info.get('VolumeName')))
assert not info.get('MountPoint'), 'device is mounted'
if kind == 'drive':
    assert bus != 'Disk Image' and info.get('DeviceIdentifier') != info.get('ParentWholeDisk'), 'this is not a slice of a real drive'
    assert os.environ.get('EXPECT_UUID'), 'set EXPECT_UUID to the volume UUID of the real drive'
    assert info.get('VolumeUUID') == os.environ['EXPECT_UUID'], 'wrong volume UUID'
elif kind == 'image':
    assert bus == 'Disk Image', 'this is not a disk image'
else:
    raise SystemExit('say drive or image')


def states(fd):
    """How many runs hold the old bytes, the new bytes, or something else."""
    c = dict(old=0, new=0, other=0)
    for o, a, b in ch:
        cur = os.pread(fd, len(a), o)
        c['new' if cur == b else 'old' if cur == a else 'other'] += 1
    return c


def put_back(fd, target):
    """Make every run hold `target` ('old' or 'new') wherever it currently holds the other one. Used only after a failed write."""
    n = 0
    for o, a, b in ch:
        want_b, other = (a, b) if target == 'old' else (b, a)
        cur = os.pread(fd, len(a), o)
        if cur == other:
            assert os.pwrite(fd, want_b, o) == len(want_b)
            n += 1
    return n


hold = os.open(dev, os.O_RDWR)
before = states(hold)
say('before: runs holding old bytes %(old)d, new bytes %(new)d, anything else %(other)d' % before)
src, dst = ('new', 'old') if reverse else ('old', 'new')
if before[src] != len(ch):
    os.close(hold)
    raise SystemExit('device is not in the expected state; nothing written')

try:
    n, nb = xf.apply_patch(dev, patchf, reverse=reverse)
    say('WRITTEN: %d runs, %d bytes (each run read back and compared)' % (n, nb))
except BaseException as e:
    say('WRITE DID NOT COMPLETE:', repr(e))
    mid = states(hold)
    say('state now: old %(old)d, new %(new)d, other %(other)d' % mid)
    if mid[dst] or mid['other']:
        say('putting the original bytes back in %d runs' % put_back(hold, src))
        say('state after undo: old %(old)d, new %(new)d, other %(other)d' % states(hold))
    os.close(hold)
    raise SystemExit(2)

try:
    fcntl.fcntl(hold, fcntl.F_FULLFSYNC)
    say('drive cache flushed')
except OSError as e:
    say('cache flush not supported on this device (%s); raw writes are unbuffered anyway' % e)
after = states(hold)
say('after: old %(old)d, new %(new)d, other %(other)d' % after)
assert after[dst] == len(ch)

if reverse:
    os.close(hold)
    say('reverse done in %.1f s' % (time.time() - t0))
    sys.exit(0)

r = subprocess.run(['fsck_exfat', '-n', dev], capture_output=True, text=True)
say("Apple's fsck_exfat -n on the device: exit code %d" % r.returncode)
for l in (r.stdout + r.stderr).strip().splitlines():
    print('    ' + l, flush=True)
if r.returncode != 0:
    say('CHECKER REJECTED THE VOLUME: undoing the write')
    n, nb = xf.apply_patch(dev, patchf, reverse=True)
    say('undone: %d runs, %d bytes; state: %s' % (n, nb, states(hold)))
    os.close(hold)
    raise SystemExit(3)
os.close(hold)
say('DONE in %.1f s: patch written and the volume passes the checker' % (time.time() - t0))
