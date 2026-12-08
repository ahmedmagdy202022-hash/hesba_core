# luma std of every frame (192x108 gray) -> the lowest values and where (blank / near-plain frames); usage: python3 explore/frames_std.py video.mp4
import subprocess, sys, numpy as np
v = sys.argv[1]; W, H = 192, 108
raw = subprocess.run(["ffmpeg", "-v", "error", "-i", v, "-vf", f"scale={W}:{H},format=gray", "-f", "rawvideo", "-"], capture_output=True).stdout
f = np.frombuffer(raw, np.uint8).reshape(-1, H, W).astype(np.float32); s = f.std(axis=(1, 2)); m = f.mean(axis=(1, 2))
print("frames", len(f), "first frame std %.1f mean %.1f" % (s[0], m[0]))
idx = np.argsort(s)[:12]
for i in sorted(idx): print(f"  t {i / 30:6.2f}  std {s[i]:5.1f}  mean {m[i]:5.1f}")
