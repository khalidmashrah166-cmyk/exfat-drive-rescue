"""Before the rebuild is written: copy off, as raw data, every cluster run that is marked used on the
drive today and that the rebuild marks free (pieces of broken files and anything else no folder claims).
Read-only on the drive. Writes <dest>/freed_space.bin (runs back to back) + freed_manifest.json.

  savefreed.py <device> <outdir with plan.json> <dest folder on another drive> [extra_runs.json]

extra_runs.json (from retired_clusters.py): clusters a retired record still points at that are free both before and
after the rebuild, so the bitmap comparison alone would not pick them up. They are copied too.
"""
import sys, os, json, hashlib, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import xf

dev, out, dest = sys.argv[1:4]
plan = json.load(open(os.path.join(out, 'plan.json')))
cset = set()
for a, n in plan['rep']['freed']:
    cset.update(range(int(a), int(a) + int(n)))
n_freed = len(cset)
if len(sys.argv) > 4:
    ex = json.load(open(sys.argv[4]))
    assert ex['plan_sha'] == plan['sha'], 'extra runs belong to a different plan'
    for a, n in ex['runs']:
        cset.update(range(int(a), int(a) + int(n)))
runs = xf.to_runs(sorted(cset))
vol = xf.Vol(dev)
assert not os.path.realpath(dest).startswith('/dev'), 'dest must be a folder'
os.makedirs(dest, exist_ok=True)
binp = os.path.join(dest, 'freed_space.bin')
STEP = 64                                    # clusters per read (16 MiB at 256 KiB clusters)
man = []
pos = 0
t0 = time.time()
with open(binp, 'wb') as f:
    for a, n in runs:
        h = hashlib.md5()
        done = 0
        while done < n:
            k = min(STEP, n - done)
            b = vol.cl(a + done, k)
            f.write(b)
            h.update(b)
            done += k
        man.append(dict(first_cluster=a, clusters=n, offset=pos, bytes=n * vol.CL, md5=h.hexdigest(),
                        blank=h.hexdigest() == hashlib.md5(bytes(vol.CL) * 1).hexdigest() if n == 1 else None))
        pos += n * vol.CL
    f.flush()
    os.fsync(f.fileno())
# read back what landed
bad = 0
with open(binp, 'rb') as f:
    for m in man:
        f.seek(m['offset'])
        h = hashlib.md5()
        left = m['bytes']
        while left:
            b = f.read(min(left, 16 << 20))
            if not b:
                break
            h.update(b)
            left -= len(b)
        if h.hexdigest() != m['md5']:
            bad += 1
json.dump(dict(serial=hex(vol.serial), cluster_bytes=vol.CL, heap_offset=vol.HEAP, plan_sha=plan['sha'],
               clusters_released_by_rebuild=n_freed, clusters_extra=len(cset) - n_freed,
               runs=man, total_bytes=pos, readback_mismatches=bad),
          open(os.path.join(dest, 'freed_manifest.json'), 'w'), indent=1)
print('SAVED %d runs, %.2f GB to %s in %.1f min, read-back mismatches: %d' % (
    len(man), pos / 1e9, binp, (time.time() - t0) / 60, bad))
sys.exit(1 if bad else 0)
