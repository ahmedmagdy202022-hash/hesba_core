# Audio-only rebuild: reuse the renderer's audio() and remux with the existing silent picture.
import sys, os, importlib.util, subprocess
folder, mod, build, out = sys.argv[1:5]
os.chdir(folder); sys.path.insert(0, folder); sys.argv = [mod]
spec = importlib.util.spec_from_file_location("r", mod); r = importlib.util.module_from_spec(spec); spec.loader.exec_module(r)
r.audio(f"{build}/audio/mix.wav")
subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", f"{build}/video.mp4", "-i", f"{build}/audio/mix.wav", "-map", "0:v", "-map", "1:a", "-c:v", "copy",
                "-c:a", "aac", "-b:a", "160k", "-ar", str(r.SR), "-movflags", "+faststart", "-t", f"{r.TOTAL:.3f}", out], check=True)
lv, tp = r.ebur(out); print(out, round(r.dur(out), 3), lv, tp)
