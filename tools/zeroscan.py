"""Scan every recovered copy for cluster-sized (256 KiB) blocks that are completely blank - the mark of data the damaged disk never kept."""
import os, sys, json, time
root=sys.argv[1]; CL=int(sys.argv[2]) if len(sys.argv)>2 else 262144; Z=bytes(CL); out=open('zeroscan.jsonl','w'); n=0; t0=time.time(); hits=0
for dp,dn,fn in os.walk(root):
    for f in fn:
        p=os.path.join(dp,f)
        try: size=os.path.getsize(p)
        except OSError: continue
        if size<CL: 
            n+=1; continue
        z=0; blocks=0; first=None
        with open(p,'rb') as fh:
            i=0
            while True:
                b=fh.read(CL)
                if not b: break
                if len(b)==CL: 
                    blocks+=1
                    if b==Z:
                        z+=1
                        if first is None: first=i
                i+=1
        if z:
            hits+=1; out.write(json.dumps(dict(rel=os.path.relpath(p,root),size=size,zero_blocks=z,blocks=blocks,first=first))+'\n'); out.flush()
        n+=1
print('ZEROSCAN DONE files',n,'with blank blocks',hits,'in %.0f min'%((time.time()-t0)/60),flush=True)
