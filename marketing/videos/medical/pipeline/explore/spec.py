# spectrogram + energy + high-band (fricative) energy, 0.1 s grid, labelled every 0.5 s -> explore/spec/<id>.png
import subprocess, sys, numpy as np
from PIL import Image, ImageDraw
for lid in sys.argv[1:]:
    raw = subprocess.run(["ffmpeg","-v","error","-i",f"vo/lines/{lid}.wav","-f","f32le","-ac","1","-ar","16000","-"],capture_output=True).stdout
    x = np.frombuffer(raw, np.float32); hop=80; win=512; PX=2  # 5 ms hop, 2 px per hop -> 400 px/s
    fr = np.array([x[i:i+win]*np.hanning(win) for i in range(0,len(x)-win,hop)])
    S = np.abs(np.fft.rfft(fr,axis=1))[:, :256]  # 0..8 kHz
    db = 20*np.log10(S+1e-6); db = np.clip((db-db.max()+70)/70,0,1)
    n=len(fr); Wd=n*PX; Hs=256; Hb=120
    im = Image.new("RGB",(Wd+40,Hs+2*Hb+30),(255,255,255)); d=ImageDraw.Draw(im)
    spec = (255*(1-db[:, ::-1].T)).astype(np.uint8); sp=Image.fromarray(spec).resize((Wd,Hs)); im.paste(sp.convert("RGB"),(0,0))
    e = 20*np.log10(np.sqrt((fr**2).mean(1))+1e-9); e=np.clip((e-e.max()+50)/50,0,1)
    hi = 20*np.log10(S[:,96:].mean(1)+1e-9); hi=np.clip((hi-hi.max()+40)/40,0,1)
    for k in range(n-1):
        d.line([(k*PX,Hs+Hb-e[k]*Hb),((k+1)*PX,Hs+Hb-e[k+1]*Hb)],fill=(0,0,200),width=2)
        d.line([(k*PX,Hs+2*Hb-hi[k]*Hb),((k+1)*PX,Hs+2*Hb-hi[k+1]*Hb)],fill=(200,0,0),width=2)
    T=len(x)/16000
    for j in range(int(T*10)+1):
        X=j*0.1*16000/hop*PX; d.line([(X,0),(X,Hs+2*Hb)],fill=(0,160,0) if j%5==0 else (200,200,200),width=1)
        if j%5==0: d.text((X+2,Hs+2*Hb+5),f"{j/10:.1f}",fill=(0,0,0))
    im.save(f"explore/spec/{lid}.png"); print(lid, im.size)
