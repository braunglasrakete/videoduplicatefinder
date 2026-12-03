import os,tempfile,tkinter as tk
from string import Formatter
from translations import LANGUAGES,TABLE,tr,error_text
from video_duplicates import App,load_language,GPU_MODES,decoder_options

def test():
    for lang, table in TABLE.items():
        for k,v in table.items():
            assert sorted((f,s) for _,f,s,_ in Formatter().parse(k) if f)==sorted((f,s) for _,f,s,_ in Formatter().parse(v) if f)
    with tempfile.TemporaryDirectory() as tmp:
        os.environ['LOCALAPPDATA']=tmp
        root=tk.Tk();root.withdraw();app=App(root)
        assert app.lang=='en'
        app.mode_box.current(1);app.gpu_box.current(1)
        a=('a.mp4',100,[1280,720,20,[1,2,3]])
        b=('b.mp4',200,[1920,1080,20,[1,2,3]])
        app.q.put(('hit',a,b,(.95,.8,6)))
        app.q.put(('error_file','bad.mp4',0,'No video stream found – FFmpeg diagnostic',True))
        app.q.put(('progress',1,2,('Comparisons {done}/{total}',dict(done=1,total=2))))
        app.poll()
        for i,lang in enumerate(LANGUAGES):
            app.language_box.current(i);app.change_language();root.update_idletasks()
            assert app.lang==load_language()==lang
            assert app.mode_box.current()==1 and app.gpu_box.current()==1
            assert app.start.cget('text')==tr(lang,'Start scan')
            assert app.status.get()==tr(lang,'Comparisons {done}/{total}',done=1,total=2)
            assert app.tree.item(app.tree.get_children()[0],'text')==tr(lang,'Match: {score:.0%} / overlap {cov:.0%}',score=.95,cov=.8)
            assert app.errtree.set(app.errtree.get_children()[0],'reason')==tr(lang,'No video stream found')+' – FFmpeg diagnostic'
            assert app.tabs.tab(app.error_tab,'text')==tr(lang,'Unreadable ({count})',count=1)
        root.destroy()
    assert decoder_options(GPU_MODES[1])==['d3d11va','cpu']
    print('Seven locales: live UI, existing results, status, saved preference, mode preservation passed')
if __name__=='__main__':test()
