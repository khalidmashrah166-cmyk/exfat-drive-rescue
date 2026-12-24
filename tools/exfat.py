"""Read-only exFAT helpers for a damaged volume. Never opens the device for writing.
Set the device first:  export EXFAT_DEV=/dev/rdiskNsM   (geometry is read from the boot sector)."""
import os, struct
DEV=os.environ.get('EXFAT_DEV')
if not DEV: raise SystemExit('set EXFAT_DEV=/dev/rdiskNsM first')
fd=os.open(DEV,os.O_RDONLY)
_b=os.pread(fd,512,0)
assert _b[3:11]==b'EXFAT   ', 'not an exFAT volume: '+DEV
SEC=1<<_b[108]; SPC=1<<_b[109]; CL=SEC*SPC
_fs,_fl,_hs,NCL,ROOT=struct.unpack_from('<IIIII',_b,80)
FAT_OFF=_fs*SEC; HEAP=_hs*SEC
def rd(off,n):
    a=off//SEC*SEC; e=-(-(off+n)//SEC)*SEC
    return os.pread(fd,e-a,a)[off-a:off-a+n]
def cloff(n): return HEAP+(n-2)*CL
def cl(n,cnt=1): return rd(cloff(n),CL*cnt)
def fat(n): return struct.unpack('<I', rd(FAT_OFF+n*4,4))[0]
def ts(t):
    return '%04d-%02d-%02d %02d:%02d:%02d'%(1980+(t>>25),(t>>21)&15,(t>>16)&31,(t>>11)&31,(t>>5)&63,(t&31)*2)
def checksum(buf):
    c=0
    for i,b in enumerate(buf):
        if i in (2,3): continue
        c=(((c<<15)|(c>>1))&0xffff)+b & 0xffff
    return c
def parse(buf, deleted=False):
    """Yield dicts for entry sets found in a directory buffer."""
    i=0; n=len(buf)
    while i+32<=n:
        t=buf[i]
        if t==0: 
            # end marker; stop (rest unused)
            break
        want=(0x85,) if not deleted else (0x85,0x05)
        if t in want:
            sc=buf[i+1]
            if 2<=sc<=18 and i+32*(sc+1)<=n:
                s=buf[i:i+32*(sc+1)]
                st=s[32]
                if (st|0x80)==0xC0:
                    attr=struct.unpack_from('<H',s,4)[0]
                    cr,mo,ac=struct.unpack_from('<III',s,8)
                    gflags=s[33]; nlen=s[35]
                    vlen,_,first,dlen=struct.unpack_from('<QIIQ',s,40)
                    name=b''.join(s[64+32*k+2:64+32*k+32] for k in range(sc-1))[:2*nlen].decode('utf-16le','replace')
                    if t==0x85: ok = checksum(s)==struct.unpack_from('<H',s,2)[0]
                    else:
                        s2=bytearray(s)
                        for k in range(0,len(s2),32): s2[k]|=0x80
                        ok = checksum(bytes(s2))==struct.unpack_from('<H',s,2)[0]
                    yield dict(name=name,dir=bool(attr&0x10),attr=attr,first=first,size=dlen,vsize=vlen,
                               nofat=bool(gflags&2),alloc=bool(gflags&1),ctime=ts(cr),mtime=ts(mo),ok=ok,live=(t==0x85),pos=i)
                    i+=32*(sc+1); continue
        i+=32
