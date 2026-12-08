# Hesba medical promo (fifth video of the series)

`hesba-medical-promo.mp4`: 1920x1080, 30 fps, H.264 (CRF 18, BT.709) + AAC 160 kb/s 48 kHz, `+faststart`.
**63.94 s (ffprobe 63.939; timeline 63.94), 12.4 MB, −16.3 LUFS integrated, true peak −2.4 dBTP** (ebur128 on the mp4; full report `check/report.txt`, `check.py`: 0 problems). Timeline: `check/timeline.md` and `build/timeline.json`.
The narration alone, levelled and on the video's timeline: `out/hesba-medical-promo-voice.mp3`.
Contact sheet: `check/contact.png` (one frame per scene) and `check/contact_3s.png` (a frame every 3 s). Full-size frames at every outline, screen change and card: `check/full/` (plus `first_frame_00.00.png`). Per-frame luma spread: `check/frame_std.txt`.

Built 1 Dec 2026 (a Tuesday) from `../src-dec1` (develop `e5d613b`, run read-only; `git status` clean afterwards) with the pipeline of `../promo-fashion/` copied and adapted
(`capture.js`, `prep_data.js`, `prep.py`, `frames.js`, `render.py`, `check.py`, `contact.py`, `p.json`, `script.json`, `captions_brief.json`, `build.sh`, `serve.sh`, `env.sh`, `mkbox.js`, `look.js`, `login.js`).
Look, layout, band, cards, transitions, music and pacing constants are the siblings', with one change: `tail` 0.70 instead of 0.73 (air between lines 0.50 s instead of 0.53 s), because the sibling value gives 64.15 s with these clips.
Helpers: `explore/spec.py` (spectrograms for the cues, `explore/spec/`), `explore/sheet.py` (shot montages), `explore/boxes.js` (section positions on a page), `explore/frames_std.py` (luma spread of every frame).
Nothing in the sibling folders, `../src-dec1/` or the repository was changed; no commits, no pushes, no audio generated, no paid or external calls.
Voice clips: `vo/lines/p*.wav` as delivered; p6b, p8, p9 are md5-identical to `../promo-contracting/vo/lines/` and use the sibling cues. Captions are character-identical to the brief (`captions_brief.json` = `script.json` = rendered text, checked by `frames.js` and `check.py`).

## Rebuild
```
./build.sh                                   # about 3 min: static, migrate, demo template medical:clinic only -> env/
(setsid ./serve.sh &)                        # port 8089, DEMO_MODE + DEMO_SANDBOXES, local SQLite in env/
export NODE_PATH=$(npm root -g)
node mkbox.js medical clinic                 # fresh try-it «عيادة» box (owner «د. سارة حسين») -> explore/state-clinic.json
node login.js cashier                        # the same box's seeded cashier (reception) login -> explore/state-cashier.json
node prep_data.js insurer staff modules assets kinds book done visit
node prep_data.js queue_fresh                # right before the capture: #1 done, #2 called in, ياسر الشناوي arrives (waiting row «0 دقيقة»)
node capture.js $(grep -o "{ id: '[a-z_0-9]*'" capture.js | sed "s/{ id: '//;s/'//" | grep -v '^inv_desk$')   # appt_desk must come before `bill`
node prep_data.js bill itemcode postinv 241  # «اعمل الفاتورة» on سلمى حسن's 10:00 visit (invoice pk 241 in a fresh box), plain item code, post it
node capture.js inv_desk
python3 prep.py                              # 2x on-video size -> build/img; outline rects -> build/p_resolved.json
node frames.js                               # layers -> build/layers
python3 render.py x --tl                     # timeline + cue table + geometry checks
python3 render.py hesba-medical-promo.mp4 --jobs 3      # about 5 min; writes build/timeline.json and out/hesba-medical-promo-voice.mp3
python3 check.py                             # format, faststart, loudness, captions, caption time; check/contact.png, check/contact_3s.png, check/full/
pkill -f "gunicorn config.wsgi --bind 127.0.0.1:8089"
```
Everything filmed is "today" (the template is built relative to the build day and the Cairo clock): a re-capture on another day or at another hour changes dates, the agenda statuses, the queue's minutes and the booking page's free slots. Re-check the shots and `p.json` after a re-capture; do not film the booking page on a Friday (the demo clinic is closed Fridays: `BOOK_DAY` sets the day chip).
The pks used (appointments 9, 10, 11, 12; patient 2; visit 6; invoice 241; asset 1; payroll run 1; contract 1; item 1; employees 1, 2; customer 6) are what this box gave; re-check them after a rebuild.
Backups of the box at each stage: `explore/backup/`. Prep log: `explore/prep_log.txt`.

## Demo data (scratch box only, as the demo owner «د. سارة حسين», all through the product's own screens: `prep_data.js`)
Start: the try-it demo «عيادة» («عيادة حِسبة التجريبية»), 1 Dec 2026.
- `insurer`: the customer «مصر للتأمين الصحي» (the seeded insurer, customer 6) renamed «شركة التأمين (1)» on its customer edit screen; the contract, the two invoices and the claim pick the name up.
- `staff`: «سمير عادل» مندوب عملاء → «موظف استقبال»; «هالة مصطفى» مندوب عملاء → «ممرضة» (each employee's page).
- `modules`: «الأصول الثابتة والإهلاك» switched on at `/settings/capabilities/`.
- `assets` (already owned, «أصل موجود قبل كده», no cash moves, category «معدات وماكينات»): FA-00001 «جهاز سونار» 180,000 / salvage 15,000 / from 2026-03-01 / 84 months (filmed);
  FA-00002 «جهاز رسم قلب» 45,000 / 3,000 / 2026-05-01 / 60; FA-00003 «جهاز أشعة» 320,000 / 20,000 / 2026-06-01 / 120.
- `kinds`: the two seeded online consultations of today (AP-20261201-002 ياسر الشناوي, AP-20261201-003 شيماء رمزي) changed to «في العيادة» on their edit form (no «كشف أونلاين / ادخل المكالمة» left on the agenda or the queue).
- `book` («ميعاد جديد», today): 10:00 سلمى حسن · كشف · د. أحمد سالم · 400; 11:00 سارة محمود · استشارة (إعادة) · د. أحمد سالم · 200; 12:30 كريم فؤاد · رسم قلب · د. أحمد سالم · 250; 19:30 محمد إبراهيم · إعادة كشف · د. منى عبد الله · 200.
  `done`: the three morning visits set to «خلص». The day list then reads 7 visits 10:00–19:45 across both doctors.
- `visit`: سارة محمود's visit of the 11:00 appointment («سجّل الكشف»), complaint «حموضة وحرقان بعد الأكل», one medicine picked from «ضيف دوا» (reference row «أوميبرازول 20 مجم», Omeprazole, generic), «كبسولة · مرة يوميًا قبل الفطار · 14 يوم» (visit 6). Her seeded allergy «بنسلين» is unchanged.
- `queue_fresh` (16:52 Cairo): the walk-in #1 محمد إبراهيم «خلص», #2 أحمد عبد الله called in («جوّه عند الدكتور»), ياسر الشناوي checked in from the agenda («سجّل وصوله»: number 3, «مستني»).
- `bill`: «اعمل الفاتورة» on سلمى حسن's 10:00 appointment → INV-AP-20261201-004 (draft, 400.00); `itemcode`: the «كشف» service's code «DEMO-ITEM-01» → «SRV-001» (it showed on the invoice line); `postinv`: the invoice posted («ترحيل الفاتورة»; on credit, 400.00 still due).
- Not changed: patients, phones, doctors, prices, the seeded insured visit (AP-20261128-001, its two invoices INV-AP-20261128-001 80.00 and …-INS 320.00), attendance, the posted November payroll.

## Shots (laptop / phone), owner unless stated
| line | laptop | phone |
|---|---|---|
| p1 | `/appointments/` «الحجوزات», the day list framed from «الثلاثاء 01-12-2026» (7 visits, three «خلص», two «جاري», two «محجوز»), rows outlined on «والمواعيد»; slow push ×1.06; at «من الصبح» the waiting-room screen «شاشة الانتظار» (اتفضل 2 · د. أحمد سالم; اللي عليه الدور 3 · 1 مستنيين) | the day list |
| p2 | the day list (on «حجوزات بالتليفون»), «الملفات الطبية» (on «وملفات على الورق»), «التأمين الطبي» with the «شركة التأمين (1)» row outlined (on «وشركات تأمين»); navy card «كل كشف اتحسب واتدفع؟» from «بس كل كشف» | the day list, then «الملفات الطبية» |
| p3 | logo card, then `/dashboard/` framed on «حجوزات النهارده» (7 مواعيد، 4 لسه جايين / جوّه، 3 خلصت، 0 ماجوش، الموعد الجاي 18:06 · شيماء رمزي، 1 مستنيين، على شركات التأمين 320.00) outlined; below it only «إهلاك الشهر 5,164.28 · 3 أصل» | the same panel |
| p4 | `/book/<key>/` step 3 «اليوم والميعاد» (كشف · د. أحمد سالم, Wednesday 2 Dec, morning slots from 11:00) days and slots outlined; at «ويدخل بالدور» «قائمة الانتظار» with row 3 ياسر الشناوي «0 دقيقة · مستني» outlined; at «والفاتورة» INV-AP-20261201-004 «نهائية» (سلمى حسن, كشف 400.00) outlined, and «ميعاد AP-20261201-004» outlined on «من نفس الميعاد» | the booking page (step 3) throughout |
| p5 | the same file `/medical/patients/2/` opened by the reception (cashier) login: 403 «الصفحة دي مش متاحة لحسابك», headline outlined on «للدكتور»; at «والحساسية» سارة محمود's file (owner) with «⚠ تنبيه حساسية: بنسلين» outlined; at «والروشتة» the print `/medical/visits/6/print/` (أوميبرازول 20 مجم · Omeprazole, «⚠ الحساسية: بنسلين», signature line) medicine outlined | 403 at phone width, then the file |
| p6 | contract «شركة التأمين (1)» (80% · المطالبة الجاية 2026-12-05, tiles 320.00 / 1 / 320.00 / 320.00) tiles outlined; at «الكشف» «الكشوفات والفواتير» filtered to AP-20261128-001: كريم فؤاد 80.00 and شركة التأمين (1) 320.00, both outlined on «بفاتورتين»; at «ومطالبة الشهر» the printed claim «مطالبة تأمين» (2026-12-01 → 2026-12-31, 1 كشف, 400.00 / 80.00 / 320.00) outlined | the contract page |
| p6b | «كشف الشهر» 2026-11 → «المرتبات 2026-11» (posted, 24,475.00 / 21,041.50) → FA-00001 «جهاز سونار» with «جدول الإهلاك» (sibling clip and cues) | attendance month |
| p7 | «الموظفون والفنيون» searched «د.» (the two doctors) with «+ موظف جديد» outlined; at «لحد» the new-employee form typed «د. نادر سامي», «طبيب عظام», 10% (not saved) name + job outlined; at «بتكبر معاك» the day list with the «الموظف» column (د. أحمد سالم / د. منى عبد الله) outlined | the doctors' list |
| p8, p9 | logo + slogan; end card with `demo.hesba.nuzmtech.com` | |

## Real names and forbidden wording
`capture.js` scans the visible text of every shot (BANNED: demo chrome and the word for "demo" incl. `DEMO`, the real banks, «بنك (1)/(2)», the old insurer name, the seeded drug brands and makers in both scripts (زيثروماكس, بنادول, كونكور, لوسك, نكسيوم, أموكسيل, Zithromax, Panadol, Concor, Losec, Nexium, Pfizer, GSK, Merck, AstraZeneca), «مستشفى», «الشفاء», «المتحدة», `jit.si`, «أونلاين», «المكالمة», «واتساب», WhatsApp, SMS, «اسأل حسبة», «ملخص الصبح», «ذكاء», «owner», «cashier», «ضريب», «مندوب», «الفني», «لحظة», and the brief's forbidden words as `\u` escapes). Result per shot: `shots/names.json`: `visible` is empty on every shot.
Allowed with a reason: «ضريبة كسب العمل» on the payroll tiles (as the approved sibling p6b); «الموظفون والفنيون», the staff page's own title (the brief keeps only the week grid's «الفني» off camera); appt_desk's «تذكير واتساب» (that shot is NOT in the video).
Off screen only (`dom_only`): «أونلاين» in the agenda header buttons; «اسأل حسبة», «ملخص الصبح» and a drug brand in the dashboard's lower sections; the seeded brand-name visit (زيثروماكس, بنادول) further down سارة محمود's file; `cashier` / `DEMO` in the staff page's selects and lower rows.
People and places on screen (`shots/*.txt`, read in full): seeded patients أحمد عبد الله, سارة محمود, محمد إبراهيم, سلمى حسن, كريم فؤاد (MI-204518), ياسر الشناوي, شيماء رمزي (010000… numbers); doctors د. أحمد سالم, د. منى عبد الله; staff سمير عادل, هالة مصطفى; the typed «د. نادر سامي»; the clinic «عيادة حِسبة التجريبية»; «شركة التأمين (1)». No bank, brand, insurer, hospital, lab or company name is visible.

## Notes for review
- Pacing: p1 caption 3.76 s and p8 3.76 s (clip + air; p1's clip is 4.06 s); p2 band fully on 3.70 s, card fully on 3.52 s and held 1.20 s after the clip; logo after p8 1.20 s; end card held 2.0 s after p9 then the sibling 1 s fade. First frame fully visible (luma std 106).
- Changes to and from cards dip through the navy background by design, as in the siblings; p1 → p2 also dips (p1 ends zoomed by its slow push; lowest luma std 9.2 at 4.93 s, the siblings' dips measure 9.3). Screen changes inside a line are direct 0.2 s crossfades.
- p4: the appointment page puts «تذكير واتساب» next to «اعمل الفاتورة» (no framing without it), so the «اعمل الفاتورة» button is not shown; the beat is the resulting posted invoice with its own note «ميعاد AP-20261201-004» (captured as `appt_desk`, not used).
- p5: the brief's wording «تنبه حساسية» / «مش مسموح»: the file shows «⚠ تنبيه حساسية: بنسلين»; the reception login gets the product's 403 page «الصفحة دي مش متاحة لحسابك» (it does not name the patient).
- p3 / p7: «حجوزات النهارده» frames cleanly at 1x (switching on fixed assets put «متابعة الخصائص اللي شغّلتها · إهلاك الشهر» between it and «أداء النشاط»), so no push was needed; no revenue figure is on screen.
- Product defects seen (not patched): seeded codes carry the word DEMO on screen (employees «DEMO-REP-1/2» on the staff list, with no code field on the employee screen; every clinic service «DEMO-ITEM-0x / DEMO-MED-0x / DEMO-BED / DEMO-OP» on invoice lines); the insurance contract's claim table is wider than 1024 px (its last column is cut, visible in p6); the sales list heads its customer column «المريض» also on the insurer's invoice row (p6).
- Seen, not defects / not investigated: the try-it clinic seeds today's two visits as online consultations with a `meet.jit.si` link (by design; the link stays stored on appointment 9 after the kind change); the draft invoice showed «الربح 0.00» before posting (not investigated); the agenda's title is «الحجوزات» (the research expected «المواعيد والزيارات»); the contract page's month box is the browser's own control and reads "December 2026" in English (p6, small); the posted invoice shows «المتبقي 400.00» in red (on credit, as the product bills a visit).
