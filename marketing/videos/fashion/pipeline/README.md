# Hesba clothing and shoes promo (fourth video of the series)

`hesba-fashion-promo.mp4`: 1920x1080, 30 fps, H.264 (CRF 18, BT.709) + AAC 160 kb/s 48 kHz, `+faststart`.
**62.23 s (ffprobe 62.235; timeline 62.23), 12.8 MB, −16.3 LUFS integrated, true peak −2.4 dBTP** (ebur128 on the mp4; full report `check/report.txt`, `check.py`: 0 problems). Timeline: `check/timeline.md` and `build/timeline.json`.
The narration alone, levelled and on the video's timeline: `out/hesba-fashion-promo-voice.mp3`.
Contact sheet: `check/contact.png` (one frame per scene) and `check/contact_3s.png` (a frame every 3 s). Full-size frames at every outline, screen change and card: `check/full/`.

Built 1 Dec 2026 from `../src-dec1` (develop `e5d613b`, run read-only; `git status` clean afterwards) with the pipeline of `../promo-contracting/` copied and adapted
(`capture.js`, `prep_data.js`, `prep.py`, `frames.js`, `render.py`, `check.py`, `contact.py`, `p.json`, `script.json`, `captions_brief.json`, `build.sh`, `serve.sh`, `env.sh`, `mkbox.js`, `look.js`).
Look, layout, band, cards, transitions, pacing constants and music are the siblings', unchanged. New helpers: `explore/spec.py` (spectrogram + energy + 3–8 kHz band of a clip, for the cues; images in `explore/spec/`), `explore/mkpunches.py` (the attendance file), `explore/sheet.py` (shot montage with the target boxes).
Nothing in `../promo-contracting/`, `../promo-restaurants/`, `../video-retail/`, `../src-dec1/` or the repository was changed; no commits, no pushes, no audio generated, no paid or external calls.
Voice clips: `vo/lines/p*.wav` as delivered (p6b, p7, p8, p9 are byte-identical to `../video-retail/vo4/lines/`, md5 checked). Captions are character-identical to the brief (`captions_brief.json` = `script.json` = rendered text, checked by `frames.js` and `check.py`).

## Rebuild
```
./build.sh                                   # about 3 min: static, migrate, demo template commercial:fashion only -> env/
(setsid ./serve.sh &)                        # port 8091 (the siblings use 8093 / 8097 / 8099), DEMO_MODE + DEMO_SANDBOXES, local SQLite in env/
export NODE_PATH=$(npm root -g)
node mkbox.js commercial fashion             # fresh sandbox (owner «أ. نهى فؤاد») -> explore/state-fashion.json
python3 explore/mkpunches.py                 # demo_data/attendance_nov_2026.csv
node prep_data.js buttons sale1 sellout      # the till's quick buttons; the first T-shirt sale (POS-…-0001 = invoice 176); S·أسود sold out
node capture.js ret_desk ret_phone           # p2: the return form of invoice 176, typed, NOT sent -- only possible before the next line
node prep_data.js return 176 sale2           # post the return («المقاس مش مظبوط»); sell the right size
node prep_data.js shoes modules staff salaries punches payroll
RUN=1 node prep_data.js postpayroll assets entities locations cashboxes rename shoestock scope 'المجموعة كلها'
node capture.js $(grep -o "{ id: '[a-z_0-9]*'" capture.js | sed "s/{ id: '//;s/'//" | grep -v '^ret_')   # every other shot; visible-text scan -> shots/names.json (exit 2 on any problem)
python3 prep.py                              # 2x on-video size -> build/img; outline rects -> build/p_resolved.json
node frames.js                               # layers -> build/layers (fonts, caption text = script.json, no overflow)
python3 render.py x --tl                     # timeline + cue table + geometry checks (phone never cropped, outlines inside, band opaque)
python3 render.py hesba-fashion-promo.mp4 --jobs 3      # about 9 min; writes build/timeline.json and out/hesba-fashion-promo-voice.mp3
python3 check.py                             # format, faststart, loudness, captions, caption time; check/contact.png, check/contact_3s.png, check/full/
pkill -f "gunicorn config.wsgi --bind 127.0.0.1:8091"
```
The pks used by the shots (invoice 176, return 1, item 9 = TSHIRT-M-كحلي, items 6–11 for the labels, payroll run 1, asset 1) are what a fresh box gives; re-check them after a rebuild.
Re-capturing on another day changes the dates and the dashboard figures (the template is built relative to today); re-check the shots and `p.json` after a re-capture.
`explore/state-fashion-box1.json` / `explore/prep_log_box1.txt` belong to a first box that was dropped (the shoe sizes came out as 40, 42, 44, 41, 43 because ticked chips come before typed values); it is not filmed.

## Demo data (scratch box only, as the demo owner «أ. نهى فؤاد», all through the product's own screens: `prep_data.js`, log in `explore/prep_log.txt`)
Start: the try-it demo «ملابس وأحذية» («حِسبة للملابس والأحذية (تجريبي)»), 1 Dec 2026.
- `buttons` («إعدادات الكاشير»): quick buttons قميص قطن, بنطلون جينز, حزام جلد, حذاء رياضي, شراب قطن (3 أزواج). The seeded till showed the box's car-parts sample items as quick buttons, among them «فلتر زيت تويوتا» (a real brand).
- Till sales (cash, «دفع بس», walk-in, coupon box empty; the category offer «خصم 10% على ملابس وأحذية» applied by itself on every T-shirt bill):
  POS-20261201-0001 TSHIRT-M-كحلي ×1 = 216.00 (240 − 24.00); POS-20261201-0002 TSHIRT-S-أسود ×2 = 432.00 (that cell is now 0);
  return SR-00001 of invoice 0001, reason chip «المقاس مش مظبوط», quantity 1, posted: 216.00 cash back, «وارد مرتجع مبيعات» into المخزن الرئيسي;
  POS-20261201-0003 TSHIRT-L-كحلي ×1 = 216.00 (the right size).
- `shoes` («موديل جديد»): SHOE-RUN «حذاء رياضي», sizes 40, 41, 42, 43, 44 × أسود، أبيض, 650 / 420, «ملابس وأحذية», unit جوز, barcodes on: 10 items.
  `shoestock`: purchase invoice PI-00001 from «مصنع الهرم للأحذية» into المخزن الرئيسي, 24 pairs at 420 (40: 2+2, 41: 3+2, 42: 4+3, 43: 3+2, 44: 2+1 أسود+أبيض), 10,080.00, saved as a draft then posted, on credit (nothing paid). Without it the ten new sizes sat at zero and the dashboard read «12 صنف نفد من المخزون».
- `modules`: «الموظفون والفنيون» (settings → modules) and «الأصول الثابتة» (settings → capabilities) switched on.
- `staff`: «سمير عادل» مندوب عملاء → «مسؤول مبيعات»; «هالة مصطفى» مندوب عملاء → «أمين مخزن». `salaries`: 6,500 + 800 and 5,500 + 600.
  `punches`: November 2026 punches (Fridays off, two late days and one absence each; 100 punches, 50 days) uploaded through «ملف البصمة».
  `payroll` / `postpayroll`: run «المرتبات 2026-11», posted on 30 Nov (13,400.00 gross, 11,855.25 net), not paid.
- `assets` (already owned, «لا (أصل موجود قبل كده)», no cash moves, category «أثاث وديكور»): FA-00001 «أرفف عرض» 48,000 / 3,000 / from 2026-02-01 / 60 months (filmed);
  FA-00002 «مانيكانات عرض» 18,000 / 1,000 / 2026-04-01 / 36; FA-00003 «تكييف المحل» 65,000 / 5,000 / 2026-05-01 / 84.
- `entities` / `locations` / `cashboxes` / `rename`: BR2 «فرع مدينة نصر» and BR3 «فرع المعادي» (branch of the same company) with «مخزن مدينة نصر» / «مخزن المعادي» and «خزنة مدينة نصر» / «خزنة المعادي»; the main entity «الكيان الرئيسي» → «الفرع الرئيسي».
- Nothing posted was edited (the return is the product's normal return flow). Nothing on the filmed screens is submitted by `capture.js`: the return form (p2), «موديل جديد» (p4) and «فرع جديد» (p7) are only typed, the two till carts (p5, p6) are only filled by barcode.

## Shots (laptop / phone), all as the owner
| line | laptop | phone |
|---|---|---|
| p1 | `/variants/1/` «المخزون بالمقاس واللون» (T-shirt S/M/L × أسود/كحلي, S·أسود 0, total 15), grid outlined on «بمقاسات»; at «وكل كام شهر» the models list (SHOE-RUN 10 items, TSHIRT 6), SHOE-RUN row outlined on «موسم جديد»; slow push ×1.06 | the shoe model's grid at phone width |
| p2 | return form of POS-20261201-0001 (from the till's «مرتجع»), reason «المقاس مش مظبوط» typed by its chip, line «تيشيرت قطن بياقة · M · كحلي» 1 × 216.00, reason outlined on «عشان المقاس»; navy card «كل مقاس فاضل منه كام؟» from «بس إنت عارف» | same form at phone width |
| p3 | logo card, then `/dashboard/` (group view; hero «صافي مبيعات الشهر ده 6,008.00», «مبيعات اليوم 6,224.00»), «شغال في» bar outlined as in the retail p3 | dashboard top |
| p4 | «موديل جديد» typed (JACKET «جاكيت جينز», 450 / 270, S M L XL × أزرق أسود), chips outlined on «تعمل الموديل مرة واحدة»; the grid with the cell TSHIRT-M-كحلي (its stock 2, code, barcode 2000000000091, 240.00) outlined on «وكل مقاس ولون»; the label sheet from «اطبع ملصقات الموديل» → «طباعة الملصقات» (A4 24, name · size · colour, price, barcode, code), first label outlined on «بباركود ومخزون» | the T-shirt grid |
| p5 | `/promotions/` «العروض والكوبونات», the category offer and the HESBA coupon rows outlined; at «بتتحسب» the till (الفرع الرئيسي) with TSHIRT-M-أسود 240.00, the line outlined, then «المطلوب 216.00 · خصم العرض 24.00» outlined on «على الكاشير» | the same till state |
| p6 | the posted return SR-00001 («نهائي», 216.00 cash back, «السبب: المقاس مش مظبوط» outlined); at «القطعة بترجع للمخزن» the item card TSHIRT-M-كحلي (المخزن الرئيسي 2 متاح) with the movement «وارد مرتجع مبيعات · المخزن الرئيسي · 1» outlined; at «وبعدها» the till with TSHIRT-L-كحلي, line outlined on «تبيع المقاس الصح» | return SR-00001 (totals, line, reason), then the L·كحلي till |
| p6b | «كشف الشهر» 2026-11 → «المرتبات 2026-11» (posted) → FA-00001 «أرفف عرض» with «جدول الإهلاك» (sibling clip and cues) | attendance month |
| p7 | «الفروع» with «+ فرع جديد» outlined; at «لحد» the new-branch form typed (BR4, «فرع الإسكندرية», «فرع (نفس الشركة)»; not saved), type field outlined; at «بتكبر معاك» the dashboard with the bar «المجموعة كلها · الفرع الرئيسي · فرع مدينة نصر · فرع المعادي» outlined | «الفروع» throughout (the dashboard phone would show the red «2 صنف نفد من المخزون · عاجل» alert during «بتكبر معاك», so it is not used here) |
| p8, p9 | logo + slogan; end card with `demo.hesba.nuzmtech.com` | |

## Real names and forbidden wording
`capture.js` scans the visible text of every shot (BANNED: demo chrome (incl. the word for "demo"), the real banks, «بنك (1)/(2)», WhatsApp/Shopify/WooCommerce in both scripts, «تويوتا» and the car-parts sample items, «قطع غيار», «اسأل حسبة», «ذكاء», «فيزا», «owner», «ضريب», «مندوب», «تبديل», «لحظة», «SMS», and the brief's forbidden words as `\u` escapes). Result per shot: `shots/names.json`: `visible` is empty on every shot.
Allowed with a reason: «فيزا» on the four till shots (the till's own card button, as on the approved retail till shots); «ضريبة كسب العمل» on the payroll tiles (as the approved sibling p6b); the empty field label «الرقم الضريبي» on the new-branch form (p7; not a tax row, same form as the retail p7).
Off screen only (`dom_only`): the car-parts items in the offers form's item list and the new-model category list, «اسأل حسبة» and a car-parts alert lower on the dashboard, one of the brief's forbidden words somewhere in the new-branch page's DOM (product text, off screen).
People and places on screen (`sort -u shots/*.txt` read in full): «أ. نهى فؤاد», «سمير عادل», «هالة مصطفى», «محمد إبراهيم» (dashboard phone alert), «فرع مدينة نصر», «فرع المعادي», «فرع الإسكندرية»: generic seed / demo names, left as they are. No bank, brand, platform or company name is visible.

## Notes for review
- p2's band is fully on 2.06 s before the card (the card starts at «بس إنت عارف»); the card is fully on 3.53 s and holds 1.20 s after the clip. Changes to and from cards dip through the navy background by design, as in the siblings: the p2 card dip (about three frames near plain navy, 8.83–8.90 s), p7 → p8 and p8 → p9 (midpoints 49.54 and 54.10 s; luma stddev 9.6 / 9.5, the contracting cut measures 9.6 / 9.5 at the same transitions); the p3 logo → dashboard dip keeps the logo partly visible (stddev ≥ 19). Device-to-device changes never pass through a blank frame.
- p8 caption 3.76 s, as in the siblings. p1 is on from the first frame (no fade-in).
- p4: «one cell's page» is filmed as the grid cell itself (it carries its own stock, code, barcode and price); the item card that a cell opens has no barcode on it.
- p6: the posted return document does not name the warehouse, so the «back to stock» beat uses the item card's movement «وارد مرتجع مبيعات».
- Product findings (not patched): the fashion demo's default till quick buttons are the AI sample's car parts, among them «فلتر زيت تويوتا» (a real brand), and the same items sit in the offers form's item list and the new-model category list («قطع غيار عربيات»); the promotions table is wider than 1024 px (its last column, «فواتير», is cut); the «الفروع» list shows the company name, not «الفرع الرئيسي», on the main row (as in retail).
- Seen, not defects: on «موديل جديد» ticked sizes come before typed ones (`variants/standard.py` `picked`, by design), so mixing chips and typed sizes gives 40, 42, 44, 41, 43; the dashboard on 1 Dec shows «صافي مبيعات الشهر ده 6,008.00» below «مبيعات اليوم 6,224.00» (net of the 216.00 return against gross, the month one day old; correctly labelled, visible on the laptop in p3 and p7).
- Seen, not investigated: «أيام غياب 0» on the November attendance and payroll although each employee has a weekday with no punches (absences may only count against a work schedule, which was not set).
- Phone in p3: the dashboard top; its lower edge shows «محتاج انتباهك · 2 صنف نفد من المخزون · عاجل» (judged to fit «تدير بيه شغلك كله»; it is the till's sold-out S · أسود and the seeded شراب).
