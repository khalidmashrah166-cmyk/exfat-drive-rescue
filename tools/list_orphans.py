"""Read-only. After scan.py and pass2.py: list the folders nothing points at any more. Those were the top-level folders
(or their parent is gone). Writes names.json = {first cluster: name}. EDIT IT: give each folder a name, and delete the
lines you do not want back (system folders, folders you had deleted long ago)."""
import sqlite3, json, os
db = sqlite3.connect('file:index.db?mode=ro', uri=True)
dirs = {f: p for f, p in db.execute('select first,parent from dirs')}
have2 = bool(db.execute("select 1 from sqlite_master where name='d2'").fetchone())
d2 = set(r[0] for r in db.execute('select distinct parent from f2 where live=1 and ok=1')) - set(dirs) if have2 else set()
ref = set(r[0] for r in db.execute('select first from f2 where isdir=1 and live=1 and ok=1')) if have2 else set()
orph = [f for f, p in dirs.items() if p is None and f not in ref] + [f for f in d2 if f not in ref]
names = {}
for c in sorted(orph):
    if c in dirs:
        kids = [r[0] + '/' for r in db.execute('select name from dirs where parent=? limit 6', (c,))]
        kids += [r[0] for r in db.execute("select name from files where parent=? and ok=1 and name not like '._%' limit 6", (c,))]
    else:
        kids = [n + ('/' if d else '') for n, d in db.execute("select name,isdir from f2 where parent=? and live=1 and ok=1 and name not like '._%' limit 8", (c,))]
    if not kids: continue
    names[str(c)] = 'Unnamed folder (cluster %d)' % c
    print('%10d  %s' % (c, ' | '.join(kids)[:150]))
if os.path.exists('names.json'):
    print('names.json already exists, left alone')
else:
    json.dump(names, open('names.json', 'w'), indent=1, ensure_ascii=False); print('wrote names.json with %d folders' % len(names))
