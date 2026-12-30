# Restaurants and cafés promo video: verified facts (29 Nov 2026, develop 9722fb1)

Try-it page offers one variant: «مطعم» (company «مطعم حِسبة التجريبي», owner «الشيف كريم عادل»). 12 tour steps.
Ran: restaurant.tests_demo_restaurant (28 OK).

## Built (evidence)
1. Floor, tables, orders; takeaway and delivery on the same board: /restaurant/ «الطاولات والطلبات» («فاضية · 4 كراسي», «مشغولة», «تيك أواي جديد», «دليفري جديد»). restaurant/views.py, tests.py. Delivery = typed address + fee + driver; no tracking.
2. Kitchen screen by station: /restaurant/kitchen/ «شاشة المطبخ» («كل المحطات», «التذكرة خلصت», «محطات المطبخ»; order page «ابعت للمطبخ», «راح المطبخ»). views_kds.py, tests_kds.py. Polls every 5 s (not live push); browser print only; no KDS hardware.
3. Split by items, merge tables, pay several ways: order page («ادفع جزء», «ادمج مع طاولة», «ادفع بأكتر من طريقة», «أجزاء الحساب»). tests_split_merge.py, tests_split_pay.py. Split is by item count, not money.
4. Modifiers and combos: «درجة التسوية», «إضافات», «وجبة التوفير». tests_modifiers.py, tests_combos.py.
5. Dish cost and margin: /restaurant/costs/ «تكلفة الأطباق» («سعر البيع», «تكلفة الطبق», «الهامش», «نسبة الهامش», «بيتخصم من المخزن»). Estimate at today's average cost. Film the kofta row (220 / 98.10 / 55%), not bechamel (94%).
6. Ingredients deducted on sale: PARTLY — opt-in per dish («اخصم الخامات لما الطبق يتباع»); 3 dishes on in demo. tests_kitchen.py.
7. Service charge, minimum per guest, check, coupon: /restaurant/orders/<pk>/check/ «الشيك» («خدمة 12%», «فرق الحد الأدنى»). VAT off in demo: do not film tax.
8. Restaurant report /restaurant/report/ «تقرير المطعم», daily summary, profit. Numbers in demo do not match dashboard; claim no hours.
9. Waiter role «الويتر»: takes orders only (tests_roles.py). Login `waiter` at /login/.
10. Branches: built and tested (restaurant/tests_branches.py), NOT seeded. Menu is company-wide. Needs store + cashbox + ingredients transferred + tables per branch.
11. Cashier shift /shifts/ «وردية الكاشير» (rule off in the restaurant demo).
12. Waste: any outbound adjustment, shown as «الهالك والفاقد» on the report. No dedicated feature.

## Demo data
6 tables, 3 dishes + drinks + combo, 7 open orders (table 1 extras/combo; 3 the check; 4 kitchen tickets; 5 merged with 6, part paid; takeaway; delivery), 14 paid orders, 6 kitchen tickets aged fresh/amber/red, stations «المطبخ» and «المشروبات».
Staff module ON: 4 staff (two titled «مندوب مبيعات»: retitle before filming), attendance 191 days, payroll run 2026-10 posted. Pages /staff/attendance/, /staff/payroll/.
Fixed assets OFF and empty: switch on at /settings/capabilities/ and register assets at /assets/ with in-service date months back.
One branch only.

## Rename before filming
- Delivery landmark «جنب مسجد رابعة العدوية» (restaurant/demo.py:327) on the board's open delivery: replace.
- Bank cashbox «البنك الأهلي — الحساب الجاري», cheque banks, courier «بوسطة», platforms «طلبات» and «elmenus» (and their cashboxes): keep off screen or rename.

## Do not claim
Live link to delivery platforms; caller ID; pay from the table by QR; online ordering; KDS hardware or thermal printers; «لحظة بلحظة»; AI features; automatic WhatsApp; tax or e-receipt link; every dish deducting ingredients automatically; per-branch menus or prices; employee tied to one branch; side-by-side branch comparison; any numbers or hours; coupons/loyalty/gift cards/deposits as defaults; a mobile app.

## Recommended headline features
1. Hall to kitchen in one flow. 2. Dish cost and margin, ingredients from stock. 3. Flexible check (split, merge, service, several payment ways).

## Product wording
«الطاولة», «الطلب», «تذكرة المطبخ», «شاشة المطبخ», «تيك أواي», «دليفري», «الويتر», «الوردية», «مكوّنات الطبق», «تكلفة الطبق», «الهامش», «الفرع», «الخزنة», «الشيك», «الحساب». No screen says «وصفة».
