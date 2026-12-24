"""Re-read every rescued file and compare it with the md5 of what was read off the damaged drive.
  verify_copy.py <folder with the copies> <recover_log.jsonl>
This proves the copy landed. It does not prove the damaged drive still held the right bytes: open files, and see zeroscan.py."""
import sys, os, json, hashlib
root, logf = sys.argv[1:3]
ok = bad = 0
for line in open(logf):
    r = json.loads(line)
    if r.get('status') != 'copied': print('NOT COPIED', r['rel'], r.get('status')); bad += 1; continue
    h = hashlib.md5()
    try:
        with open(os.path.join(root, r['rel']), 'rb') as f:
            for b in iter(lambda: f.read(8 << 20), b''): h.update(b)
    except OSError as e: print('UNREADABLE', r['rel'], e); bad += 1; continue
    if h.hexdigest() == r['md5']: ok += 1
    else: print('DIFFERENT', r['rel']); bad += 1
    if str(r.get('check', '')).startswith(('BAD', 'ERR')): print('LOOKS DAMAGED (was already so on the drive):', r['rel'], r['check'])
print('identical %d | problems %d' % (ok, bad)); sys.exit(bool(bad))
