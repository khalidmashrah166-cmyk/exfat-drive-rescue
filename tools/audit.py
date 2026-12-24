import sqlite3, array, sys
from exfat import *
bm=open('bitmap.bin','rb').read()
F=array.array('I'); F.frombytes(rd(FAT_OFF,(NCL+2)*4))
db=sqlite3.connect('index.db')
owner=array.array('i',[0])*(NCL+2)   # 0 = unclaimed, else file rowid, -1 = dir
import itertools
def alloc(c): c-=2; return bm[c>>3]>>(c&7)&1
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
for first,ncl in db.execute('select first,nclus from dirs'):
    for c in range(first,first+ncl): owner[c]=-1
bad={}  # rowid -> (unalloc, overlap, short)
for rid,first,size,nofat in db.execute('select rowid,first,size,nofat from files where ok=1 and size>0'):
    cs=clusters(first,size,nofat); un=ov=0
    for c in cs:
        if not alloc(c): un+=1
        if owner[c]: ov+=1
        else: owner[c]=rid
    short=(-(-size//CL))-len(cs)
    if un or ov or short: bad[rid]=(un,ov,short,len(cs))
claimed=sum(1 for c in range(2,NCL+2) if owner[c])
allocn=sum(1 for c in range(2,NCL+2) if alloc(c))
unacc=[c for c in range(2,NCL+2) if alloc(c) and not owner[c]]
print('allocated %d (%.1f GB) claimed %d (%.1f GB) allocated-but-unclaimed %d (%.1f GB)'%(allocn,allocn*CL/1e9,claimed,claimed*CL/1e9,len(unacc),len(unacc)*CL/1e9))
print('files with problems:',len(bad),' fat-chained files:',db.execute('select count(*),sum(size)/1e9 from files where nofat=0 and size>0').fetchone())
# group problems by parent dir
agg={}
for rid,(un,ov,sh,n) in bad.items():
    p,name,size=db.execute('select parent,name,size from files where rowid=?',(rid,)).fetchone()
    a=agg.setdefault(p,[0,0,0,0,0,name]); a[0]+=1; a[1]+=un; a[2]+=ov; a[3]+=sh; a[4]+=size
def path(d):
    parts=[]
    while d not in (None,0):
        r=db.execute('select parent,name from dirs where first=?',(d,)).fetchone()
        if not r: break
        parts.append(r[1] or '<orphan %d>'%d); d=r[0]
    return '/'.join(reversed(parts))
for p,a in sorted(agg.items(),key=lambda x:-x[1][4])[:40]:
    print('%7.1f GB files %-5d unalloc_cl %-7d overlap_cl %-7d short %-6d %s  e.g. %s'%(a[4]/1e9,a[0],a[1],a[2],a[3],path(p),a[5]))
# runs of unclaimed allocated clusters
runs=[]; s=prev=None
for c in unacc:
    if prev is None or c!=prev+1:
        if s is not None: runs.append((s,prev-s+1))
        s=c
    prev=c
if s is not None: runs.append((s,prev-s+1))
print('unclaimed runs:',len(runs)); 
for s,n in sorted(runs,key=lambda r:-r[1])[:25]: print('  start %d len %d (%.1f GB)'%(s,n,n*CL/1e9))
import pickle; pickle.dump(runs,open('unclaimed_runs.pkl','wb'))
