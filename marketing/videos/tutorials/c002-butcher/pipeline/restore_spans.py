# Undo de-breath ducking on spans that start inside the spoken part of a word (< 0.35 s after the word's onset,
# word onsets from ElevenLabs' timestamps). Outside ducked spans debreath output == original, so copying
# the original over [start-30ms, end+30ms] restores the span exactly.
import numpy as np, subprocess, sys
RESTORE = {"01": [(3.24, 3.40)], "02": [(1.46, 1.57)], "09": [(2.27, 2.33)], "11": [(4.19, 4.31)]}
def read(p):
    return np.frombuffer(subprocess.check_output(["ffmpeg","-v","error","-i",p,"-f","f32le","-ac","1","-ar","44100","-"]),dtype=np.float32).copy()
for clip, spans in RESTORE.items():
    o, c = read(f"vo/orig/{clip}.wav"), read(f"vo/clean/{clip}.wav")
    assert len(o) == len(c)
    for s, e in spans:
        a, b = int((s - .03) * 44100), int((e + .03) * 44100); c[a:b] = o[a:b]
    subprocess.run(["ffmpeg","-v","error","-y","-f","f32le","-ar","44100","-ac","1","-i","-","-c:a","pcm_s16le",f"vo/clean/{clip}.wav"],input=c.tobytes(),check=True)
    print(clip, "restored", spans)
