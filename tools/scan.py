"""Read-only scan of the damaged exFAT volume: finds every directory still on disk and indexes it into index.db.
Resumable: rerun to continue from the saved position."""
import sqlite3, array, time, sys, os
from exfat import *
bm=open('bitmap.bin','rb').read()
def alloc(c): c-=2; return bm[c>>3]>>(c&7)&1
F=array.array('I'); F.frombytes(rd(FAT_OFF,(NCL+2)*4))
known=bytearray(NCL+2)
db=sqlite3.connect('index.db')
db.executescript("""
create table if not exists dirs(first integer primary key, parent integer, name text, size integer, nofat integer, nclus integer, mtime text, nent integer);
create table if not exists files(parent integer, name text, first integer, size integer, vsize integer, nofat integer, mtime text, ctime text, ok integer);
create table if not exists meta(k text primary key, v);
""")
def valid(c): return 2<=c<NCL+2
def chain(first,n=None,cap=1<<22):
    out=[]; c=first
    while valid(c) and len(out)<(n or cap):
        out.append(c); nx=F[c]
        if nx==0xFFFFFFFF or nx==0: break
        c=nx
    return out
def extent(first,size,nofat):
    n=-(-size//CL)
    if n<=0 or not valid(first): return None
    if nofat: return ('r',first,min(n,NCL+2-first))
    return ('c',chain(first,n))
def mark(ext):
    if not ext: return
    if ext[0]=='r': known[ext[1]:ext[1]+ext[2]]=b'\1'*ext[2]
    else:
        for c in ext[1]: known[c]=1
def read_dir(first,size=None,nofat=None):
    if size:
        ext=extent(first,size,nofat)
        cls=list(range(ext[1],ext[1]+ext[2])) if ext[0]=='r' else ext[1]
        cls=cls[:256]
        return cls, b''.join(cl(c) for c in cls)
    if F[first]!=0:
        cls=chain(first,cap=256); return cls, b''.join(cl(c) for c in cls)
    cls=[first]; buf=cl(first)
    while buf[-32]!=0 and valid(cls[-1]+1) and not known[cls[-1]+1] and len(cls)<256:
        nb=cl(cls[-1]+1)
        if nb[0] not in (0x85,0xC0,0xC1,0x05,0x40,0x41,0x00): break
        cls.append(cls[-1]+1); buf+=nb
    return cls,buf
dirs={}   # first -> parent (None = orphan)
ndirs=nfiles=0
def walk(first,parent,name,size,nofat,mtime,prebuf=None):
    global ndirs,nfiles
    stack=[(first,parent,name,size,nofat,mtime)]
    while stack:
        first,parent,name,size,nofat,mtime=stack.pop()
        if first in dirs:
            if parent is not None and dirs[first] is None:
                dirs[first]=parent
                db.execute('update dirs set parent=?,name=?,size=?,nofat=?,mtime=? where first=?',(parent,name,size,nofat,mtime,first))
            continue
        if not valid(first): continue
        cls,buf=read_dir(first,size,nofat)
        ents=[e for e in parse(buf)]
        dirs[first]=parent; ndirs+=1
        for c in cls: known[c]=1
        db.execute('insert or replace into dirs values(?,?,?,?,?,?,?,?)',(first,parent,name,size,nofat,len(cls),mtime,len(ents)))
        rows=[]
        for e in ents:
            if e['dir']:
                if e['ok']: stack.append((e['first'],first,e['name'],e['size'],int(e['nofat']),e['mtime']))
            else:
                rows.append((first,e['name'],e['first'],e['size'],e['vsize'],int(e['nofat']),e['mtime'],e['ctime'],int(e['ok'])))
                if e['ok']: mark(extent(e['first'],e['size'],e['nofat']))
        nfiles+=len(rows)
        db.executemany('insert into files values(?,?,?,?,?,?,?,?,?)',rows)
# resume
for first,parent in db.execute('select first,parent from dirs'): dirs[first]=parent
for first,size,nofat,ncl in db.execute('select first,size,nofat,nclus from dirs'):
    cls,_=([first],None) if ncl==1 else (chain(first,ncl) if F[first] else list(range(first,first+ncl)),None)
    for c in cls: known[c]=1
for first,size,nofat in db.execute('select first,size,nofat from files where ok=1'): mark(extent(first,size,nofat))
row=db.execute("select v from meta where k='pos'").fetchone()
pos=row[0] if row else ROOT+1
if not row:
    walk(ROOT,0,'<root>',CL,0,'')   # whatever survives in the root
    db.commit(); print('root walk done: dirs',ndirs,'files',nfiles,flush=True)
t0=time.time(); last=t0; reads=0; start=pos
c=pos
while c<NCL+2:
    if known[c] or not alloc(c): c+=1; continue
    b=os.pread(fd,512,cloff(c)); reads+=1
    t=b[0]
    if (t==0x85 and 2<=b[1]<=18 and b[32]==0xC0 and b[64]==0xC1) or (t==0x05 and b[32]==0x40 and b[64]==0x41):
        cls,buf=read_dir(c)
        if any(e['ok'] for e in parse(buf)):
            walk(c,None,None,None,None,None)
    c+=1
    if time.time()-last>30:
        last=time.time()
        db.execute("insert or replace into meta values('pos',?)",(c,)); db.commit()
        unk=sum(1 for k in range(c,NCL+2,97) if not known[k] and alloc(k))*97
        print('%s pos %d (%.1f%%) reads %d (%.0f/s) dirs %d files %d ~unknown clusters left %d'%(time.strftime('%H:%M:%S'),c,100*c/NCL,reads,reads/(last-t0),len(dirs),nfiles,unk),flush=True)
db.execute("insert or replace into meta values('pos',?)",(c,)); db.execute("insert or replace into meta values('done',1)"); db.commit()
print('DONE dirs',len(dirs),'new files',nfiles,flush=True)
