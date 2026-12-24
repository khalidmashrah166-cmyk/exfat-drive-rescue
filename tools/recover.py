"""Copy files off the damaged volume by directory record. Read-only on the source.
usage: recover.py jobs.json DEST_ROOT   (jobs: list of {rel,first,size,vsize,nofat,mtime})
Writes DEST_ROOT/<rel>, and a line per file to recover_log.jsonl (md5 of what was read, md5 of what landed, checks)."""
import sys, os, json, hashlib, time, struct
from fileio import *
def epoch(mt):
    try: return time.mktime(time.strptime(mt,'%Y-%m-%d %H:%M:%S'))   # exFAT stores local time
    except Exception: return None
def struct_check(f,name):
    ext=name.rsplit('.',1)[-1].lower() if '.' in name else ''
    try:
        if f.size==0: return 'empty'
        head=f.read(0,16); tail=f.read(max(0,f.size-4096),4096)
        if ext in ('mp4','mov','m4v','m4a','3gp'):
            ok,d=mp4_check(f); return 'ok' if ok else 'BAD '+d[:80]
        if ext in ('jpg','jpeg'): return 'ok' if head[:2]==b'\xff\xd8' and b'\xff\xd9' in tail[-1024:] else ('BAD' if head[:2]!=b'\xff\xd8' else 'ok-head')
        if ext=='png': return 'ok' if head[:8]==b'\x89PNG\r\n\x1a\n' and b'IEND' in tail[-64:] else 'BAD'
        if ext in ('pdf','ai'): return 'ok' if head[:4]==b'%PDF' and b'%%EOF' in tail else ('BAD' if head[:4]!=b'%PDF' else 'BAD-tail')
        if ext in ('zip','docx','xlsx','pptx','usdz','jar','apk','pages','numbers','key'): return 'ok' if head[:2]==b'PK' and b'PK\x05\x06' in f.read(max(0,f.size-70000),70000) else 'BAD'
        if ext=='wav': return 'ok' if head[:4] in (b'RIFF',b'RF64',b'BW64') else 'BAD'
        if ext=='psd' or ext=='psb': return 'ok' if head[:4]==b'8BPS' else 'BAD'
        if ext=='mp3': return 'ok' if head[:3]==b'ID3' or head[0]==0xff else 'BAD'
        if ext in ('heic','heif','avif'): return 'ok' if head[4:8]==b'ftyp' else 'BAD'
        if ext=='webp': return 'ok' if head[:4]==b'RIFF' and struct.unpack('<I',head[4:8])[0]+8 in (f.size,f.size+1,f.size-1) else 'BAD'
        if ext=='gif': return 'ok' if head[:3]==b'GIF' else 'BAD'
        if ext in ('json','txt','md','csv','py','js','html','css','xml','svg','srt','drx','plist'):
            return 'BAD-zeros' if head.strip(b'\0')==b'' else 'ok-text'
        if ext in ('blend',): return 'ok' if head[:7]==b'BLENDER' or head[:4]==b'\x28\xb5\x2f\xfd' else 'BAD'
        if ext in ('dmg',): return 'ok' if b'koly' in tail[-512:] else 'unk'
        if ext in ('braw',): return 'ok' if head[4:8]==b'bmdf' or head[4:8]==b'ftyp' or head[4:8]==b'wide' else 'unk'
        if head.strip(b'\0')==b'' and tail.strip(b'\0')==b'': return 'BAD-zeros'
        return 'unchecked'
    except Exception as e: return 'ERR %s'%e
def copy(job,root,log):
    dst=os.path.join(root,job['rel'])
    f=RFile(job['first'],job['size'],job['nofat'])
    rec=dict(rel=job['rel'],size=job['size'],chain_complete=f.complete)
    if os.path.exists(dst) and os.path.getsize(dst)==job['size']:
        return None
    if not f.complete:
        rec['status']='SKIPPED-chain-broken'; log.write(json.dumps(rec)+'\n'); log.flush(); return rec
    rec['check']=struct_check(f,job['rel'])
    os.makedirs(os.path.dirname(dst),exist_ok=True)
    h=hashlib.md5(); off=0; size=job['size']; vs=job.get('vsize',size)
    with open(dst+'.part','wb') as o:
        while off<size:
            b=f.read(off,min(16*2**20,size-off))
            if not b: raise IOError('short read %s at %d'%(job['rel'],off))
            if off+len(b)>vs: b=b[:max(0,vs-off)]+b'\0'*(len(b)-max(0,vs-off))
            h.update(b); o.write(b); off+=len(b)
        o.flush(); os.fsync(o.fileno())
    os.rename(dst+'.part',dst)
    ep=epoch(job.get('mtime'))
    if ep: os.utime(dst,(ep,ep))
    rec['md5']=h.hexdigest(); rec['status']='copied'
    log.write(json.dumps(rec)+'\n'); log.flush(); return rec
if __name__=='__main__':
    jobs=json.load(open(sys.argv[1])); root=sys.argv[2]
    log=open(sys.argv[3] if len(sys.argv)>3 else 'recover_log.jsonl','a')
    tot=sum(j['size'] for j in jobs); done=0; t0=time.time(); last=t0; n=0; got=0
    for j in jobs:
        try: r=copy(j,root,log)
        except Exception as e:
            log.write(json.dumps(dict(rel=j['rel'],size=j['size'],status='ERROR %s'%e))+'\n'); log.flush(); r={}
        done+=j['size']; n+=1
        if r and r.get('status')=='copied': got+=j['size']
        if time.time()-last>60:
            last=time.time(); el=last-t0
            print('%s %d/%d files %.1f/%.1f GB  %.0f MB/s  eta %.0f min'%(time.strftime('%H:%M:%S'),n,len(jobs),done/1e9,tot/1e9,got/1e6/el,(tot-done)/max(got/el,1)/60),flush=True)
    print('COPY DONE files',n,'GB %.1f'%(done/1e9),'in %.0f min'%((time.time()-t0)/60),flush=True)
