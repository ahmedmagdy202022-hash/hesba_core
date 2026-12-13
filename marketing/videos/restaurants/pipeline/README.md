# Hesba restaurants and cafés promo (second video of the series)

`hesba-restaurants-promo.mp4`: 1920x1080, 30 fps, H.264 (CRF 18, BT.709) + AAC 160 kb/s 48 kHz, `+faststart`.
**61.97 s (ffprobe 61.967), 12.7 MB, −16.2 LUFS integrated, true peak −2.3 dBTP** (ebur128 on the mp4; full report `check/report.txt`, `check.py`: 0 problems). Timeline: `check/timeline.md` and `build/timeline.json`.
The narration alone, levelled and on the video's timeline: `out/hesba-restaurants-promo-voice.mp3`.
Contact sheet: `check/contact.png` (one frame per scene) and `check/contact_3s.png` (a frame every 3 s). Full-size frames at every outline, push and screen change: `check/full/`.

Built 29 Nov 2026 from `../retail-src` (origin/develop `9722fb1`, run read-only) with the v2 pipeline of `../video-retail/` copied and adapted
(`capture_p2.js` → `capture.js`, `prep_p2.py` → `prep.py`, `frames_p2.js` → `frames.js`, `render_p2.py` → `render.py`, `check_p2.py` → `check.py`, `p2.json` → `p.json`,
`prep_data_v2.js` → `prep_data.js`). The look, layout, band, cards, transitions, pacing constants and music are the retail video's, unchanged.
Nothing in `../video-retail/`, `../retail-src/` or the repository was changed; no commits, no pushes, no audio generated, no paid or external calls.
The voice clips are the ready ones in `vo/lines/` (p6b, p8, p9 are byte-identical to the retail clips, md5 checked).

## Rebuild
```
./build.sh                                   # about 2.5 min: static, migrate, demo templates (restaurants:restaurant only) -> env/
(setsid ./serve.sh &)                        # port 8097 (the retail demo uses 8099), DEMO_MODE + DEMO_SANDBOXES, local SQLite in env/
export NODE_PATH=$(npm root -g)
# the kitchen tickets' ages count from the template's build time, so rebuild the template right before making the box:
(source env.sh; cd ../retail-src; /home/user/venv/bin/python manage.py prepare_demo_templates --force --only restaurants:restaurant)
node mkbox.js restaurants restaurant         # fresh sandbox -> explore/state-restaurant.json
node capture.js kitchen_desk kitchen_phone   # at once (within ~2 min): red / amber / fresh tickets
node prep_data.js all                        # the demo data below, through the product's screens (about 25 s)
node capture.js $(node -e "const s=require('fs').readFileSync('capture.js','utf8');console.log([...s.matchAll(/\{ id: '(\w+)'/g)].map(m=>m[1]).filter(i=>!i.startsWith('kitchen')).join(' '))")
python3 prep.py                              # 2x on-video size -> build/img; outline rects -> build/p_resolved.json
node frames.js                               # layers -> build/layers (fonts, caption text = script.json, no overflow)
python3 render.py x --tl                     # timeline + cue table + geometry checks (phone never cropped, outlines inside, band opaque)
python3 render.py hesba-restaurants-promo.mp4 --jobs 4     # about 12 min; writes build/timeline.json and out/hesba-restaurants-promo-voice.mp3
python3 check.py                             # format, faststart, loudness, captions, caption time; check/contact.png, check/contact_3s.png, check/full/
pkill -f "gunicorn config.wsgi --bind 127.0.0.1:8097"
```
Re-capturing on another day changes the dates, clock times and minutes on screen; re-check the shots and `p.json` after a re-capture.

## Demo data (scratch box only, as the demo owner «الشيف كريم عادل», all through the product's own screens: `prep_data.js`, log in `explore/prep_log.txt`)
Start: the try-it demo «مطعم» («مطعم حِسبة التجريبي»).
- `requests`: the board's «طلبات من الطاولات» block (table-side QR requests) answered with its own buttons: table 6's order request «رفض», table 4's bill request «تمام».
- `delivery`: the seeded delivery R-20261129-018 had the landmark «جنب مسجد رابعة العدوية» in its address and the order page has no address edit, so it was cancelled («إلغاء الطلب», reason «العنوان اتغيّر»). A new delivery R-20261129-023 was opened: walk-in customer, address «12 شارع النصر، مدينة نصر», fee 20, one مكرونة بشاميل + one مشروب غازي كانز (153.00).
- `fixnames`: cashbox 4 (DEMO-BANK-01) name «البنك الأهلي — الحساب الجاري» → «حساب البنك — الجاري», English name «NBE current account» → blank, bank name «البنك الأهلي المصري» → «بنك تجريبي» (account number left as seeded); customers «طلبات» → «منصة توصيل 1», «elmenus» → «منصة توصيل 2».
- `staff`: «سمير عادل» مندوب مبيعات → «شيف»; «هالة مصطفى» مندوب مبيعات → «كاشير».
- `modules`: «الأصول الثابتة والإهلاك» switched on at `/settings/capabilities/`.
- `assets`: «فرن بيتزا» (120,000, from 2026-02-01, 60 months), «ماكينة إسبرسو» (65,000, from 2026-04-01, 48 months), «ثلاجة عرض» (38,000, from 2026-06-01, 60 months), category «معدات وماكينات», «لا (أصل موجود قبل كده)» (no cash moves).
- `entities`, `rename`: branches BR2 «فرع المعادي», BR3 «فرع الشيخ زايد»; main entity «الكيان الرئيسي» → «الفرع الرئيسي».
- `locations`, `cashboxes`: «مخزن المعادي», «مخزن الشيخ زايد»; «خزنة المعادي», «خزنة الشيخ زايد».
- `transfers` (from «المخزن الرئيسي»): أرز 6 / 5, فراخ طازجة 8 / 6, لحم مفروم 6 / 5, مياه معدنية صغيرة 4 / 3 (Maadi / Zayed). The cans have 0 in stock in this demo, so none were moved.
- `tables` (in each branch's scope): 1, 2 «الصالة» 4 chairs, 3 «الصالة» 2 chairs, 4 «التراس» 6 chairs.
- `orders` (in each branch's scope, nothing paid): Maadi table 1 (نصف فرخة مشوية, مكرونة بشاميل, 2 مياه) sent to the kitchen; Maadi table 3 (مكرونة بشاميل, مشروب غازي) open; Zayed table 2 (2 مكرونة بشاميل, 2 مشروب غازي) sent to the kitchen.
- Recipes were not edited. Nothing on the filmed screens is submitted by `capture.js` (forms only typed, a panel only opened).

## Real names
The visible text of every capture is scanned by `capture.js` (BANNED: البنك الأهلي, بنك مصر, التجاري الدولي, بوسطة, رابعة, elmenus, Talabat, الضريبة and the demo-chrome words; «طلبات» only as a whole text). Result per shot: `shots/names.json`; no hit is visible on any shot (`visible` = could be in the frame, `dom_only` = in the page but off screen, e.g. `<select>` options and the off-screen «طلب منصة» form whose fixed product text names «طلبات أو elmenus»).
Not renamed because they have no edit screen or are recorded documents, and none is on a filmed frame: the courier «بوسطة للشحن السريع» and the platform couriers (no courier edit screen), the collection cashboxes «تحصيلات بوسطة للشحن السريع», «تحصيلات طلبات», «تحصيلات elmenus» (their edit page is a 404), the banks on the seeded cheques and in payment notes («البنك الأهلي المصري», «بنك مصر», «البنك التجاري الدولي»), the courier name in two payment notes, and the customer's saved address with the landmark «جنب مسجد رابعة العدوية» (call-centre data, not on any filmed screen). Supplier names («مزارع الدلتا للدواجن», «شركة المشروبات المتحدة», «مؤسسة الأمل للتوريدات») and the brands «بيت الواحة», «واحة جوس» look invented and are not on any filmed screen either.
Tax wording: the scan catches «الضريبة» only. A wider grep of the visible text (`grep ضريب shots/*.txt`) finds «ضريبة كسب العمل» on the payroll tiles (`pay_desk`, p6b) and the field label «الرقم الضريبي» on the new-branch form (`entnew_desk`, p7): the same two screens as the approved retail p6b / p7, and neither is a sales-tax row.

## Shots and choices
Scene table with every cue: `check/timeline.md`. Notable choices:
- p5 uses four screens with direct 0.2 s crossfades: «أجزاء الحساب» + «ادفع جزء» → the «ادمج مع طاولة» form (panel opened) → the check of table 1 scrolled 49 px so «خدمة 12%» is the last row on screen and «قبل الضريبة» is just below it → the bill's payment block with «ادفع بأكتر من طريقة» (left unticked: ticking it shows «المطلوب بالضريبة»).
- p6: «اخصم الخامات لما الطبق يتباع» only exists on a dish not yet switched on; all three main dishes are already on, so the button is filmed on «جبنة زيادة»'s page, scrolled to «الخصم من المخزن» (never clicked).
- p7 ends on the board in «المجموعة كلها», scrolled to the «فرع المعادي» and «فرع الشيخ زايد» groups and the open takeaway / delivery list with its «الفرع» column.
- The board's link row does not wrap at 1024 px and makes the page 450 px wider than the screen; `capture.js` clips the horizontal overflow (`html{overflow-x:clip}`) so the screenshot shows the page from its start edge.

## Breath reduction (29 Nov)
The owner asked for less audible breathing; after hearing a −20 dB before/after sample he asked for a bit more, so it is −32 dB. `debreath.py IN.wav OUT.wav` ducks inhales by 32 dB with 25 ms fades. Every other sample stays identical and the clip length is unchanged; both are asserted, and it prints the ducked spans as JSON. Detection, per 10 ms frame:
- a candidate is quieter than speech (below −14 dB from the clip's 95th-percentile level) and above −55 dB;
- it is not a voiced tail and not fricative-dominated (frames with over 45% of their energy above 3 kHz are kept);
- runs of 60 ms or more are ducked (60–80 ms only when below −18 dB), kept 15 ms clear of speech.
The shared clips p6b/p8/p9 are processed once and copied, so they stay identical across the videos. The per-line mp3s in `../voice/` are the original takes.
Steps: copy `vo/lines` to `vo/lines_orig`; run `debreath.py` on every clip from `lines_orig` into `lines`; then `python3 remix.py <work folder> render.py build <out.mp4>`. This reruns only the renderer's `audio()` and remuxes with the existing silent picture `build/video.mp4`, so picture and cue timing are unchanged. Result: 61.967 s, −16.2 LUFS, true peak −2.2 dBTP.
