# Medical promo video: verified facts

Research date: 1 Dec 2026, read-only checkout `src-dec1` at `e5d613b` (develop, 29 Nov). Code, templates and tests were read; **no tests were run** (no Django in this sandbox), so each "built" below rests on the code plus the named test file. Paths are relative to the checkout. A claim goes in the video only if it is listed under Built.

## Sub-activities

- The catalogue has seven: clinic, dental, medical centre (polyclinic), lab / radiology, physiotherapy, vet, other (`settings_core/setup_catalog.py:88-96`).
- **The try-it page offers exactly one medical box: «عيادة»** (`config/demo.py:18-21`; the second screen is a 404 for medical: `config/tests_demo_first_run.py:72`). The only other box with medical content is pharmacy, under «نشاط تجاري» (`config/demo.py:19`, reference drug list only in the pharmacy and clinic templates: `config/demo_templates.py:406`).
- Dental, lab, vet, physio and medical-centre screens are built but each opens only for its exact sub-activity (`medical/dental.py:75`, `lab.py:46`, `vet.py:34`, `physio.py:28`; the queue is clinic and medical centre only: `medical/queue.py:23`). Nothing in try-it seeds them (`prepare_demo.py:1235-1330` seeds them only when that sub-activity is chosen). The November video filmed them on hand-built local servers (`video-medical/README.md`).
- **Decision: film everything in the clinic box.** Labs, dental, vets and pharmacies get one voice line at most.

## Built (evidence; film)

All in the clinic box unless stated.

| Feature | Evidence | Screen and exact wording |
|---|---|---|
| Agenda per day and per doctor, status flow | `appointments/views.py:33-60`; `vocabulary.py:157-166`; `appointments/tests.py`, `tests_week_ui.py` | `/appointments/` «المواعيد والزيارات», «احجز كشف», «ميعاد جديد», statuses «تأكيد / بدأ الشغل / خلص / مجاش». Doctor column reads «الموظف» and the week view «جدول الفنيين / الفني» (`views_week.py:26`): film the day list, not the week grid |
| Public online booking page, hours, doctors, services | `appointments/booking.py:1-20`; `demo_clinic.py` (two doctors, three visit services, hours 10-21, 14 days ahead); `tests_booking.py`, `tests_booking_medical.py` | `/appointments/booking/` (staff setup) and `/book/<key>/` (the patient's page, clinic wording). No payment online by design (booking.py:19-20). **Friday is closed** in the demo (`demo_clinic.py:63`), and the first slot is 60 min ahead (`:61`): do not film the public page on a Friday |
| Patient arrives, waiting list, called in | `medical/queue.py`; `views.py:858-866`; `tests_access.py:227-251` | Agenda button «سجّل وصوله» (`appointments/views.py:49`), then `/medical/queue/` «قائمة الانتظار»: «نادي على اللي بعده», «جوّه عند الدكتور»; waiting-room screen `/medical/queue/screen/` «شاشة الانتظار» (numbers only) |
| Patient file: history, allergies, chronic conditions, visits, vitals | `medical/models.py:30-76`; `templates/medical/file.html`; `views.py:22-72` | `/medical/` «الملفات الطبية» → file: «تنبيه حساسية», «أمراض مزمنة», «العلامات الحيوية», «+ كشف جديد». Demo: patient 2 has allergy «بنسلين» (`prepare_demo.py:1195`) |
| Who sees clinical records | `medical/services.py:14-47` (`view_records` owner and manager; `treat_patients` doctor role «الدكتور أو الأخصائي»; an employee link alone gives nothing, HG-084); `tests_access.py` (18 tests: 403 for reception, cashier, stock keeper; sidebar link and clinical text absent: lines 137-148, 340-362) | Demo bar «ادخل كموظف (كاشير)» (`config/demo_first_run.py:352`): reception sees the agenda and queue but the patient file answers «مش مسموح» (403.html). Strong privacy shot, test-backed |
| Visit templates (starter texts per specialty) | `visit_templates.py:45-55` (باطنة، أطفال، نساء وتوليد، أنف وأذن، عيون، جلدية، عظام، أسنان); seeds are prompts only, "no medicine, no dose, no diagnosis" (`visit_template_seeds.py:3-5`); `tests_visit_templates.py` (44) | `/medical/templates/` «قوالب الكشف», «قوالبي», «جاهز من حسبة»; on the visit form a template fills only empty boxes. Demo seeds them on first open |
| Printed prescription with medicines from a reference list | `prescribing.py`; `views_rx.py`; `templates/medical/prescription.html`; `tests_prescribing.py` (42); demo `medical/demo.py:12-20` (two visits get lines) | Visit form «الأدوية» → «ضيف دوا» → sheet «اختار دوا من القايمة», «القايمة للمساعدة بس؛ القرار للدكتور.» ; print `/medical/visits/<pk>/print/` «اطبع الروشتة»: name, strength, form, active ingredient, dose, «كام مرة», «لمدة», signature line, no price |
| Allergy alert (advice only) | `prescribing.py:1-17`, `:158-200`: matches the drug's active ingredient or first trade-name word against the written allergies; never blocks | «تنبه حساسية: «…» مكتوب في الحساسية المسجّلة. راجع قبل ما تكتب الدوا ده.» To show it, type the drug's own name into the allergies (see Do not claim) |
| Attachments on the file and on a visit (scan, lab report, photo, report) | `attachments/services.py:209-240, 395-398`; `attachments/ui.py:88-99`; `attachments/tests_medical.py` | Card «المرفقات: أشعة وتحاليل وصور» with chips أشعة / تحاليل / صور / تقارير; JPG, PNG, WEBP, PDF only. **Nothing seeded**: the card is empty, the shot needs an upload |
| Billing a visit; patient account | `appointments/services.py:316` (`bill`); `file.html` «الحساب والفواتير»; vocabulary «حساب المريض» | Agenda «اعمل الفاتورة» → draft invoice «رحّلها وحصّل من شاشة الفاتورة» (`appointments/views.py:40`) |
| Medical insurance: contracts, two invoices per visit, monthly claim | `medical/insurance.py:1-12`; `views.py:968-1000`; `tests_insurance*.py` (35); demo `prepare_demo.py:1352-1372` | `/medical/insurance/` «التأمين الطبي», contract «نسبة تغطية الشركة %», claim `/medical/insurance/1/claim/` «اطبع المطالبة» (a printed A4 sheet; the company pays by an ordinary collection); tile «على شركات التأمين» (`reports/activity_panel.py:147-149`) |
| Doctor share | `appointments/services.py:391-414`; `staff/models.py:20`; view words `views.py:42-43` | `/appointments/performance/` «أداء الموظفين»: «مواعيد خلصت», «المبيعات (من غير ضريبة وبعد المرتجع)», «العمولة». A percentage of the person's posted sales; paying it is a manual expense (`perf_note`). **Partly** (see below) |
| Owner dashboard, medical panel | `reports/activity_panel.py:24-31, 104, 130-150`, `:314-317` | «حجوزات النهارده»: «مواعيد النهارده», «لسه جايين / جوّه», «خلصت», «ماجوش», «نسبة اللي ماجوش (30 يوم)», «الموعد الجاي», «مستنيين في الاستقبال دلوقتي», «متابعات فاتت», «متابعات جاية (7 أيام)», «على شركات التأمين» (some tiles only for owner and manager) |
| Follow-ups | `medical/insights.py`; `views.py:179`; `WORDS` follow_* | `/medical/follow-ups/` «المتابعات»: «متابعات فاتت», «فكّره على واتساب» (opens WhatsApp with the text written) |
| Clinic report | `views.py:161`; `report_scope` string (`medical/views.py:38`) | `/medical/report/` «تقرير العيادة»: visits, new patients, revenue per doctor and per service. Owner and manager only. Its note says it counts billed appointments only, so it differs from the dashboard (do not put both numbers on screen) |
| Beds and stays (inpatient) | `medical/inpatient.py:1-20`; `views_inpatient.py:28-50`; `tests_inpatient.py` (76); demo `settings_core/demo_inpatient.py` | `/medical/inpatient/` «الأسرّة»: «فاضي / مشغول», admission, charges, «بنود الإقامة», bill is a draft at discharge. **Switched on in the clinic demo only** (`config/demo_templates.py:276-278`); a real clinic has it off until its owner switches it on (suggested for a medical centre, `capabilities.py:277`) |

Series line (all in the clinic box):
- **Attendance** `/staff/attendance/` «الحضور والانصراف» and **payroll** `/staff/payroll/` «المرتبات»: built (`attendance/views.py:21`, `payroll/views.py:18`). The employees module is SUGGESTED for medical (`setup_catalog.py:201-215`), so the demo has it on and seeds three weeks of attendance and last month's posted payroll (`prepare_demo.py:268-270, 325-380, 736-760`).
  Trap (read from code, not run): `seed_demo_business.py:202-205` creates «سمير عادل» and «هالة مصطفى» titled «مندوب عملاء», and `_attendance`/`_payroll` take the first 8 active employees, so both reps very likely appear beside Dr. أحمد سالم on those two pages. Retitle them (staff screen) or keep the lists off camera, as the restaurant research did. Dr. منى عبد الله is added after payroll (`demo_clinic.py:45`) and is not on it.
- **Fixed assets and depreciation** `/assets/` «الأصول الثابتة والإهلاك»: built (`fixed_assets/views.py:28-29`), available to medical, **off and empty in the clinic box** (suggested only for medical centre and lab: `capabilities.py:277-278`). To film: switch on at `/settings/capabilities/`, register a device with an in-service date months back; depreciation shows in the profit report under net profit.

## Partly built

- **Online consultation.** Booking kind «أونلاين» plus a call link on the booking, a join button on the patient's confirm page from 15 min before to 3 h after the start (`appointments/online.py:1-20, 31`; `tests_online.py`; demo seeds two: `demo_online.py:19-23`). The call itself runs on an outside meeting service (Jitsi, Meet, Zoom); Hesba does not host video.
- **Reminders by WhatsApp.** Tomorrow's appointments, follow-ups and vaccine doses are gathered into the outbox `/messages/` «رسائل العملاء» (`messaging/services.py:251-276, 319, 356`); the clinic's reminder carries the patient's own confirm-or-ask-to-cancel link (`appointments/public.py:1-12`, `config/urls.py:52-53`). In try-it, «ابعت واتساب» only opens WhatsApp with the message written (`messaging/views.py:22-27`). Automatic sending needs the clinic's own WhatsApp Business account, a Meta-approved template and the hourly `/ops/messages/` call (`config/nightly.py:50-65`, `messaging/services.py:773-787`). Follow-up and vaccine reminders are **off by default** (`services.py:65`). The link is added only when `PUBLIC_BASE_URL` is set (`services.py:275`). **No SMS exists** (grep: nothing).
- **Doctor share**: one percentage per employee on posted sales; not per service, not paid by the screen.
- **Multi-branch.** Branches are built (Settings «الفروع», `entities/`), and appointments, invoices, cashboxes, stock, beds and vaccines are per branch; but patient files, visits, lab results and the queue have **no branch field** (`medical/models.py`: only Ward, Admission, Vaccine, Vaccination carry `entity`), so a patient's file is visible group-wide. The retail research's seeded-branches caveat applies: the box has one branch.
- **Drug reference list for a real clinic**: loaded only from the owner's own file (`import_drug_reference`); the demo list is hand-written with illustrative prices (`pharmacy/demo_data/README.md`).
- **Dental, lab, vet, physio**: built and tested but not filmable from try-it. Dental chart in FDI numbering, plan in stages, bill the steps done (`dental.py`, `views.py:356`). Lab: tests with reference ranges, flag «منخفض / طبيعي / مرتفع» (a comparison with the range typed by the lab, `lab.py:100-107`), printed sheet, patient result link behind birth date (`public.py:1-40`), sample label and barcode, analyzer **CSV** import (`lab_import.py:1-20`). Vet: owner plus animals, vaccine doses with next-due list and reminder (`vaccines.py`, `views_vaccines.py:21-35`). Physio: session packages (`physio.py`).
- **Pharmacy box** (`commercial:pharmacy`): alternatives by active ingredient, expiry batches, refill reminders (`pharmacy/services.py:222`, `batches/`, `messaging/services.py:279`). One optional shot, from the other box.

## Not built / do not claim

- SMS reminders; automatic WhatsApp "out of the box" or in the demo; video calls hosted inside Hesba.
- E-prescription to any national or insurer system; e-claims to real insurers (the claim is a printed sheet and an ordinary collection); any link to a health authority, ID or e-invoice portal as live (e-invoice and e-receipt only prepare documents: `capabilities.py:166-175`).
- A patient mobile app (patients get web links: booking page, confirm page, lab result link).
- Diagnosis, clinical advice or decisions by the software. Every starter template has an empty diagnosis box (`visit_template_seeds.py:3-5`); the alert is advice that names the drug's words only; the lab flag is a comparison with a range. Never write «يشخّص / يقترح علاج / يمنع دواء».
- Drug-class or interaction checking: an allergy «بنسلين» does **not** flag Amoxicillin (`prescribing.py:10-15`); no interaction database; the picker does not know a drug is unsafe.
- DICOM (`ui.py:92`), live analyzer link (CSV only, lab only), PACS.
- AI: voice summary, «اسأل حسبة» and invoice photo are off by default, need server keys, and in try-it answer with a labelled mock (`settings_core/demo_ai.py`, `ai/sample.py`). Not for clinical text.
- «لحظة بلحظة» (screens compute on load); numbers, percentages, patient counts; encryption or legal-compliance wording (privacy: say only "records open only for the doctor and the owner by role, reception sees none"); medical records "per branch"; a drug list loaded for you.
- Brand-new features that are off in the box: deposits and cancellation policy, instalments, fixed assets, gift cards.

## Demo seed and URLs

Clinic box: company «عيادة حِسبة التجريبية», owner «د. سارة حسين» (`config/demo.py:230`, `demo_templates.py:160`); logins owner and cashier only on the demo bar. Seeded (`prepare_demo.py:1167-1390`, `demo_clinic.py`, `demo_online.py`, `demo_inpatient.py`, `medical/demo.py`):
- Patients: أحمد عبد الله (b. 1978, pressure, 2 visits, prescription), سارة محمود (allergy بنسلين, sore-throat visit, 2-line prescription), محمد إبراهيم (child, b. 2015), ليلى عبد الرحمن (in a bed), سلمى حسن (late follow-up), كريم فؤاد (insured, MI-204518), ياسر الشناوي and شيماء رمزي (today's online visits). Phones `010000001xx` / `0100000034x`.
- Doctors: د. أحمد سالم (باطنة, 10%), د. منى عبد الله (أطفال, afternoons, 10%).
- Services: كشف 400, استشارة (إعادة) 200, رسم قلب 250, إعادة كشف 200, استشارة 300, plus bed-day and operation items.
- Appointments today, tomorrow (so the reminder has rows) and in two days; three billed visits a week back; the insured visit billed as two invoices; queue with one called and one waiting; two wards, one patient in a bed, one discharged stay with its bill as a draft; a month of ordinary sales.
- Not seeded: attachments, visit-template use, fixed assets, deposits, lab/dental/vet/physio data.
- Screens: `/dashboard/`, `/appointments/`, `/appointments/booking/`, `/book/<key>/` (key from the booking settings), `/medical/`, `/medical/patients/<pk>/`, `/medical/visits/<pk>/print/`, `/medical/queue/`, `/medical/queue/screen/`, `/medical/follow-ups/`, `/medical/insurance/`, `/medical/insurance/1/claim/`, `/medical/report/`, `/appointments/performance/`, `/medical/inpatient/`, `/messages/`, `/staff/attendance/`, `/staff/payroll/`, `/assets/`.
- Patient data is clearly demo: made-up Arabic names and 010000… numbers, company name «عيادة حِسبة التجريبية» on the printed prescription header; no real person or ID.

## Real names in seed

- «مصر للتأمين الصحي» (insurer, `prepare_demo.py:1366`): resembles a real Egyptian insurer. Rename through the insurance screen or keep the contract off camera.
- Drug brands and makers in `pharmacy/demo_data/drug_reference_demo.csv`: seeded prescriptions use **Concor** (`DEMO-061`), **Zithromax** (Pfizer) and **Panadol** (GSK) (`medical/demo.py:13-19`). The visit picker shows name, strength, form, ingredient, not the maker (`rx_picker.js`, `drug_picker.js:35` is the pharmacy form only), but the printed prescription shows the brand. Prefer generic rows (`DEMO-063` Bisoprolol 5 mg, `DEMO-060` Amlodipine 5 mg, `DEMO-083` Omeprazole) added on camera, or keep drug names small.
- Pharmacy box: «مستشفى الرحمة الخاص» customer (`demo_catalogs.py:326`), brands «بنادول», «أموكسيل».
- «مخزن الشفاء», «الشركة المتحدة للمستلزمات الطبية» (suppliers): generic enough, keep off screen anyway. Bank cashbox is «بنك تجريبي» (fine). `meet.jit.si` appears in call links.

## Other things to fix before filming

- Two reps titled «مندوب عملاء» on attendance and payroll (above).
- Week view says «الفني / جدول الفنيين» in a clinic.
- Agenda doctor column is «الموظف».
- Visit templates and attachments are empty until used.

## Recommended three features

Box: **one, the clinic.** No second box needed. (Optional: pharmacy box for one 3-second alternatives shot.)

1. **From the booking to the bill.** Public booking page (patient picks the doctor and slot, no payment) → agenda → «سجّل وصوله» → «قائمة الانتظار» and the waiting-room screen → «اعمل الفاتورة». Screens: `/book/<key>/`, `/appointments/`, `/medical/queue/`, `/medical/queue/screen/`. Data: seeded two doctors, today's booked appointment (the agenda already has it «جاري» only if a queue exists: `prepare_demo.py:1183`), one called and one waiting. Film on a non-Friday, 10:00-20:00.
2. **A file only the doctor opens, and the printed prescription.** Patient file with «تنبه حساسية» and visits, medicine picked from «اختار دوا من القايمة» with the line «القايمة للمساعدة بس؛ القرار للدكتور.», «اطبع الروشتة»; then the reception login hits «مش مسموح» on the same file. Data: سارة محمود (allergy, sore-throat visit). Add one generic-named line; type the drug's own name into her allergies if the alert must show.
3. **The owner's view and the insurance claim.** Dashboard «حجوزات النهارده» panel (tiles above) → «التأمين الطبي» claim «اطبع المطالبة» (one visit, two invoices) → optionally «أداء الموظفين» «العمولة». Data: كريم فؤاد's insured visit; contract renamed. Do not show the dashboard and the clinic report together.

Voice-only lines (all built, not filmable here): clinics, dental charts, labs with result links, vets with vaccine due-lists, physio packages, one polyclinic with beds.
Series line: attendance, payroll (clinic box, retitle the reps) and fixed assets (switch on first).

## Product wording to reuse

«الملفات الطبية», «ملف المريض», «تنبيه حساسية», «الكشف», «+ كشف جديد», «الروشتة», «اطبع الروشتة», «الأدوية», «ضيف دوا», «القايمة المرجعية», «قوالب الكشف», «المواعيد والزيارات», «احجز كشف», «سجّل وصوله», «قائمة الانتظار», «شاشة الانتظار», «نادي على اللي بعده», «جوّه عند الدكتور», «اعمل الفاتورة», «حساب المريض», «التأمين الطبي», «مطالبة الشهر», «اطبع المطالبة», «على شركات التأمين», «تقرير العيادة», «أداء الموظفين», «العمولة», «المتابعات», «الأسرّة», «الحضور والانصراف», «المرتبات», «الأصول الثابتة والإهلاك», «الدكتور أو الأخصائي» (role), «موظف الاستقبال» (reception, `vocabulary.py:166`), «مش مسموح». Avoid «لينك», «دوس», «المحل» in a clinic (replaced in current code; the staff screens now say «رابط», «ضغطة»). Say «الخزنة», «الفرع».
