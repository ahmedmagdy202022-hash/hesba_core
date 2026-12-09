import json, subprocess, sys
J = json.load(open("schedule.json")); OUT = sys.argv[1] if len(sys.argv) > 1 else "out/v1.mp4"
import os; os.makedirs("out", exist_ok=True)
# picture: concat stills with exact durations (frame-accurate at 30 fps)
with open("concat.txt", "w") as f:
    acc = 0.0; fr_prev = 0
    for s in J["sched"]:
        acc += s["dur"]; fr = round(acc * 30); d = (fr - fr_prev) / 30; fr_prev = fr
        f.write(f"file 'layers/{s['f']}.png'\nduration {d:.5f}\n")
    f.write(f"file 'layers/{J['sched'][-1]['f']}.png'\n")
T = J["total"]
subprocess.run(["ffmpeg","-v","error","-y","-f","concat","-safe","0","-i","concat.txt",
  "-vf",f"fps=30,format=yuv420p,fade=t=in:st=0:d=0.5,fade=t=out:st={T-0.6:.2f}:d=0.6","-t",f"{T:.3f}",
  "-c:v","libx264","-preset","medium","-crf","18","-tune","stillimage","video.mp4"],check=True)
# voice: each clean clip at its time
ins, flt = [], []
for k, v in enumerate(J["voice"]):
    ins += ["-i", f"vo/clean/{v['line']:02d}.wav"]
    ms = int(round(v["at"] * 1000)); flt.append(f"[{k}:a]adelay={ms}|{ms},apad[a{k}]")
n = len(J["voice"])
flt.append("".join(f"[a{k}]" for k in range(n)) + f"amix=inputs={n}:normalize=0:dropout_transition=0,atrim=0:{T:.3f},loudnorm=I=-16:TP=-2:LRA=7[out]")
subprocess.run(["ffmpeg","-v","error","-y",*ins,"-filter_complex",";".join(flt),"-map","[out]","-ar","48000","-ac","2","voice.wav"],check=True)
subprocess.run(["ffmpeg","-v","error","-y","-i","video.mp4","-i","voice.wav","-map","0:v","-map","1:a","-c:v","copy","-c:a","aac","-b:a","160k","-movflags","+faststart","-shortest",OUT],check=True)
print(OUT, T)
