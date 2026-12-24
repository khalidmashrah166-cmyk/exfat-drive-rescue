"""Read a file's bytes off the damaged volume by its directory record (read-only)."""
import array, struct
from exfat import *
_F=None
def FATA():
    global _F
    if _F is None:
        _F=array.array('I'); _F.frombytes(rd(FAT_OFF,(NCL+2)*4))
    return _F
def clusters(first,size,nofat):
    n=-(-size//CL)
    if n<=0 or not (2<=first<NCL+2): return []
    if nofat: return range(first,min(first+n,NCL+2))
    F=FATA(); out=[]; c=first
    while 2<=c<NCL+2 and len(out)<n:
        out.append(c); nx=F[c]
        if nx in (0,0xFFFFFFFF): break
        c=nx
    return out
class RFile:
    def __init__(s,first,size,nofat):
        s.size=size; s.cs=clusters(first,size,nofat); s.complete=len(s.cs)==-(-size//CL)
    def read(s,off,n):
        n=max(0,min(n,s.size-off)); out=b''
        while n>0:
            ci=off//CL
            if ci>=len(s.cs): break
            o=off%CL; k=min(n,CL-o)
            # extend over contiguous clusters
            j=ci
            while k<n and j+1<len(s.cs) and s.cs[j+1]==s.cs[j]+1 and (j-ci)<63: j+=1; k=min(n,(j-ci+1)*CL-o)
            out+=rd(cloff(s.cs[ci])+o,k); off+=k; n-=k
        return out
def mp4_check(f):
    """Walk top-level atoms. Returns (ok, detail)."""
    off=0; atoms=[]
    while off<f.size:
        h=f.read(off,16)
        if len(h)<8: return False,'short header at %d %s'%(off,atoms)
        sz,typ=struct.unpack('>I4s',h[:8])
        if sz==1:
            if len(h)<16: return False,'short64'
            sz=struct.unpack('>Q',h[8:16])[0]
        elif sz==0: sz=f.size-off
        if not all(32<=b<127 for b in typ) or sz<8: return False,'bad atom at %d after %s'%(off,[a for a,_ in atoms])
        atoms.append((typ.decode(),sz)); off+=sz
    names=[a for a,_ in atoms]
    return (off==f.size and 'moov' in names and 'mdat' in names), ' '.join('%s:%d'%a for a in atoms[:8])
