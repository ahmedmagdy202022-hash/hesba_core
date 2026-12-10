# Video 1 timeline -> frames.json (unique frames for compose.js) + schedule.json (frame, start, dur) + voice placement.
import json, subprocess
S = json.load(open("states.json"))
L, C = S["login"]["boxes"], S["chg"]["boxes"]
DASH_TITLE = {"x": 845, "y": 38, "w": 130, "h": 30}
URL = "https://hesba.example/login/"
URL_PW = "https://hesba.example/profile/password/"
URL_D = "https://hesba.example/dashboard/"
def dur(i): return float(subprocess.check_output(["ffprobe","-v","error","-show_entries","format=duration","-of","csv=p=0",f"vo/clean/{i:02d}.wav"]))
D = {i: dur(i) for i in range(1, 13)}
CAP = {2:"افتح رابط الدخول",3:"احفظ الصفحة في المتصفح",4:"«اسم المستخدم» و«كلمة المرور»",5:"«الدخول إلى حسبة»",
       6:"«لازم تغيّر كلمة السر قبل ما تكمّل.»",7:"«كلمة السر الحالية»",8:"«كلمة السر الجديدة» ثم «تأكيد كلمة السر الجديدة»",
       9:"٨ حروف على الأقل، ومش أرقام بس",10:"«حفظ»",11:"لوحة القيادة",12:"كلمة السر الجديدة سرّك"}
frames, sched, voice = {}, [], []
def F(**kw):
    key = json.dumps(kw, sort_keys=True, ensure_ascii=False)
    for k, v in frames.items():
        if v["_k"] == key: return k
    fid = f"f{len(frames):03d}"; frames[fid] = dict(kw, _k=key); return fid
LEAD, TAIL = 0.45, 0.65
t = 0.0
def line(i, events, lead=LEAD, tail=TAIL):
    """events: list of (time_in_clip, frame_id); first must be at <=0 (shown from segment start)."""
    global t
    seg = lead + D[i] + tail
    voice.append({"line": i, "at": round(t + lead, 3), "dur": D[i]})
    pts = [(max(0.0, lead + a), f) for a, f in events] + [(seg, None)]
    for (a, f), (b, _) in zip(pts, pts[1:]):
        if b - a > 1e-3: sched.append({"f": f, "start": round(t + a, 3), "dur": round(b - a, 3)})
    t += seg
def typing(prefix, n, t0, t1, base):
    step = (t1 - t0) / n
    return [(t0 + step * (k - 1), F(**base, shot=f"{prefix}{k:02d}")) for k in range(1, n + 1)]
# 1: title card
line(1, [(-1, F(card="title", title="أول دخول إلى حِسبة", sub="فيديو 1 من 8"))], lead=0.8, tail=0.7)
# 2: blank browser, then the login page
line(2, [(-1, F(shot=None, url=URL, cap=CAP[2])), (1.4, F(shot="login", url=URL, cap=CAP[2]))])
# 3: bookmark star
line(3, [(-1, F(shot="login", url=URL, cap=CAP[3])), (0.2, F(shot="login", url=URL, cap=CAP[3], hl_star=True)),
         (2.05, F(shot="login", url=URL, cap=CAP[3], hl_star=True, star=True))])
# 4: username then password
b4 = dict(url=URL, cap=CAP[4], star=True)
ev = [(-1, F(shot="login", **b4)), (0.45, F(shot="u00", hl=[L["user"]], **b4))]
ev += typing("u", 10, 0.75, 1.55, dict(hl=[L["user"]], **b4))
ev += [(2.25, F(shot="p00", hl=[L["pass"]], **b4))] + typing("p", 12, 2.5, 3.7, dict(hl=[L["pass"]], **b4))
line(4, ev)
b5 = dict(url=URL, cap=CAP[5], star=True)
line(5, [(-1, F(shot="p12", **b5)), (0.35, F(shot="p12", hl=[L["btn"]], **b5))])
b6 = dict(url=URL_PW, cap=CAP[6])
line(6, [(-1, F(shot="chg", **b6)), (0.9, F(shot="chg", hl=[C["sub"]], **b6))])
b7 = dict(url=URL_PW, cap=CAP[7])
line(7, [(-1, F(shot="c00", hl=[C["cur"]], **b7))] + typing("c", 12, 0.45, 2.0, dict(hl=[C["cur"]], **b7)))
b8 = dict(url=URL_PW, cap=CAP[8])
ev = [(-1, F(shot="c12", **b8)), (0.8, F(shot="n00", hl=[C["new"]], **b8))] + typing("n", 12, 1.0, 2.5, dict(hl=[C["new"]], **b8))
ev += [(2.7, F(shot="k00", hl=[C["conf"]], **b8))] + typing("k", 12, 2.9, 4.4, dict(hl=[C["conf"]], **b8))
line(8, ev)
b9 = dict(url=URL_PW, cap=CAP[9], shot="k_done")
line(9, [(-1, F(rules=1, **b9)), (2.6, F(rules=2, **b9)), (4.3, F(rules=3, **b9))])
b10 = dict(url=URL_PW, cap=CAP[10], shot="k_done")
line(10, [(-1, F(hl=[C["btn"]], **b10))])
b11 = dict(url=URL_D, cap=CAP[11])
line(11, [(-1, F(shot="dash", **b11)), (2.85, F(shot="dash", hl=[DASH_TITLE], **b11))])
line(12, [(-1, F(shot="dash2", url=URL_D, cap=CAP[12]))])
# end card
sched.append({"f": F(card="end", title="كلمة السر الجديدة سرّك", sub="حِسبة"), "start": round(t, 3), "dur": 2.6}); t += 2.6
for v in frames.values(): v.pop("_k")
json.dump(frames, open("frames.json", "w"), ensure_ascii=False, indent=1)
json.dump({"total": round(t, 3), "sched": sched, "voice": voice}, open("schedule.json", "w"), ensure_ascii=False, indent=1)
print(len(frames), "frames", round(t, 2), "s")
