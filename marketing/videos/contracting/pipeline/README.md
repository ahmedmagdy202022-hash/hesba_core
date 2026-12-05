# Hesba contracting promo (third video of the series)

`hesba-contracting-promo.mp4`: 1920x1080, 30 fps, H.264 (CRF 18, BT.709) + AAC 160 kb/s 48 kHz, `+faststart`.
**60.27 s (ffprobe 60.267; timeline 60.25), 12.3 MB, −16.3 LUFS integrated, true peak −2.4 dBTP** (ebur128 on the mp4; full report `check/report.txt`, `check.py`: 0 problems). Timeline: `check/timeline.md` and `build/timeline.json`.
The narration alone, levelled and on the video's timeline: `out/hesba-contracting-promo-voice.mp3`.
Contact sheet: `check/contact.png` (one frame per scene) and `check/contact_3s.png` (a frame every 3 s). Full-size frames at every outline, push and screen change: `check/full/`.

Built 29 Nov 2026 from `../wt-fixdemo` (branch with the cleaned demo seeds, `9441d69`, run read-only) with the pipeline of `../promo-restaurants/` copied and adapted
(`capture.js`, `prep_data.js`, `prep.py`, `frames.js`, `render.py`, `check.py`, `contact.py`, `p.json`, `script.json`, `captions_brief.json`, `build.sh`, `serve.sh`, `env.sh`, `mkbox.js`).
The look, layout, band, cards, transitions, pacing constants and music are the siblings', unchanged. New helpers: `login.js` (signs in as the seeded «المدير» user of the same box), `look.js` (off-camera page dumps), `explore/dips.py` (energy dips of a clip, for the cues).
Nothing in `../promo-restaurants/`, `../video-retail/`, `../wt-fixdemo/` or the repository was changed; no commits, no pushes, no audio generated, no paid or external calls.
The voice clips are the ready ones in `vo/lines/` (p6b, p8, p9 are byte-identical to the restaurants clips, md5 checked).

## Rebuild
```
./build.sh                                   # about 2.2 min: static, migrate, demo templates (contracting:general only) -> env/
(setsid ./serve.sh &)                        # port 8093 (the siblings use 8097 / 8099), DEMO_MODE + DEMO_SANDBOXES, local SQLite in env/
export NODE_PATH=$(npm root -g)
node mkbox.js contracting general            # fresh sandbox (owner «م. طارق الجندي») -> explore/state-general.json
node prep_data.js all                        # the demo data below, through the product's screens (about 20 s)
node login.js manager                        # the box's seeded «المدير» user (demo password) -> explore/state-manager.json
node capture.js                              # every shot; visible-text scan -> shots/names.json (exit 2 on any problem)
python3 prep.py                              # 2x on-video size -> build/img; outline rects -> build/p_resolved.json
node frames.js                               # layers -> build/layers (fonts, caption text = script.json, no overflow)
python3 render.py x --tl                     # timeline + cue table + geometry checks (phone never cropped, outlines inside, band opaque)
python3 render.py hesba-contracting-promo.mp4 --jobs 4     # about 12 min; writes build/timeline.json and out/hesba-contracting-promo-voice.mp3
python3 check.py                             # format, faststart, loudness, captions, caption time; check/contact.png, check/contact_3s.png, check/full/
pkill -f "gunicorn config.wsgi --bind 127.0.0.1:8093"
```
Re-capturing on another day changes the dates on screen (the template is built relative to today); re-check the shots and `p.json` after a re-capture.
Note on this build: the first run of `prep_data.js projects` set the new projects' dates on the hidden field only (the page's date box overwrote them with today / blank);
the `dates` step then set them through each project's «تعديل المشروع» form. `projects` now types into the visible date box, so a fresh run gets the dates right at once (checked on a second throwaway sandbox, `STATE=explore/state-test.json node prep_data.js projects`: all three dates saved; `dates` re-applies the same values).

## Demo data (scratch box only, as the demo owner «م. طارق الجندي», all through the product's own screens: `prep_data.js`, log in `explore/prep_log.txt`)
Start: the try-it demo «مقاولات» («حِسبة للمقاولات (تجريبي)»).
- `projects` (+ `dates`): three projects through the list page's «مشروع جديد» form, status «شغال», no claims:
  P-0004 «برج إداري - المعادي» (شركة النور للتطوير العقاري, 4,850,000, «المعادي، القاهرة», 2026-09-01 → 2027-12-31);
  P-0005 «مجمع عيادات - أكتوبر» (شركة الدلتا للاستثمار, 2,640,000, «6 أكتوبر، الجيزة», 2026-10-15 → 2027-09-30);
  P-0006 «مخازن لوجستية - العاشر» (شركة النور للتطوير العقاري, 3,275,000, «العاشر من رمضان، الشرقية», 2026-11-01 → 2027-08-31).
- `staff`: «سمير عادل» مندوب عملاء → «أمين مخزن»; «هالة مصطفى» مندوب عملاء → «مهندسة تنفيذ» (through each employee's page). The seeded attendance (Nov 2026) and the posted 2026-10 payroll run were used as they are; the payroll page has no job-title column.
- `assets` (fixed assets already on, with the seeded office asset FA-00001): FA-00002 «حفّار» (850,000, salvage 85,000, from 2026-03-01, 96 months), FA-00003 «خلاطة خرسانة» (180,000, 15,000, 2026-05-01, 60), FA-00004 «سقالات معدنية» (95,000, 5,000, 2026-06-01, 48); category «معدات وماكينات», «لا (أصل موجود قبل كده)» (no cash moves). FA-00002 is filmed.
- Nothing of the main project (quantities, claims, budget, posted documents) was edited. Nothing on the filmed screens is submitted by `capture.js` (the p7 form is only typed).

## Who is on camera
The projects list (p1, p7), the project overview pages (p1 materials, p6 P-0003) and their phone views are filmed as the box's seeded «المدير» user: that role has no profit-report permission, so the product itself leaves out the list's «الربح» column (owner view: «828,798.75», «خسارة 600.00») and the project page's «الربح (هامش الربح 82%)» tile. Everything else is filmed as the owner. Both users see the same sidebar.

## Real names and forbidden wording
`capture.js` scans the visible text of every shot (BANNED: the real banks, «بنك (1)», «بنك (2)», «owner», «الربح»/«ربح», «هامش», «خسارة»/«خسران», «مستحقات على المشاريع», «مبيعات اليوم», «ضريب», «مندوب», «المحل», the brief's banned words and the demo chrome). Result per shot: `shots/names.json` (`visible` = could be in the frame: empty on every shot; `allowed_visible` = allowed with the stated reason; `dom_only` = in the page but off screen).
Allowed: «الربح (10%)» on the tender study (p6, asked for by the brief) and the tenders page intro sentence «...ونسبة المصاريف العامة والربح» (p3, no figure); «اتفوتر (من غير ضريبة)» as a column / tile label on the projects list and P-0003 (not a tax row); «ضريبة كسب العمل» on the payroll tiles (as the approved sibling p6b).
People and companies on screen (customers, subcontractors, staff) are the generic seed names, left as seeded and not checked against real organisations (`sort -u shots/*.txt` read in full; no bank, brand or courier name): شركة الدلتا للاستثمار, شركة النور للتطوير العقاري, م. أحمد عبد الله, مدارس المستقبل الخاصة, شركة الأفق للتطوير العمراني, مؤسسة الوادي للتوريدات, سمير عادل, م. سامح فوزي, هالة مصطفى. No bank name is on any filmed frame (the cheques block and «الدفعات وضمان الأعمال» are not filmed).

## Shots and choices
Scene table with every cue: `check/timeline.md`. Departures from the brief:
- p3: the dashboard's projects panel cannot be filmed as briefed by any user: «مستحقات على المشاريع» (1,001,000.00, the known "owed" defect) sits in the panel's first row next to «قيمة العقود» / «اتفوتر من العقود» and needs the same permission, and the owner's panel also has «مشاريع خسرانة 1». Nearest truthful screens for «من العطاء لحد آخر مستخلص»: the tenders list (outlined on «من العطاء») and the main project's claims list scrolled to its end, the latest claim (3, draft) outlined on «لحد آخر مستخلص».
- p1: the materials-issued table («الخامات المصروفة للموقع») is outlined on «والمصاريف بتجري»; the linked expenses table is 2,000 px further down the same page (after the issue and return forms) and does not fit one screen.
- p1 phone: the site diary day (28 Nov) at phone width, scrolled to weather / crew / equipment / work done. The photos are small placeholder thumbnails next to «ضافها owner», so they are left out of the frame.
- p6: starts on the won tender's study (the line opens with «ودراسة العطاء»), study tiles outlined, then the «اترسّى واتعمل منه المشروع P-0003» note and badge, then P-0003's page.
- p7: the projects page has no separate «مشروع جديد» button: the form is inline under the list, so its heading is outlined, then the form is shown typed («مول تجاري - الشروق», شركة الدلتا للاستثمار, 5,600,000, «الشروق، القاهرة», ends 31/03/2028; not saved).

## Notes for review
- p1's caption is fully on from the first frame (the first scene has no fade-in) to 4.29 s; `check.py` counts from 0.8 s and prints 3.49 s. p8 3.76 s as in the siblings.
- p6b keeps the sibling clip and cues: the attendance outline reaches about 75–80 % before the payroll crossfade starts (same in the siblings).
- Product oddities seen (not patched): the dashboard tile «مستحقات على المشاريع» shows 1,001,000.00 against 200,310.00 on the list and project pages (separate fix task); «مشاريع خسرانة» counts P-0002 (nothing billed, 600.00 of cost); the owner's projects list at 1024 px cuts the «الحالة» column (the manager view fits); the claim totals tiles wrap the minus sign onto its own line (p4); the phone's floating bottom bar covers the last figure on P-0003 (p6 phone); «عطاء جديد» wraps onto two lines at 1024 px; the project date box overwrites a hidden-field value on save (seen while scripting, not a user-facing defect).
- A second throwaway sandbox (`env/boxes/t9Hi…`, `explore/state-test.json`) exists only to test the fixed `projects` step; it holds the same three projects and is not filmed.

## Owner notes, 29 Nov: two words and the breath sounds
- **Two words.** The owner said two words were mispronounced: «عمالة» (p5) and «يترسّى» (p6). Four numbered whole-line takes with other words of the same meaning were recorded once each (489 credits); he chose «وأجور العمّال» and «أول ما تاخد المناقصة». Both are now in `vo/lines_orig/p5.wav` and `p6.wav`; the old takes are kept in `vo/old_p5_p6/`. Their cues were re-measured from the new clips (silencedetect −30 dB, 25 ms) and are in `p.json` → `lines.p5` / `lines.p6` (`words` lists the onsets). The video was fully re-rendered, because p5 is 0.44 s longer and p6 0.25 s shorter.
- **Breath sounds.** Inhales are ducked by 32 dB with `debreath.py` (from `vo/lines_orig` into `vo/lines`). Speech and clip lengths are unchanged, and the shared clips p6b/p8/p9 stay identical to the siblings. Details are in the retail pipeline README, "Breath reduction (29 Nov)". `remix.py` rebuilds the audio alone on an existing picture; it was not needed here because the picture changed.
