import os, json, sqlite3, threading, queue, subprocess, shutil, tempfile
from pathlib import Path
from collections import defaultdict, Counter
import tkinter as tk
from tkinter import ttk, filedialog, messagebox
import cv2
import imageio_ffmpeg
import re, time
import numpy as np
from send2trash import send2trash
from translations import LANGUAGES, TABLE, tr, error_text
from fast_engine import sparse_fingerprint, from_dense, load_dense, candidates

def settings_path():
    return Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "VideoDuplicates" / "settings.json"

def load_language():
    try:
        lang=json.loads(settings_path().read_text(encoding="utf-8")).get("language", "en")
        return lang if lang in LANGUAGES else "en"
    except (OSError, ValueError, AttributeError): return "en"


EXT={'.mp4','.mkv','.avi','.mov','.wmv','.webm','.m4v','.mpg','.mpeg','.ts','.mts','.flv','.3gp'}
STEP=3

def fingerprint(p, stop, step=STEP):
    cap=cv2.VideoCapture(str(p)); fps=cap.get(cv2.CAP_PROP_FPS); n=cap.get(cv2.CAP_PROP_FRAME_COUNT)
    w=int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)); h=int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    if not cap.isOpened() or fps<=0 or n<=0:
        cap.release(); raise ValueError('No readable video stream')
    duration=n/fps; hashes=[]
    try:
        for t in range(0,max(1, int(np.ceil(duration))),step):
            if stop.is_set(): raise InterruptedError()
            cap.set(cv2.CAP_PROP_POS_MSEC,t*1000); ok, frame=cap.read()
            if not ok: hashes.append(None); continue
            gray=cv2.resize(cv2.cvtColor(frame,cv2.COLOR_BGR2GRAY),(32,32),interpolation=cv2.INTER_AREA)
            if gray.std()<5: hashes.append(None); continue
            d=cv2.dct(gray.astype(np.float32))[:8,:8].flatten()[1:]; bits=d>np.median(d)
            hashes.append(sum(int(b)<<i for i,b in enumerate(bits)))
    finally: cap.release()
    return [w,h,duration,hashes]

class VideoError(ValueError):
    pass

GPU_MODES=('Automatic','AMD (D3D11VA)','NVIDIA (CUDA)','CPU only')

def decoder_options(mode):
    return {'Automatic':['auto','cpu'], 'AMD (D3D11VA)':['d3d11va','cpu'], 'NVIDIA (CUDA)':['cuda','cpu'], 'CPU only':['cpu']}[mode]

def ffmpeg_fingerprint(p, stop, step, gpu='Automatic', report=None):
    # Metadata from the existing OpenCV backend, without frame-by-frame seeks.
    cap=cv2.VideoCapture(str(p))
    try:
        fps=cap.get(cv2.CAP_PROP_FPS); n=cap.get(cv2.CAP_PROP_FRAME_COUNT)
        w=int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)); h=int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    finally: cap.release()
    exe=imageio_ffmpeg.get_ffmpeg_exe()
    flags=getattr(subprocess,'CREATE_NO_WINDOW',0)
    failures=[]
    for hw in decoder_options(gpu):
        if stop.is_set(): raise InterruptedError()
        cmd=[exe,'-hide_banner','-nostdin','-loglevel','info']
        if hw=='d3d11va': cmd+=['-init_hw_device','d3d11va=amd:,vendor_id=0x1002','-hwaccel','d3d11va','-hwaccel_device','amd']
        elif hw!='cpu': cmd+=['-hwaccel',hw]
        if report: report(hw)
        vf=f'fps=1/{step}:start_time=0:round=up,'
        vf+='scale=32:32:flags=area,format=gray'
        cmd+=['-i',str(p),'-map','0:v:0','-an','-sn','-dn','-vf',vf,'-f','rawvideo','-pix_fmt','gray','pipe:1']
        hashes=[]
        with tempfile.TemporaryFile() as log:
            proc=subprocess.Popen(cmd,stdout=subprocess.PIPE,stderr=log,creationflags=flags)
            finished=threading.Event()
            def cancel():
                while not finished.wait(.15):
                    if stop.is_set():
                        try: proc.kill()
                        except OSError: pass
                        return
            watcher=threading.Thread(target=cancel,daemon=True);watcher.start()
            try:
                while True:
                    raw=proc.stdout.read(1024)
                    if len(raw)!=1024: break
                    if stop.is_set(): raise InterruptedError()
                    gray=np.frombuffer(raw,dtype=np.uint8).reshape(32,32)
                    if gray.std()<5: hashes.append(None);continue
                    d=cv2.dct(gray.astype(np.float32))[:8,:8].flatten()[1:]
                    hashes.append(sum(int(b)<<i for i,b in enumerate(d>np.median(d))))
                rc=proc.wait()
            finally:
                if proc.poll() is None: proc.kill();proc.wait()
                proc.stdout.close();finished.set();watcher.join()
            if stop.is_set(): raise InterruptedError()
            log.seek(0); details=log.read().decode('utf-8','replace')
        if rc==0 and hashes:
            if not w or not h:
                m=re.search(r'Stream #.*Video:.*?\b(\d{2,5})x(\d{2,5})\b',details)
                if m:w,h=map(int,m.groups())
            dur=n/fps if fps>0 and n>0 else len(hashes)*step
            return [w,h,dur,hashes]
        failures.append(details[-1200:])
    detail=failures[-1].strip().replace('\n',' | ')
    if 'matches no streams' in detail: reason='No video stream found'
    elif 'Invalid data found' in detail or 'moov atom not found' in detail:reason='File unreadable / possibly damaged'
    else:reason='Decoding failed (codec or format may be unsupported)'
    raise VideoError(reason+' – '+detail[-350:])


def prepare(hashes):
    return (np.array([x if x is not None else 0 for x in hashes],dtype=np.uint64),np.array([x is not None for x in hashes],dtype=bool))

def compare(a,b,threshold,index=None,stop=None,step=STEP,prepared_a=None):
    av,am=prepare(a) if prepared_a is None else prepared_a
    bv,bm=prepare(b) if index is None else index
    if min(len(av),len(bv))<3:return None
    ii=np.arange(0,len(av),max(1,len(av)//120));ii=ii[am[ii]]
    votes=np.zeros(len(av)+len(bv),dtype=np.int32)
    for chunk in range(0,len(ii),16):
        if stop is not None and stop.is_set():return None
        inds=ii[chunk:chunk+16]
        matches=(np.bitwise_count(av[inds,None]^bv[None,:])<=12)&bm[None,:]
        r,c=np.nonzero(matches)
        if len(r):votes+=np.bincount(c-inds[r]+len(av),minlength=len(votes)).astype(np.int32)
    nz=np.flatnonzero(votes)
    if not len(nz):return None
    top=nz[np.argsort(votes[nz])[-12:]]-len(av)
    best=None
    for off in set([0]+[int(v)+d for v in top for d in (-1,0,1)]):
        lo=max(0,-off);hi=min(len(av),len(bv)-off);overlap=hi-lo
        if overlap<3:continue
        coverage=overlap/min(len(av),len(bv))
        if coverage<.7:continue
        x=av[lo:hi];y=bv[lo+off:hi+off];valid=am[lo:hi]&bm[lo+off:hi+off]
        n=int(valid.sum())
        if n<3 or n<overlap*.5:continue
        hit=(np.bitwise_count(x^y)<=12)&valid;score=float(hit.sum())/n
        if score>=threshold and len(np.unique(x[hit]))>=3 and (best is None or score*coverage>best[0]*best[1]):best=(score,coverage,off*step)
    return best

class App:
    def __init__(self,root):
        self.root=root; self.lang=load_language(); self.localized=[]; self.match_labels={}; self.error_labels={}; self.status_message=("Ready", {}); root.title('VideoDuplicates V0.7 – Content comparison'); root.geometry('1300x740'); self.q=queue.Queue(); self.stop=threading.Event(); self.paths={}; self.snapshots={}; self.running=False; self.error_paths={}; self.error_count=0
        top=ttk.Frame(root,padding=10); top.pack(fill='x'); self.folder=tk.StringVar(); ttk.Entry(top,textvariable=self.folder).pack(side='left',fill='x',expand=True); self.widget(ttk.Button,top,text='Choose folder',command=self.choose).pack(side='left'); self.start=self.widget(ttk.Button,top,text='Start scan',command=self.scan); self.start.pack(side='left'); self.widget(ttk.Button,top,text='Cancel',command=self.stop.set).pack(side='left')
        opts=ttk.Frame(root,padding=8); opts.pack(fill='x'); self.rec=tk.BooleanVar(value=True); self.widget(ttk.Checkbutton,opts,text='Include subfolders',variable=self.rec).pack(side='left'); self.threshold=tk.StringVar(value='80'); self.widget(ttk.Label,opts,text='Minimum similarity (%)').pack(side='left'); ttk.Spinbox(opts,from_=60,to=100,textvariable=self.threshold,width=5).pack(side='left')
        self.mode=tk.StringVar(); self.mode_keys=('Ultra Turbo','Turbo (6 s)','Fast (3 s)','Accurate (1 s)'); self.mode_box=ttk.Combobox(opts,textvariable=self.mode,state='readonly',width=18); self.mode_box.pack(side='left',padx=8)
        self.gpu=tk.StringVar(); self.gpu_box=ttk.Combobox(opts,textvariable=self.gpu,state='readonly',width=19); self.gpu_box.pack(side='left')
        self.seek=tk.BooleanVar(value=False); self.widget(ttk.Checkbutton,opts,text='Alternative: seek mode',variable=self.seek).pack(side='left')
        self.status=tk.StringVar(value='Ready'); self.widget(ttk.Label,root,textvariable=self.status).pack(fill='x',padx=10); self.progress=ttk.Progressbar(root); self.progress.pack(fill='x',padx=10,pady=5)
        self.tabs=ttk.Notebook(root);self.tabs.pack(fill='both',expand=True,padx=10);frame=ttk.Frame(self.tabs);self.tabs.add(frame,text='Duplicates');self.duplicate_tab=frame; self.tree=ttk.Treeview(frame,columns=('res','size','dur','rate','score','path'),selectmode='extended'); self.tree.heading('#0',text='Match / file'); self.tree.column('#0',width=260)
        for c,t,w in [('res','Resolution',100),('size','MiB',80),('dur','Seconds',80),('rate','Total Mbit/s',100),('score','Similarity',120),('path','Path',450)]: self.tree.heading(c,text=t); self.tree.column(c,width=w)
        sb=ttk.Scrollbar(frame,orient='vertical',command=self.tree.yview); self.tree.configure(yscrollcommand=sb.set); sb.pack(side='right',fill='y'); self.tree.pack(fill='both',expand=True); self.tree.bind('<Double-1>',lambda e:self.open())
        ef=ttk.Frame(self.tabs);self.tabs.add(ef,text='Unreadable (0)');self.error_tab=ef
        self.errtree=ttk.Treeview(ef,columns=('size','reason','path'),show='tree headings',selectmode='extended')
        self.errtree.heading('#0',text='File');self.errtree.column('#0',width=220)
        for c,t,w in [('size','MiB',80),('reason','Error / note',420),('path','Path',380)]:self.errtree.heading(c,text=t);self.errtree.column(c,width=w)
        es=ttk.Scrollbar(ef,orient='vertical',command=self.errtree.yview);self.errtree.configure(yscrollcommand=es.set);es.pack(side='right',fill='y');self.errtree.pack(fill='both',expand=True)
        self.errtree.bind('<Double-1>',lambda e:self.open())
        self.errtree.bind('<Control-a>',lambda e:(self.errtree.selection_set(self.errtree.get_children()),'break')[1])
        self.tree.bind('<Control-a>',lambda e:(self.tree.selection_set([n for group in self.tree.get_children() for n in self.tree.get_children(group)]),'break')[1])
        bottom=ttk.Frame(root,padding=10); bottom.pack(fill='x'); self.widget(ttk.Button,bottom,text='Open video',command=self.open).pack(side='left'); self.widget(ttk.Button,bottom,text='Move selection to recycle bin',command=self.delete).pack(side='left',padx=8); self.widget(ttk.Label,bottom,text='Ctrl / Shift: multi-select. Matches are pairs.').pack(side='left'); root.after(100,self.poll)
        langbar=ttk.Frame(root,padding=(10,0,10,8));langbar.pack(fill='x',before=top);self.widget(ttk.Label,langbar,text='Language').pack(side='left',padx=(0,8));self.language_box=ttk.Combobox(langbar,values=list(LANGUAGES.values()),state='readonly',width=18);self.language_box.pack(side='left');self.language_box.current(list(LANGUAGES).index(self.lang));self.language_box.bind('<<ComboboxSelected>>',self.change_language);self.refresh_language()
    def t(self,key,**kwargs): return tr(self.lang,key,**kwargs)
    def widget(self,cls,parent,**kwargs):
        key=kwargs.get('text');w=cls(parent,**kwargs)
        if key:self.localized.append((w,key))
        return w
    def set_status(self,key,**kwargs):
        self.status_message=(key,kwargs);self.status.set(self.t(key,**kwargs))
    def change_language(self,event=None):
        self.lang=list(LANGUAGES)[self.language_box.current()];self.refresh_language()
        try:
            path=settings_path();path.parent.mkdir(parents=True,exist_ok=True);path.write_text(json.dumps({'language':self.lang}),encoding='utf-8')
        except OSError: pass
    def refresh_language(self):
        mi=max(0,self.mode_box.current());gi=max(0,self.gpu_box.current())
        self.root.title(self.t('VideoDuplicates V0.7 – Content comparison'))
        for w,key in self.localized:w.configure(text=self.t(key))
        self.mode_box.configure(values=[self.t(k) for k in self.mode_keys]);self.mode_box.current(mi)
        self.gpu_box.configure(values=[self.t(k) for k in GPU_MODES]);self.gpu_box.current(gi)
        self.tabs.tab(self.duplicate_tab,text=self.t('Duplicates'));self.refresh_error_tab()
        for c,key in zip(('#0','res','size','dur','rate','score','path'),('Match / file','Resolution','MiB','Seconds','Total Mbit/s','Similarity','Path')):self.tree.heading(c,text=self.t(key))
        for c,key in zip(('#0','size','reason','path'),('File','MiB','Error / note','Path')):self.errtree.heading(c,text=self.t(key))
        for node,(score,cov) in self.match_labels.items():
            if self.tree.exists(node):self.tree.item(node,text=self.t('Match: {score:.0%} / overlap {cov:.0%}',score=score,cov=cov))
        for node,reason in self.error_labels.items():
            if self.errtree.exists(node):self.errtree.set(node,'reason',error_text(self.lang,reason))
        self.set_status(self.status_message[0],**self.status_message[1])
    def refresh_error_tab(self):self.tabs.tab(self.error_tab,text=self.t('Unreadable ({count})',count=self.error_count))
    def choose(self):
        p=filedialog.askdirectory(title=self.t('Choose folder'));
        if p:self.folder.set(p)
    def scan(self):
        if self.running:return
        p=Path(self.folder.get());
        if not self.folder.get() or not p.is_dir():messagebox.showerror(self.t('Folder'),self.t('Please choose a valid folder.'));return
        try: threshold=int(self.threshold.get())/100; assert .6<=threshold<=1
        except: messagebox.showerror(self.t('Value'),self.t('Enter a value from 60 to 100.'));return
        self.tree.delete(*self.tree.get_children());self.errtree.delete(*self.errtree.get_children());self.error_paths.clear();self.match_labels.clear();self.error_labels.clear();self.error_count=0;self.refresh_error_tab();self.paths.clear();self.snapshots.clear();self.stop.clear();self.running=True;self.start.config(state='disabled'); threading.Thread(target=self.worker,args=(p,self.rec.get(),threshold, (0,6,3,1)[self.mode_box.current()],GPU_MODES[self.gpu_box.current()],self.seek.get()),daemon=True).start()
    def worker(self,p,rec,threshold,step,gpu,seek=False):
        errors=[]; count=0; db=None; cached=0; failures=0; started=time.monotonic()
        ultra=step==0; step=6 if ultra else step
        try:
            cache=settings_path().parent;cache.mkdir(parents=True,exist_ok=True)
            db=sqlite3.connect(cache/f'cache_v3_{step}.sqlite')
            db.execute('create table if not exists fp (path text primary key, size integer, mtime integer, data text)')
            db.execute('create table if not exists sparse_v7 (path text primary key, size integer, mtime integer, data text)')
            files=[f for f in (p.rglob('*') if rec else p.glob('*')) if f.is_file() and f.suffix.lower() in EXT]
            data=[]; dense={}; stats={}
            def progress(i,name):
                self.q.put(('progress',i,len(files),('Fingerprint {i}/{total} (Cache: {cached}): {name}',dict(i=i+1,total=len(files),cached=cached,name=name))))
            def detail(key,st):
                fp=load_dense(cache,key,st,step)
                if fp is None:
                    fp=fingerprint(Path(key),self.stop,step) if seek else ffmpeg_fingerprint(Path(key),self.stop,step,gpu)
                if not fp[3] or not any(x is not None for x in fp[3]):
                    raise ValueError("No usable image fingerprints (e.g. black video; not necessarily damaged)")
                now=Path(key).stat()
                if (now.st_size,now.st_mtime_ns)!=(st.st_size,st.st_mtime_ns):raise ValueError("File changed during scan")
                db.execute('insert or replace into fp values (?,?,?,?)',(key,st.st_size,st.st_mtime_ns,json.dumps(fp)));db.commit()
                return fp
            def record_error(key,st,e):
                nonlocal failures
                failures+=1
                eligible=isinstance(e,VideoError) and str(e).startswith(('No video stream found','File unreadable / possibly damaged'))
                if eligible and st is not None:self.snapshots[key]=(st.st_size,st.st_mtime_ns)
                self.q.put(('error_file',key,None if st is None else st.st_size,str(e),eligible and st is not None))
            for i,f in enumerate(files):
                if self.stop.is_set():break
                progress(i,f.name); st=None;key=str(f.absolute())
                try:
                    st=f.stat();key=str(f.resolve())
                    fp=load_dense(cache,key,st,step)
                    if fp is not None:
                        cached+=1;dense[key]=fp
                    if ultra:
                        if fp is not None: coarse=from_dense(fp,step)
                        else:
                            row=db.execute('select data from sparse_v7 where path=? and size=? and mtime=?',(key,st.st_size,st.st_mtime_ns)).fetchone()
                            if row:coarse=json.loads(row[0]);cached+=1
                            else:
                                try:coarse=sparse_fingerprint(f,self.stop,step)
                                except ValueError:
                                    fp=detail(key,st);dense[key]=fp;coarse=from_dense(fp,step)
                                # Sparse failure is not proof of corruption.
                                if len(coarse[3])<3:
                                    fp=detail(key,st);dense[key]=fp;coarse=from_dense(fp,step)
                                db.execute('insert or replace into sparse_v7 values (?,?,?,?)',(key,st.st_size,st.st_mtime_ns,json.dumps(coarse)));db.commit()
                    else:
                        if fp is None:fp=detail(key,st)
                        dense[key]=fp;coarse=from_dense(fp,step)
                    now=f.stat()
                    if (now.st_size,now.st_mtime_ns)!=(st.st_size,st.st_mtime_ns):raise ValueError("File changed during scan")
                    if not coarse[3]:raise ValueError("No usable image fingerprints (e.g. black video; not necessarily damaged)")
                    data.append((key,st.st_size,coarse));stats[key]=st;self.snapshots[key]=(st.st_size,st.st_mtime_ns)
                except InterruptedError:break
                except Exception as e:record_error(key,st,e)
            if self.stop.is_set():return
            if ultra:
                pairs=candidates(data,self.stop)
            else:
                pairs=[(i,j) for i in range(len(data)) for j in range(i+1,len(data))]
            total=len(pairs); bad=set(); indexes={}
            for done,(i,j) in enumerate(pairs,1):
                if self.stop.is_set():break
                self.q.put(('progress',done,total,('Comparisons {done}/{total}',dict(done=done,total=total))))
                a,b=data[i],data[j]
                if a[0] in bad or b[0] in bad:continue
                for key in (a[0],b[0]):
                    if key not in dense:
                        try:dense[key]=detail(key,stats[key])
                        except InterruptedError:return
                        except Exception as e:bad.add(key);record_error(key,stats[key],e)
                    if key in dense and key not in indexes:indexes[key]=prepare(dense[key][3])
                if a[0] in bad or b[0] in bad:continue
                af,bf=dense[a[0]],dense[b[0]]
                hit=compare(af[3],bf[3],threshold,indexes[b[0]],self.stop,step,indexes[a[0]])
                if hit:
                    count+=1;self.q.put(('hit',(a[0],a[1],af),(b[0],b[1],bf),hit))
        except Exception as e:errors.append(str(e))
        finally:
            if db:db.close()
            self.q.put(('done',count,errors,self.stop.is_set(),failures,cached,time.monotonic()-started))
    def poll(self):
        try:
            for _ in range(100):
                m=self.q.get_nowait(); typ=m[0]
                if typ=='progress':self.progress.config(maximum=max(1,m[2]),value=m[1]);self.set_status(m[3][0],**m[3][1])
                elif typ=='hit':
                    _,a,b,(score,cov,off)=m; parent=self.tree.insert('','end',text=self.t('Match: {score:.0%} / overlap {cov:.0%}',score=score,cov=cov),open=True,values=('','','','',f'{off:+d} s',''))
                    self.match_labels[parent]=(score,cov)
                    for path,size,(w,h,d,_) in sorted((a,b),key=lambda v:(v[2][0]*v[2][1],v[1]/max(v[2][2],.01)),reverse=True):
                        node=self.tree.insert(parent,'end',text=Path(path).name,values=(f'{w} × {h}',f'{size/1048576:.1f}',f'{d:.1f}',f'{size*8/max(d,.01)/1e6:.2f}',f'{score:.0%}',path));self.paths[node]=path
                elif typ=='error_file':
                    _,path,size,reason,eligible=m;node=self.errtree.insert('','end',text=Path(path).name,values=('?' if size is None else f'{size/1048576:.1f}',error_text(self.lang,reason),path))
                    self.error_labels[node]=reason
                    if eligible:self.error_paths[node]=path
                    self.error_count+=1;self.refresh_error_tab()
                elif typ=='done':
                    self.running=False;self.start.config(state='normal');self.set_status(('Cancelled' if m[3] else 'Finished')+': {pairs} pairs, {errors} unreadable, {cached} cache hits, {minutes:.1f} min',pairs=m[1],errors=m[4],cached=m[5],minutes=m[6]/60);
                    if m[2]:messagebox.showwarning(self.t('Scan error'),'\n'.join(m[2][:12]))
        except queue.Empty:pass
        self.root.after(100,self.poll)
    def active(self):
        return (self.errtree,self.error_paths) if self.tabs.select()==str(self.error_tab) else (self.tree,self.paths)
    def open(self):
        tree,paths=self.active()
        for node in tree.selection():
            if node in paths or tree is self.errtree:
                try:os.startfile(paths.get(node,tree.set(node,"path")))
                except OSError as e:messagebox.showerror(self.t('Open'),str(e))
                break
    def delete(self):
        if self.running:messagebox.showinfo(self.t('Scan'),self.t('Please finish the scan first.'));return
        tree,paths=self.active();selected={paths[n] for n in tree.selection() if n in paths}
        if not selected:
            if tree is self.errtree and tree.selection():messagebox.showinfo(self.t('Note'),self.t('These errors are not eligible for deletion (e.g. access errors or missing image features).'))
            return
        # Never allow both members of a reported pair to be removed in one operation.
        for group in self.tree.get_children():
            members={self.paths[n] for n in self.tree.get_children(group) if n in self.paths}
            if members and members<=selected:messagebox.showerror(self.t('Safety'),self.t('Keep at least one file from each matching pair.'));return
        if not messagebox.askyesno(self.t('Recycle bin'),(self.t('Unreadable does not necessarily mean damaged. Please check first.')+'\n\n' if tree is self.errtree else '')+self.t('Move {count} file(s) to the recycle bin?',count=len(selected))+'\n'+'\n'.join(sorted(selected)[:10])):return
        for path in selected:
            try:
                st=Path(path).stat()
                if (st.st_size,st.st_mtime_ns)!=self.snapshots.get(path): raise ValueError('File changed since scan; please scan again.')
                send2trash(path)
            except Exception as e:messagebox.showerror(self.t('Recycle bin'),f'{path}: {error_text(self.lang,str(e))}');continue
            for node,p in list(self.error_paths.items()):
                if p==path:self.errtree.delete(node);self.error_labels.pop(node,None);self.error_paths.pop(node,None);self.error_count-=1
            self.refresh_error_tab()
            for node,p in list(self.paths.items()):
                if p==path:
                    parent=self.tree.parent(node)
                    for child in self.tree.get_children(parent):self.paths.pop(child,None)
                    self.tree.delete(parent);self.match_labels.pop(parent,None)

if __name__=='__main__':
    root=tk.Tk();App(root);root.mainloop()
