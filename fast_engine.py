"""Sparse seek fingerprints and a conservative approximate candidate index."""
import json
import sqlite3
from collections import defaultdict, Counter
from pathlib import Path
import cv2
import numpy as np

def sparse_fingerprint(path, stop, step=6):
    """Bounded, evenly distributed seeks; keep real sample timestamps."""
    cap=cv2.VideoCapture(str(path))
    try:
        fps=cap.get(cv2.CAP_PROP_FPS); n=cap.get(cv2.CAP_PROP_FRAME_COUNT)
        if not cap.isOpened() or fps<=0 or n<=0:
            raise ValueError("No readable video stream")
        duration=n/fps
        w=int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)); h=int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
        # Sample densely on short clips; cap work on long videos.
        times=np.unique(np.linspace(0,max(0,duration-1/fps),min(96,max(12,int(duration/step)+1))))
        result=[]
        for t in times:
            if stop.is_set(): raise InterruptedError()
            cap.set(cv2.CAP_PROP_POS_MSEC,float(t)*1000)
            ok,frame=cap.read()
            if not ok: continue
            gray=cv2.resize(cv2.cvtColor(frame,cv2.COLOR_BGR2GRAY),(32,32),interpolation=cv2.INTER_AREA)
            if gray.std()<5: continue
            d=cv2.dct(gray.astype(np.float32))[:8,:8].flatten()[1:]
            result.append((float(t),sum(int(b)<<i for i,b in enumerate(d>np.median(d)))))
        return [w,h,duration,result]
    finally: cap.release()

def from_dense(fp,step):
    return [*fp[:3],[(i*step,h) for i,h in enumerate(fp[3]) if h is not None]]

def load_dense(cache,key,stat,step):
    # Reuse a finer grid only when it divides the requested grid exactly.
    for source in (step,1,3):
        if step%source: continue
        for directory in (cache,cache.with_name("VideoDuplikate")):
            p=directory/f"cache_v3_{source}.sqlite"
            if not p.is_file(): continue
            try:
                with sqlite3.connect(str(p)) as db:
                    row=db.execute("select data from fp where path=? and size=? and mtime=?",(key,stat.st_size,stat.st_mtime_ns)).fetchone()
                if row:
                    fp=json.loads(row[0]); return [*fp[:3],fp[3][::step//source]]
            except (sqlite3.Error,ValueError,TypeError,IndexError): continue
    return None

# Twelve independent deterministic projections of 14 bits each.
# Approximate retrieval: no guarantee of finding every true match.
_PROJECTIONS=np.random.default_rng(2026).choice
BITS=[tuple(map(int,_PROJECTIONS(63,14,replace=False))) for _ in range(12)]
def signatures(h):
    return [(k,sum(((h>>b)&1)<<i for i,b in enumerate(bits))) for k,bits in enumerate(BITS)]

def candidates(records,stop=None):
    """Return pairs with at least two distinct matching sample anchors."""
    index=defaultdict(list)
    pairs=[]
    for j,record in enumerate(records):
        if stop is not None and stop.is_set(): break
        anchors=record[2][3]
        # Bound repetitive scenes and memory without discarding timestamps in verification.
        unique=list(dict.fromkeys(int(h) for _,h in anchors))
        if len(unique)>160: unique=[unique[i] for i in np.linspace(0,len(unique)-1,160,dtype=int)]
        votes=Counter()
        for h in unique:
            hits=set()
            for sig in signatures(h):
                bucket=index.get(sig,())
                for i,other in bucket:
                    if (h^other).bit_count()<=12: hits.add(i)
            votes.update(hits)
        pairs.extend((i,j) for i,n in votes.items() if n>=2)
        for h in unique:
            for sig in signatures(h):
                bucket=index[sig]
                if len(bucket)<256: bucket.append((j,h))
    return sorted(pairs)
