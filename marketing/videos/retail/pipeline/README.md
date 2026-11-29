# Retail promo video: how it was built

The first version (27 Nov 2026) was rejected by the owner on 28 Nov: the script was not premium and spoke only to small shops. Everything here builds the current version. In the work folder the output is named `hesba-retail-promo-v2.mp4`; it is committed one level up as `hesba-retail-promo.mp4`.

Paths are relative to a scratch work folder holding these scripts, a read-only checkout of the product (`../retail-src`), and the voice clips (`vo3/lines/p*.wav`, converted from `../voice/p*.mp3`). `env.sh` (local settings for the throwaway demo server) is deliberately not committed; see `env.example`. `timeline.json` here is the rendered timeline (`build/timeline_v2.json` in the work folder).

## Current version (28 Nov 2026): premium script for owners of any size
`hesba-retail-promo-v2.mp4` (QA revision 2, and new p3/p7/p8 clips with the corrected name, 28 Nov 11:46): 57.41 s, 14.3 MB, 1920x1080, 30 fps, H.264 + AAC, `+faststart`. Loudness on the mp4 is −16.0 LUFS integrated, true peak −2.2 dBTP. The p3/p7/p8 cues were re-measured from the new clips; the config before that change is `build_p2/p2.r2.json`. `build_p2/vo_identity.py` checks which clips are in the narration track. The pre-QA config is backed up in `build_p2/*.r1.*`.
The narration track alone, levelled and on the video's timeline, is `out/hesba-retail-promo-v2-voice.mp3`. The voice clips are the ready ones in `vo3/lines/p*.wav`; no audio was generated.
The v1 files and scripts are untouched. They were already named `*_v2` (inherited from `../video-promo`), so the v2 scripts use **`_p2`** names: `capture_p2.js`, `prep_p2.py`, `frames_p2.js`, `render_p2.py`, `check_p2.py`, `p2.json`, `script_p2.json`, and `prep_data_v2.js` for the demo data. Outputs go to `shots_p2/` and `build_p2/`, plus `build/timeline_v2.json` and `check/*_v2*`.

## Rebuild (v2)
```
./build.sh                                   # only if env/ is gone (then also: source env.sh; cd ../retail-src; python manage.py prepare_demo_templates --force --only commercial:grocery)
(setsid ./serve.sh &)                        # port 8099
export NODE_PATH=$(npm root -g)
node mkbox.js commercial grocery && mv explore/state-grocery.json explore/state-p2.json   # fresh v2 sandbox (keep the v1 state file elsewhere first)
node prep_data_v2.js entities && node prep_data_v2.js locations && node prep_data_v2.js cashboxes
node prep_data_v2.js rename && node prep_data_v2.js transfers && node prep_data_v2.js transfers2
node prep_data_v2.js testsale && node prep_data_v2.js sales  # sales through the till, per branch tab
node capture_p2.js                           # every screen -> shots_p2/ (+ named target boxes); fails on visible demo chrome
python3 prep_p2.py                           # 2x on-video size -> build_p2/img; resolves outline rects -> build_p2/p2_resolved.json
node frames_p2.js                            # layers -> build_p2/layers (checks fonts, caption text = script, no overflow)
python3 render_p2.py x --tl                  # timeline + cue table + geometry checks (phone never cropped, outlines inside, band opaque)
python3 render_p2.py hesba-retail-promo-v2.mp4 --jobs 4     # about 12 min; writes build/timeline_v2.json and out/hesba-retail-promo-v2-voice.mp3
python3 check_p2.py                          # format, faststart, loudness, captions, caption time; check/contact_v2.png, check/contact_v2_3s.png, check/full_v2/
pkill -f "gunicorn config.wsgi --bind 127.0.0.1:8099"
```

## How v2 differs from v1
- **Segments.** A line can change screens. `p2.json` → `lines.<id>.segs` lists, per line, what is on the laptop and phone or which card shows, with `at` = the second in the clip when the new screen is fully in.
- **Cues.** Outline and push times are seconds in the clip, measured with silencedetect (−30 dB, 35 ms) and 30 ms energy. The `words` field records the word onsets used.
- **No doubled text.** Every change is a dip.
  - **Between lines:** the old frame dissolves into the new scene's bare frame (device bodies only) and then the new content comes in, 0.4 s + 0.4 s. After a zoomed scene the bare frame is the plain background.
  - **Screen changes:** these dip to the app's blank page. They take 0.8 s, except the p2 quick stills (0.5 s) and the p6 report-to-daily change (0.6 s).
- **No phone crop.** In a push-in the phone fades out (0.6 s) before it would touch the frame edge. `render_p2.py` checks every frame.
- **Captions.** The band, font and gold rule are the same as v1. Every caption is fully on for at least 4.0 s, and the lines are 0.6 s lead + clip + 0.7 s.
- **Data.** The demo data was made through the UI by `prep_data_v2.js`. It added two branches with their warehouses and cashboxes, stock transfers, and sales per branch tab. The main entity was renamed «الفرع الرئيسي» (brief step 6). Findings are in the session report.

## Timeline (v2)
See `check/timeline_v2.md` (scene, clip, start, end, voice, caption fully on, every cue) and `build/timeline_v2.json`.

## v2 QA revision (28 Nov)
- **Demo data, through the UI (`prep_data_v2.js fixnames`, `company`).** The cashboxes «البنك الأهلي — الحساب الجاري» and «ماكينة الفيزا» are renamed to «حساب البنك — الجاري» and «ماكينة الدفع بالكارت». The company phone, address and tax number are filled with obvious demo values.
- **Capture (`capture_p2.js`).**
  - The backup reminder is hidden with CSS, like the demo bar.
  - New shots: `dash_hero_desk` (p1, slow push toward «مبيعات اليوم») and `stock_phone` (p5b).
  - The new-branch form is typed with BR4 / «فرع الإسكندرية» / «فرع (نفس الشركة)» and is never submitted.
  - Phone scrolls are nudged so that no line sits across the sticky header or the bottom bar.
- **Captions.** The p2 band caption is «فروع ومخازن وفريق شغل». The question «مين شايف الصورة كلها؟» is on the navy card only: it starts at «بس مين شايف», is fully readable for 3.5 s, and holds 2.3 s after the clip.
- **Transitions.**
  - Screen changes inside a line are direct 0.2 s crossfades, with no blank page.
  - Between two device scenes, the screens crossfade (0.24 s, mid-transition) while the band captions go out and then in, so they are never doubled.
  - Changes to or from cards, and changes out of a zoomed scene, dip through navy.
  - There is no fade-in at the start: frame 0 is the first scene.
- **Timing.** p5b's reorder page and p6's «الخزن» are fully in (with their outlines) when «واقتراح» and «والخزنة» start. The p5a push stops at 1.42x.

## vo4 revision (29 Nov): calmer take, new line p6b
- **Narration.** All clips now come from `vo4/lines/` (11 lines, 50.5 s of speech); vo3 is retired. Every cue was re-measured from the vo4 clips and is recorded in `p2.json` → `words`. The config before this revision is `build_p2/*.r3.*`.
- **p6b, staff and fixed assets.** Laptop: «كشف الشهر» (Nov 2026) → «المرتبات 2026-10» (posted) → «FA-00001 · عربية توزيع» with «جدول الإهلاك». Phone: the attendance month view.
- **Demo data, added through the UI** (`prep_data_v2.js`):
  - `modules` turns on «الموظفون والفنيون» and «الأصول الثابتة».
  - `employees` adds «كريم سعيد» and «منى فؤاد», with no phone numbers.
  - `salaries` sets monthly pay.
  - `punches` uploads the attendance file `demo_data/attendance_oct_nov_2026.csv` through «ملف البصمة».
  - `payroll` and `postpayroll` make the October run and post it on 31 Oct.
  - `assets` registers three assets as already owned, so no cash moves.
  - The box's 10 h session had expired; `explore/relogin.js` signs back into the same sandbox as its owner.
- **Length (cap 62 s).** Air between lines is 0.53 s, the p2 card holds 1.2 s after its clip, p8 holds 1.2 s on the logo, the end card holds 2.0 s, and there is no minimum-length padding. Total: 61.90 s.
- **Rebuild:** `node capture_p2.js att_desk att_phone pay_desk fa_desk && python3 prep_p2.py && node frames_p2.js && python3 render_p2.py hesba-retail-promo-v2.mp4 --jobs 4 && python3 check_p2.py && python3 build_p2/vo_identity.py`

## Breath reduction (29 Nov)
The owner asked for less audible breathing; after hearing a −20 dB before/after sample he asked for a bit more, so it is −32 dB. `debreath.py IN.wav OUT.wav` ducks inhales by 32 dB with 25 ms fades. Every other sample stays identical and the clip length is unchanged; both are asserted, and it prints the ducked spans as JSON. Detection, per 10 ms frame:
- a candidate is quieter than speech (below −14 dB from the clip's 95th-percentile level) and above −55 dB;
- it is not a voiced tail and not fricative-dominated (frames with over 45% of their energy above 3 kHz are kept);
- runs of 60 ms or more are ducked (60–80 ms only when below −18 dB), kept 15 ms clear of speech.
The shared clips p6b/p8/p9 are processed once and copied, so they stay identical across the videos. The per-line mp3s in `../voice/` are the original takes.
Steps: copy `vo4/lines` to `vo4/lines_orig`; run `debreath.py` on every clip from `lines_orig` into `lines`; then `python3 remix.py <work folder> render_p2.py build_p2 <out.mp4>`. This reruns only the renderer's `audio()` and remuxes with the existing silent picture `build_p2/video.mp4`, so picture and cue timing are unchanged. Result: 62.133 s, −16.2 LUFS, true peak −2.2 dBTP.

## p7 re-take (29 Nov)
`vo4/lines/p7.wav` was replaced (5.02 s; the old take is in `vo4/old_p7/lines/`). The p7 cues were re-measured and nothing else changed; the config before this change is `build_p2/p2.r4.json`. Total is now 62.13 s.
