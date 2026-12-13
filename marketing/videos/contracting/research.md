# Contracting promo video: verified facts (29 Nov 2026, develop 9722fb1)

Try-it page offers one variant: «مقاولات عامة / مباني». Company «حِسبة للمقاولات (تجريبي)», owner «م. طارق الجندي». 12 tour steps. Ran: projects.tests_demo_contracting (22 OK). Project 1 = «عمارة سكنية - التجمع».

## Built (evidence; film)
1. Progress claim by quantities: projects/contract.py, tests_contract.py (58). /projects/1/certificates/2/ «المستخلصات»: «قيمة الأعمال 588,600.00», «ضمان أعمال (5.00%) − 29,430.00», «استرداد دفعة مقدمة − 58,860.00», «صافي المستحق 500,310.00». BOQ /projects/1/boq/ «المقايسة», «نسبة التنفيذ». Claims 1, 2 posted; 3 draft. Tax off.
2. Owner's position: /projects/1/payments/ «الدفعات وضمان الأعمال»: «مستحق الآن على صاحب المشروع 200,310.00», «شيكات تحت التحصيل 175,000.00», «ضمان أعمال محتجز 50,050.00», «دفعة مقدمة لسه ما اتخصمتش 324,400.00». Cheque bank names are real: keep off screen or rename.
3. Cost against budget: projects/costs.py; /projects/1/budget/ «الموازنة والتكلفة»: budget 2,122,500.00 vs actual 172,201.25, «المستخدم 8%»; rows خامات, مقاولو باطن, عمالة, معدات. Film the budget page, NOT the profit margin (main project shows «هامش الربح 82%», school shows «خسارة 600.00»; inconsistent-looking).
4. Subcontractor bill by quantities: /projects/1/subcontracts/2/ «مقاولو الباطن»: «قيمة العقد 327,000.00», retention 5%, advance.
5. Materials to site and surplus back: /projects/1/ «الخامات المصروفة للموقع», «اصرف من المخزن», «ارتجاع خامات من الموقع».
6. Tender study to project: tenders/, tests (24). /tenders/ «العطاءات»: won «فيلا سكنية - الشيخ زايد» «اترسّت علينا» → project P-0003; lost «مارسيتش علينا». Detail: «التكلفة المباشرة», «المصاريف العامة», «الربح».
7. Letters of guarantee with expiry alert: /guarantees/ «خطابات الضمان» (bank name on screen; memo only).
8. Site engineer «مهندس الموقع» and purchase requests /projects/purchase-requests/ «طلبات الشراء» (login `engineer` at /login/).
9. Variation orders, schedule (Gantt, late task), site diary with photos.

## Keep out of frame
- /projects/report/ «على العميل 1,001,000.00» contradicts 200,310 elsewhere.
- Profit margin figures.
- Dashboard looks like a shop («مبيعات اليوم» from walk-in sales); /expenses/ says «تشغيل المحل»; /staff/ heading «الفنيين والدكاترة والمصففين»; «خزنة الفرع»; username «owner» on the diary list and voucher print.
- /reports/profit/ all-period «الإهلاك 36,000.00» vs /assets/ 5,000 accumulated (possible defect; not investigated).
- Real names: bank cashbox «البنك الأهلي — الحساب الجاري» (cashbox pickers, /guarantees/, project page), cheque banks «البنك التجاري الدولي», «بنك مصر» (/payments/). Place names are generic districts.

## Demo data
3 projects; P-0001 contract 3,039,000, retention 5%, advance recovery 10%, one variation, budget 2,122,500; 2 subcontracts; materials issued and returned; 2 purchase requests; schedule with a late task; labour week; 2 guarantees; 2 tenders.
Back office: staff module on (3 staff, two titled «مندوب مبيعات»: retitle), 141 attendance days, payroll 2026-10 posted; fixed assets ON with 1 asset «أجهزة كمبيوتر وطابعة» (add a machine: /assets/ «فتح أصل جديد»). No branches; each project's money is locked to one entity: no branch line.

## Do not claim
AI; tax or e-invoice link; automatic WhatsApp; equipment cost in profit; guarantees or tenders moving money; retention release shown; owner link showing cost; engineer approving; any margin, percentage or count; «لحظة بلحظة»; daily email alerts; subcontractor statements; branches for projects.

## Recommended
1. Claim by quantities with automatic retention and advance recovery. 2. Project cost against budget. 3. Tender study that becomes a project. Scale line: «من أول مشروع لحد شركة بمشاريع كتير».

## Product wording
«المشروع», «صاحب المشروع», «قيمة العقد», «مستخلص», «المقايسة», «ضمان الأعمال», «دفعة مقدمة», «مقاول الباطن / مقاولو الباطن», «الموقع», «إذن صرف خامات», «خطاب ضمان», «عطاء / العطاءات», «اترسّت علينا», «مهندس الموقع», «الموازنة والتكلفة», «الخزنة».
