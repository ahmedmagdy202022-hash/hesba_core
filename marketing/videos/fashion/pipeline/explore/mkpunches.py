"""November 2026 punches for the two seeded staff (device numbers = their codes DEMO-REP-1/2), Fridays off, a few late days and
one absence each -> demo_data/attendance_nov_2026.csv (uploaded through «ملف البصمة» by prep_data.js punches)"""
import datetime, random
r = random.Random(11); rows = ["No,Date,Time"]
for code, absent, late in (("DEMO-REP-1", {18}, {9, 23}), ("DEMO-REP-2", {12}, {4, 25})):
    for d in range(1, 31):
        day = datetime.date(2026, 11, d)
        if day.weekday() == 4 or d in absent: continue          # Friday off; one absence
        tin = (9, 20 + r.randint(0, 15)) if d in late else (8, 45 + r.randint(0, 14))
        tout = (17, r.randint(0, 35))
        rows += [f"{code},{day},{tin[0]:02d}:{tin[1]:02d}", f"{code},{day},{tout[0]:02d}:{tout[1]:02d}"]
open("demo_data/attendance_nov_2026.csv", "w").write("\n".join(rows) + "\n"); print(len(rows) - 1, "punches")
