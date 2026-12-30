#!/usr/bin/env python3
"""debreath.py IN.wav OUT.wav [--report]
Ducks audible breaths (inhales) in a TTS clip by DUCK_DB (default -32 dB), leaving every other sample untouched.
Frames of 10 ms. A frame is a breath candidate when it is
  quieter than speech (rel < -14 dB from the clip's 95th-percentile frame level) but above the floor (rel > FLOOR, -55 dB),
  not a voiced tail (low-band share <= 0.85 or zero-crossing rate >= 0.10),
  not fricative-like (high-band share above 3 kHz < 0.45).
Candidate runs >= 60 ms become ducked spans (25 ms fades inside the span); a span may not touch a speech frame
(rel >= -14) on either side by less than 15 ms. Output has exactly the input's length and sample rate."""
import os, sys, json, subprocess, numpy as np
# v2 (29 Nov, Ahmed: "يهدي اكتر شوية"): duck deeper (-20 -> -32 dB), catch quieter and shorter breaths.
DUCK_DB = float(os.environ.get("DUCK_DB", -32.0)); FADE = 0.025; FR = 0.010; MIN_RUN = 0.060; GUARD = 0.015; FLOOR = -55.0
def read(path):
    info = json.loads(subprocess.run(["ffprobe","-v","error","-show_streams","-of","json",path],capture_output=True,text=True).stdout)["streams"][0]
    sr, ch = int(info["sample_rate"]), int(info["channels"])
    raw = subprocess.run(["ffmpeg","-v","error","-i",path,"-f","f32le","-ac",str(ch),"-ar",str(sr),"-"],capture_output=True).stdout
    return np.frombuffer(raw, dtype=np.float32).reshape(-1, ch).copy(), sr, info
def write(path, x, sr, codec):
    p = subprocess.run(["ffmpeg","-v","error","-y","-f","f32le","-ar",str(sr),"-ac",str(x.shape[1]),"-i","-","-c:a",codec,path],input=x.astype(np.float32).tobytes())
    assert p.returncode == 0
def spans_of(x, sr):
    m = x.mean(1); w = int(FR*sr); n = len(m)//w; fr = m[:n*w].reshape(n, w)
    rms = 20*np.log10(np.sqrt((fr**2).mean(1))+1e-9); rel = rms - np.percentile(rms, 95)
    spec = np.abs(np.fft.rfft(fr*np.hanning(w), axis=1))**2; f = np.fft.rfftfreq(w, 1/sr); tot = spec.sum(1)+1e-12
    low = spec[:, f < 1000].sum(1)/tot; hi = spec[:, f > 3000].sum(1)/tot
    zc = (np.abs(np.diff(np.sign(fr), axis=1)) > 0).mean(1)
    speech = rel >= -14
    voiced_tail = (low > 0.85) & (zc < 0.10)
    fricative = hi >= 0.45                       # any frame dominated by energy above 3 kHz (s, sh, kh tails) is kept
    cand = (~speech) & (rel > FLOOR) & ~voiced_tail & ~fricative
    out = []; i = 0; g = int(round(GUARD/FR))
    while i < n:
        if not cand[i]: i += 1; continue
        j = i
        while j < n and cand[j]: j += 1
        a, b = i, j
        while a < b and speech[max(a-g,0):a].any(): a += 1          # keep a guard after speech
        while b > a and speech[b:min(b+g,n)].any(): b -= 1          # and before the next speech
        short = (b - a)*FR < 0.080                                   # 60-80 ms runs must be clearly quieter than speech
        if (b - a)*FR >= MIN_RUN and not (short and rel[a:b].max() > -18):
            out.append((a*FR, b*FR, round(float(rel[a:b].max()),1), round(float(low[a:b].mean()),2), round(float(zc[a:b].mean()),2)))
        i = j
    return out
def apply(x, sr, spans):
    gain = np.ones(len(x)); d = 10**(DUCK_DB/20); fl = int(FADE*sr)
    for a, b, *_ in spans:
        s, e = int(a*sr), int(b*sr); L = e - s
        if L <= 2*fl: continue
        env = np.full(L, d); env[:fl] = np.linspace(1, d, fl); env[-fl:] = np.linspace(d, 1, fl)
        gain[s:e] = np.minimum(gain[s:e], env)
    return x*gain[:, None], gain
if __name__ == "__main__":
    src, dst = sys.argv[1], sys.argv[2]
    x, sr, info = read(src); sp = spans_of(x, sr); y, gain = apply(x, sr, sp)
    codec = {"pcm_s16le":"pcm_s16le","pcm_f32le":"pcm_f32le","pcm_s24le":"pcm_s24le"}.get(info["codec_name"], "pcm_f32le")
    write(dst, y, sr, codec)
    y2, sr2, _ = read(dst)
    assert sr2 == sr and len(y2) == len(x), (len(y2), len(x))
    untouched = gain >= 0.999999
    diff = np.abs(y2[untouched] - x[untouched]).max() if untouched.any() else 0
    print(json.dumps({"clip": src.split("/")[-1], "dur": round(len(x)/sr, 3), "ducked": [(round(a,2), round(b,2), r, l, z) for a, b, r, l, z in sp],
                      "ducked_s": round(float((~untouched).sum())/sr, 2), "max_diff_outside": float(round(diff, 6))}, ensure_ascii=False))
