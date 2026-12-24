"""Pass 2 (read-only): look at every cluster NOT claimed by a pass-1 file, allocated or not, for directory data.
The on-disk allocation map turned out to be partly stale, so free space has to be searched too."""
import sqlite3, array, time, os
from exfat import *
F=array.array('I'); F.frombytes(rd(FAT_OFF,(NCL+2)*4))
bm=open('bitmap.bin','rb').read()
def alloc(c): c-=2; return bm[c>>3]>>(c&7)&1
db=sqlite3.connect('index.db'); src=sqlite3.connect('index.db')
db.executescript("""
create table if not exists d2(first integer primary key, nclus integer, nent integer, alloc integer);
create table if not exists f2(parent integer, name text, isdir integer, first integer, size integer, vsize integer, nofat integer, mtime text, ctime text, ok integer, live integer);
""")
claimed=bytearray(NCL+2)
def clusters(first,size,nofat):
    n=-(-size//CL)
    if n<=0 or not (2<=first<NCL+2): return []
    if nofat: return range(first,min(first+n,NCL+2))
    out=[]; c=first
    while 2<=c<NCL+2 and len(out)<n:
        out.append(c); nx=F[c]
        if nx in (0,0xFFFFFFFF): break
        c=nx
    return out
for first,ncl in src.execute('select first,nclus from dirs'):
    for c in range(first,first+ncl): claimed[c]=1
for first,size,nofat in src.execute('select first,size,nofat from files where ok=1 and size>0'):
    cs=clusters(first,size,nofat)
    if isinstance(cs,range): claimed[cs.start:cs.stop]=b'\1'*len(cs)
    else:
        for c in cs: claimed[c]=1
for c in range(2,ROOT+1): claimed[c]=1
row=db.execute("select v from meta where k='pos2'").fetchone()
c=row[0] if row else ROOT+1
todo=sum(1 for k in range(c,NCL+2) if not claimed[k])
print('unclaimed clusters to read:',todo,flush=True)
t0=time.time(); last=t0; reads=0; nd=0
TY=(0x85,0x05)
while c<NCL+2:
    if claimed[c]: c+=1; continue
    b=os.pread(fd,512,cloff(c)); reads+=1
    if b[0] in TY and (b[32]|0x80)==0xC0 and (b[64]|0x80)==0xC1 and 2<=b[1]<=18:
        cls=[c]; buf=cl(c)
        while buf[-32]!=0 and cls[-1]+1<NCL+2 and not claimed[cls[-1]+1] and len(cls)<64:
            nb=cl(cls[-1]+1)
            if nb[0] not in (0x85,0xC0,0xC1,0x05,0x40,0x41): break
            cls.append(cls[-1]+1); buf+=nb
        ents=list(parse(buf,deleted=True))
        if any(e['ok'] for e in ents):
            nd+=1
            db.execute('insert or replace into d2 values(?,?,?,?)',(c,len(cls),len(ents),alloc(c)))
            db.execute('delete from f2 where parent=?',(c,))
            db.executemany('insert into f2 values(?,?,?,?,?,?,?,?,?,?,?)',[(c,e['name'],int(e['dir']),e['first'],e['size'],e['vsize'],int(e['nofat']),e['mtime'],e['ctime'],int(e['ok']),int(e['live'])) for e in ents])
            c=cls[-1]
    c+=1
    if time.time()-last>30:
        last=time.time()
        db.execute("insert or replace into meta values('pos2',?)",(c,)); db.commit()
        print('%s pos %d (%.1f%%) reads %d/%d (%.0f/s) dir clusters %d'%(time.strftime('%H:%M:%S'),c,100*c/NCL,reads,todo,reads/(last-t0),nd),flush=True)
db.execute("insert or replace into meta values('pos2',?)",(c,)); db.execute("insert or replace into meta values('done2',1)"); db.commit()
print('DONE2 dir clusters',nd,flush=True)
