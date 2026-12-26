# سيرفر العملاء: سيرفر واحد لكل العملاء، وكل عميل ليه قاعدته

الحالة: تصميم معتمد (أحمد وافق على الأربع نقط 5 ديسمبر 2026، وفوّض التنفيذ كله 6 ديسمبر). مستوى المخاطرة **T3**: Opus بيصمم ويراجع، وSonnet بينفّذ، ووكيل واحد في المرة.

## اللي اتفتح على حساب أحمد
| الحاجة | الاسم على ريندر | الخطة | التكلفة |
|---|---|---|---|
| قاعدة بيانات العملاء | `hesba-clients` (`dpg-dcas5cd9el5s73ahqh4g-a`)، فرانكفورت، Postgres 16 | `basic_256mb`، 1 جيجا | 6 دولار + 0.30 للجيجا |
| سيرفر الويب للعملاء | لسه **ماتفتحش**، بيتفتح بعد ما الكود يتدمج ويتجرّب | Starter | حوالي 7 دولار |
| قاعدة التجربة `hesba-tenants-probe` | مجانية، بتتمسح لوحدها 4 يناير 2027 | free | 0 |

- القاعدة الحقيقية مالهاش عناوين مسموحة من بره (`ipAllowList` فاضية). البرنامج بيوصلها من جوه شبكة ريندر بس.
- يعني كل أوامر تجهيز العملاء بتشتغل **جوه سيرفر العملاء** (في `build.sh` أو أمر يدوي من الـ Shell)، مش من جلسة المايسترو.

## نتيجة الفحص (6 ديسمبر)
- المستخدم الأساسي للقاعدة: `rolcreaterole = true` و`rolcreatedb = true` و`rolsuper = false` على Postgres 16.16.
- القاعدة الجديدة بتسمح لأي مستخدم يتصل بيها افتراضيًا (`public_connect = true`)، فلازم نقفلها مع كل عميل.

## القرار الأساسي: نبدّل قاعدة `default` مع كل طلب
- في البرنامج 584 `transaction.atomic()` و318 `select_for_update()` من غير `using=`. دول بيشتغلوا دايمًا على `default`.
- لو عملنا «اسم قاعدة لكل عميل» بالـ router، الترحيل والبيع والشراء هيكتبوا في قاعدة العميل وهم حاميين `default`. ده بيكسر الـ atomicity في الكود المحمي.
- عشان كده بنعمل زي تجربة الديمو بالظبط (`config/demo_sandbox.py`، الدالة `_use`): middleware بيوجّه `connections["default"]` لقاعدة العميل في أول الطلب، ويقفل الاتصال في الآخر. **الكود المحمي مابيتلمسش.**

## إزاي الطلب بيمشي
1. `ClientTenantMiddleware` بيشتغل أول حاجة بعد `SecurityMiddleware` (قبل الجلسات وأي قراءة من القاعدة).
2. بياخد اسم الموقع (`request.get_host()` من غير البورت، حروف صغيرة) ويدوّر عليه في سجل العملاء.
3. **اسم موقع مش معروف:** يرجّع 404 «الصفحة مش موجودة» من غير ما يلمس أي قاعدة. `/healthz/` بس مسموح من غير عميل، ومابيقراش بيانات عملاء.
4. اسم معروف: بيقفل الاتصال الحالي، ويحط `NAME` و`USER` و`PASSWORD` بتوع العميل في نسخة جديدة من `settings_dict` (زي `_use`).
5. **العلامة:** أول ما يفتح الاتصال بيتأكد إن `current_database()` و`current_user` هما المتوقعين، وإن تعليق القاعدة (`shobj_description`) = `hesba-tenant:<slug>`. لو أي حاجة مختلفة: يقفل الاتصال ويرجّع 503، ويسجّل الخطأ. ده بيمنع إن غلطة في الإعدادات تفتح قاعدة عميل تاني.
6. في `finally`: يقفل الاتصال ويرجّع `settings_dict` للأصل. `CONN_MAX_AGE = 0` في الوضع ده، عشان اتصال عميل مايتعادش استخدامه لعميل تاني.
7. gunicorn بيفضل sync workers من غير threads (زي دلوقتي). **الـ threads ممنوعة على سيرفر العملاء**: تبديل المفتاح السري (تحت) بيغيّر إعدادات الـ process كلها، فطلبين في نفس الوقت جوه process واحد ممكن يتلخبطوا. محلي استخدم `runserver --nothreading`.

العلامة بتتحط بـ `COMMENT ON DATABASE`، فمفيش جدول ولا migration جديد.

## سجل العملاء (من غير جدول جديد)
- متغير بيئة `CLIENT_TENANTS` فيه JSON:
  `{"<slug>": {"hosts": ["shop.example.com"], "db": "t_<slug>", "user": "t_<slug>"}}`
- باسورد كل عميل في متغير لوحده: `TENANT_<SLUG>_DB_PASSWORD` (مابيتكتبش في الكود، والمستودع عام).
- **مفتاح سري لكل عميل**: `TENANT_<SLUG>_SECRET_KEY` (إجباري). 50 حرف على الأقل، ومختلف عن `SECRET_KEY` بتاع السيرفر وعن مفتاح أي عميل تاني. أي مخالفة: `ImproperlyConfigured` بيذكر اسم المتغير بس، مش قيمته. اختياريًا `TENANT_<SLUG>_SECRET_KEY_FALLBACKS` (مفاتيح قديمة بفاصلة) وقت تغيير المفتاح.
- `slug`: حروف إنجليزي صغيرة وأرقام و`_` بس، من 3 لـ 30 حرف. أي حاجة غير كده: `ImproperlyConfigured` وقت التشغيل.
- نفس اسم الموقع مايتكررش لعميلين. التكرار: `ImproperlyConfigured`.
- عميل جديد = نضيفه في المتغير والباسورد، نشغّل أمر التجهيز، ونعمل deploy.

## صفحة «كود الشركة» على الدومين المشترك
- متغير اختياري `CLIENT_PORTAL_HOST` (مثلاً `hesba.nuzmtech.com`). لو اتحط، الدومين ده بيفتح صفحة فيها خانة واحدة «كود الشركة»، والعميل بيكتب الكود فتوديه على صفحة الدخول بتاعته (`https://c2.hesba.nuzmtech.com/login/`).
- الكود اللي بيتقبل: الـ slug (`c002`، وهو نفسه كود العميل `C002`) أو أول جزء من دومينه تحت الدومين المشترك (`c2`). الحروف الكبيرة والمسافات والأرقام العربي مش بتفرق.
- الصفحة مابتفتحش أي قاعدة بيانات، ومابتعرضش اسم أي عميل، ومابتسجّلش دخول حد. `/login/` عليها بترجّع للخانة، وأي مسار تاني 404.
- لازم يكون دومين لوحده مش من دومينات أي عميل، وإلا السيرفر مابيقومش. بيتضاف لـ `ALLOWED_HOSTS` لوحده. الكود في `config/client_portal.py`.

## الميزة متقفلة لحد ما تخلص
- كله ورا `CLIENT_TENANCY` (افتراضيًا `False`). لما يبقى `False`، الـ middleware مابيعملش حاجة، والديمو ونسخة العميل الواحد (`render.yaml` الحالي) زي ما هم.
- `CLIENT_TENANCY` مع `DEMO_SANDBOXES` أو مع SQLite: `ImproperlyConfigured`.

## أمر تجهيز عميل: `provision_tenant <slug>`
بيشتغل بالمستخدم الأساسي (`hesba_clients_user`)، وبيعمل بالترتيب، ولو اتعاد مابيبوظش حاجة:
1. `CREATE ROLE t_<slug> LOGIN PASSWORD ...` (لو مش موجود)، و`CREATE DATABASE t_<slug> OWNER t_<slug>`.
2. `REVOKE CONNECT ON DATABASE t_<slug> FROM PUBLIC`، و`GRANT CONNECT` لـ `t_<slug>` بس.
3. `COMMENT ON DATABASE t_<slug> IS 'hesba-tenant:<slug>'`.
4. `migrate` على القاعدة دي بمستخدمها هي (مش بالمستخدم الأساسي)، عشان الجداول تبقى ملكه.
- على Postgres 16 اللي بيعمل المستخدم بياخد عليه صلاحية الإدارة، فيقدر يخلّي القاعدة ملكه.

## الحاجات المشتركة اللي ممكن تسرّب بين العملاء
- **الكاش:** `CACHES` مش متعرّف، فالافتراضي LocMem جوه كل process. بنضيف `KEY_FUNCTION` بيحط `slug` العميل الحالي في أول كل مفتاح. فيه استخدامات في `payments` و`restaurant` و`appointments` و`education` و`medical` و`projects` و`feedback`.
- **`lru_cache`:** `settings_core/vocabulary.py:333` لازم يتراجع. لو بيخزّن حاجة جاية من القاعدة، يبقى المفتاح فيه العميل أو يتشال في وضع العملاء. `projects/demo.py` للديمو بس.
- **`settings_core/settings_shell.py:94`:** يتراجع إن الـ `cache` ده جوه الطلب بس.
- **الملفات:** المرفقات جوه القاعدة نفسها (`attachments`)، فهي منفصلة لوحدها. الحد `DATABASE_SIZE_LIMIT_MB` بيتحسب لكل قاعدة، والديسك 1 جيجا مشترك بين كل العملاء. نظبط الحد حسب عدد العملاء، ونكبّر الديسك لما يقرّب يتملى (بيكبر بس، مابيصغرش).
- **المفتاح السري (اتنفّذ في الخطوة 4):** الجلسات في قاعدة كل عميل، لكن الكوكيز الموقّعة، وروابط المشاركة الموقّعة، وروابط تغيير الباسورد كلها بتتوقّع بـ `SECRET_KEY`. فكل عميل ليه مفتاحه `TENANT_<SLUG>_SECRET_KEY`، والـ middleware (و`as_tenant` لأوامر الإدارة) بيحطه مكان `settings.SECRET_KEY` طول الطلب وبيرجّع الأصلي في `finally` (حتى لو حصل خطأ أو 503). `SECRET_KEY_FALLBACKS` بتبقى فاضية جوه طلب العميل (إلا لو هو عنده `..._FALLBACKS`)، فمفتاح عميل تاني ولا مفتاح السيرفر مايتسربوش.
  - بيشتغل لأن Django 5.2 وكود البرنامج بيقروا `settings.SECRET_KEY` وقت الاستخدام (التوقيع، `salted_hmac`، توكن تغيير الباسورد، `get_session_auth_hash`)، ومفيش حاجة بتحفظ المفتاح وقت الاستيراد. التبديل بيتم بـ `settings.SECRET_KEY = ...` (مش `settings._wrapped`) لأن `LazySettings` بتخزّن القيمة وبتمسحها لما تتعيّن.
  - الاختبارات (`config/tests_tenant_secret_key.py`): كوكي موقّعة عند عميل A بتفشل عند B، وتوكن تغيير باسورد لنفس المستخدم (نفس الـ pk والـ hash) باطل عند B، والمفتاح بيرجع بعد الطلب وبعد الخطأ، ومفاتيح بديلة عميل A مابتفتحش حاجة عند B. كل اختبار فيه عكسه (نفس العميل بينجح) عشان نتأكد إنه مش بيفشل دايمًا.
  - **سيرفر العملاء مفيهوش `PUBLIC_BASE_URL` ولا `ETA_*` لكل عميل:** دول إعدادات واحدة للسيرفر كله. روابط المشاركة والإيميل اليومي بتتبني من `PUBLIC_BASE_URL` بس، فسيبه فاضي (الروابط هتقول «عنوان الموقع مش متظبط») لحد ما يتعمل له إعداد لكل عميل. مفيش تعديل في الكود المحمي هنا، لكنه محتاج خطوة لاحقة قبل ما أي عميل يعتمد على الروابط دي أو على الفاتورة الإلكترونية.

## الشغل الليلي والنسخ الاحتياطية
- `migrate_tenants`: بيعدّي على كل العملاء بالترتيب ويعمل `migrate` لكل واحد بمستخدمه هو، وقبلها بيتأكد من العلامة (زي كل طلب). فشل عميل مايوقفش الباقي: بيطبع `OK <slug>` أو `FAILED <slug>` (اسم العميل ونوع الخطأ بس، مفيش باسورد ولا عنوان)، والأمر بيفشل في الآخر لو فيه عميل فشل. عميل واحد: `--tenant <slug>`.
- `build.sh`: لما `CLIENT_TENANCY` شغال **مابيعملش migrate خالص** (الخطوة 4: الترحيل بقى في `preDeployCommand`). قاعدة الإدارة (`default`) مابتاخدش جداول البرنامج، وباقي الخطوات و`check --deploy` زي ما هم، ولما `CLIENT_TENANCY` مقفول `build.sh` بيعمل `migrate` زي الأول بالظبط. الإعدادات بتتحمّل وقت البناء، فـ`CLIENT_TENANTS` وكل `TENANT_<SLUG>_DB_PASSWORD` و`TENANT_<SLUG>_SECRET_KEY` لازم تكون متاحة وقت البناء كمان.
- `migrate_tenants --provision-missing`: نفس الأمر، بس أي عميل قاعدته أو مستخدمه لسه مش موجود بيتجهّز (`provision_tenant` بالترحيل) بدل ما يفشل، والعميل الموجود بيتعمله `migrate` عادي. فحص الوجود بيتم بمستخدم الإدارة. الأمر ده هو `preDeployCommand`، فإضافة عميل = تضيفه في الإعدادات وتعمل deploy. بدون الخيار، العميل اللي مش متجهّز بيفشل زي الأول.
- الشغل الليلي (`config/nightly.py`): ماتغيّرش. المجدول الخارجي بيكلّم `/ops/nightly/` (وكمان `/ops/digest/` و`/ops/messages/` كل ساعة) **على رابط كل عميل باسم موقعه** وبـ`NIGHTLY_TOKEN`؛ الـ middleware بيوجّه الطلب لقاعدة العميل ده بس، والتوكن بيتفحص زي الأول. مفيش أمر بيعدّي على العملاء لشغل الـ digest والرسايل.
- النسخ الاحتياطية: ريندر بيعمل PITR للقاعدة كلها (آخر 3 أيام على خطة Hobby). وفوق ده نسخة لكل عميل لوحده بنفس أداة `backup_data` من غير ما شكلها يتغيّر:
  - `backup_tenants` (أو `--tenant <slug>` لعميل واحد): بيحط نسخة كل عميل في فولدر لوحده `BACKUP_DIR/<slug>/` (عشان تدوير آخر N ملف مايمسحش نسخ عميل تاني). لو العميل عمل مفتاح تشفير النسخة بتتشفّر بمفتاحه هو.
  - `backup_tenants --drive`: نفس `nightly_backup` لكل عميل، يرفع النسخة المشفّرة على Drive بتاعه (بيتخطى لو نسخة النهارده مرفوعة، و`--force` يرفع تاني).
  - استرجاع عميل واحد من غير ما نلمس الباقي: `tenant_command <slug> loaddata <الملف>.json.gz` (بعد `decrypt_backup` لو مشفّر، وبعد `migrate_tenants --tenant <slug>` لو القاعدة فاضية).
  - `tenant_command <slug> <أمر> [...]` بيشغّل أي أمر إدارة على عميل واحد بعد فحص العلامة.

## تشغيل سريع (من الـ Shell بتاع سيرفر العملاء)
- تجهيز عميل جديد (بعد ما نضيفه في `CLIENT_TENANTS` والمتغيرين): `python manage.py provision_tenant <slug>` (أو `migrate_tenants --provision-missing`، وده اللي بيحصل لوحده في كل deploy)
- ترحيل كل العملاء: `python manage.py migrate_tenants` (أو `--tenant <slug>`)
- نسخة احتياطية: `python manage.py backup_tenants` (أو `--tenant <slug>`، أو `--drive`)
- استرجاع عميل: `python manage.py tenant_command <slug> loaddata <الملف>.json.gz`
- أول حساب مالك لعميل: `python manage.py tenant_command <slug> bootstrap_client --display-name "اسم المحل" --client-code <كود> --username owner --temporary-password` (`--temporary-password`: المالك لازم يغيّر كلمة السر أول ما يدخل. ولو الحساب موجود قبل كده، نفس الأمر بيعلّمه من غير كلمة سر)

## خطوات التشغيل لأحمد (الخطوة 4)

### أ) فتح سيرفر العملاء من الـ Blueprint (مرة واحدة)
الملف `render.clients.yaml` (مش `render.yaml`، ده بتاع العميل الواحد وماتغيّرش). بيعمل خدمة واحدة `hesba-clients-web` (Starter، فرانكفورت) ومابيعملش قاعدة: بيشاور بس على `hesba-clients` الموجودة.
1. جهّز بيانات أول عميل الأول (الخطوات 1 لـ 4 في «إضافة عميل»). السيرفر مابيبنيش من غير `CLIENT_TENANTS` وقيم عميل واحد على الأقل، لأن الإعدادات بتتحمّل وقت البناء.
2. على ريندر: **New ← Blueprint**، اختار الريبو والفرع، ولو سأل عن مسار الملف اكتب `render.clients.yaml`.
3. هيسألك عن القيم اللي `sync: false`: `CLIENT_TENANTS` (الـ JSON، شوف تحت) وبيانات جوجل والإيميل (ممكن تسيبها فاضية). `SECRET_KEY` و`NIGHTLY_TOKEN` ريندر بيعملهم.
4. **لو ريندر رفض مرجع القاعدة `hesba-clients`** (لأنها مش متعرّفة في الملف): احذف سطر `DATABASE_URL` من الاختيارات، وبعد ما الخدمة تتعمل حطه بإيدك في **Environment**: رابط **Internal Database URL** بتاع `hesba-clients` (مستخدم الإدارة). لا تحط الرابط الخارجي: القاعدة مقفولة من بره.
5. المتغيرات بتاعة العملاء (`TENANT_<SLUG>_...`) أسماءها بتتغير، فمش في الملف: ضيفها من **Environment** (خطوة 4 في «إضافة عميل»). لو أول بناء فشل لأنها مش موجودة، ضيفها وبعدين **Manual Deploy**.
6. بعد النجاح: افتح `https://<اسم-الخدمة>.onrender.com/healthz/`، المفروض يرجّع `{"status": "ok"}` (من غير عميل، من غير قاعدة).
7. لو `preDeployCommand` مش متاح على الخطة أو ماقدرش يوصل للشبكة الداخلية: ماتحاولش تشغّل `migrate` في البناء. شغّل `python manage.py migrate_tenants --provision-missing` من الـ Shell بعد كل deploy وبلّغني.

### ب) إضافة عميل جديد
1. اختار `slug`: حروف إنجليزي صغيرة وأرقام و`_`، من 3 لـ 30 (مثلًا `acme`). اسم الموقع (host) مايكونش فيه `_`.
2. الدومين: اعمل **CNAME** من دومين العميل (مثلًا `acme.nuzmtech.com`) لعنوان الخدمة `<اسم-الخدمة>.onrender.com`، وضيف الدومين في **Settings ← Custom Domains** بتاع الخدمة.
3. ولّد قيمتين مختلفتين (من أي جهاز عليه Python، ومتحطّهمش في أي حتة غير ريندر):
   - المفتاح السري: `python -c "import secrets; print(secrets.token_urlsafe(48))"` (64 حرف)
   - باسورد القاعدة: `python -c "import secrets; print(secrets.token_urlsafe(32))"`
   ولو حاجة منهم اتكشفت، غيّرها (المفتاح بيبوّظ جلسات العميل وروابطه الموقّعة، فاستخدم `_FALLBACKS` لو عاوز تحافظ عليها).
4. من **Environment** بتاع الخدمة، في نفس الحفظ:
   - ضيف `TENANT_<SLUG>_DB_PASSWORD` (الـ SLUG بحروف كبيرة، مثلًا `TENANT_ACME_DB_PASSWORD`) والباسورد.
   - ضيف `TENANT_<SLUG>_SECRET_KEY` والمفتاح.
   - عدّل `CLIENT_TENANTS` وضيف العميل: `{"acme": {"hosts": ["acme.nuzmtech.com"], "db": "t_acme", "user": "t_acme"}}` (`db` و`user` لازم `t_` + الـ slug بالظبط). مفيش حاجة تتضاف في `ALLOWED_HOSTS` ولا `CSRF_TRUSTED_ORIGINS`: الدومينات في الـ JSON بتتسمح لوحدها، وفورم نفس الموقع بتعدّي من فحص الأصل (CSRF) بفضل `TRUST_PROXY_SSL_HEADER`.
5. **Deploy**. الـ `preDeployCommand` (`migrate_tenants --provision-missing`) بيجهّز العميل الجديد (مستخدم وقاعدة وعلامة وترحيل) ويطبع `OK <slug> (provisioned)`، وبيعمل `migrate` للعملاء القدام. اللوجز فيها `OK` أو `FAILED <slug> (نوع الخطأ)`، ومفيش باسورد ولا عنوان. لو عميل فشل الـ deploy بيقف.
6. **أول حساب مالك** (الطريقة الموجودة من `docs/GO_LIVE.md` خطوة 2، بتتشغّل على عميل بعينه): من **Shell** الخدمة:
   ```
   python manage.py tenant_command acme bootstrap_client --display-name "اسم المحل" --client-code ACME-001 --username owner --temporary-password
   ```
   بيطلب باسورد المالك مرتين (ماتكتبوش في الأمر عشان مايتسجلش في التاريخ). `--client-code` لازم يكون مختلف لكل عميل. بيعمل ملف العميل وحساب المالك وربطه بدور المالك. مفيش صفحة «أول تشغيل» بتعمل ده في التطبيق: `/setup/` (معالج النشاط والموديولات) بيتفتح بعد ما المالك يدخل. وبعدها أكمل «أول دخول» في `docs/GO_LIVE.md` (يغيّر الباسورد، المعالج، مفتاح النسخ، Drive).
7. **المنبّه الليلي** لكل عميل على **دومينه هو** (مش على رابط ريندر): نفس الأربع مهام في `docs/GO_LIVE.md` خطوة 4 (`/healthz/` و`/ops/nightly/` و`/ops/digest/` و`/ops/messages/`) على `https://acme.nuzmtech.com/...`، بنفس `NIGHTLY_TOKEN` بتاع الخدمة في الـ Header `X-Hesba-Token`. الطلب بيروح لقاعدة العميل ده بس.
8. **النسخ الاحتياطي:** ريندر بيعمل PITR للقاعدة كلها، ومن الـ Shell `python manage.py backup_tenants --tenant acme`. ورفع Drive بتاع العميل نفسه من إعدادات العميل، و`backup_tenants --drive` للكل.

### ج) حدود لازم تفضل في بالك
- gunicorn sync من غير threads (مكتوب في الـ blueprint). ماتغيّرهوش.
- مفتاح كل عميل غير مفتاح العميل التاني وغير `SECRET_KEY`، وإلا السيرفر مابيقومش.
- `PUBLIC_BASE_URL` و`ETA_*` إعدادات للسيرفر كله، مش لكل عميل (شوف «المفتاح السري» فوق).

## الاختبارات المطلوبة
- بتشتغل في `django-tests-postgres` على GitHub، **بمستخدمين عاديين مش superuser**. مستخدم الصورة الافتراضي superuser وهيخبّي أي مشكلة صلاحيات.
- مستخدم العميل A مايقدرش يتصل بقاعدة العميل B.
- طلب على موقع A مابيلمسش قاعدة B (ولا حتى يفتح اتصال بيها).
- اسم موقع مش معروف: 404، ومفيش أي اتصال بقاعدة.
- علامة غلط: 503.
- مفاتيح الكاش لعميلين مختلفة.
- `CLIENT_TENANCY = False`: كل الاختبارات الحالية زي ما هي.

## الخطوات (بالترتيب)
1. ✅ **سجل العملاء والـ middleware والعلامة ومفاتيح الكاش**، ورا `CLIENT_TENANCY`، مع اختبارات العزل. وكمان بنفضّي كاش `ContentType` بتاع Django مع كل تبديل عميل، لأن أرقامه ممكن تختلف من عميل للتاني والصلاحيات بتعتمد عليها.
2. ✅ **`provision_tenant`**، مع اختبار إن الأمر لو اتعاد مابيبوظش حاجة. الباسورد بيتبعت للسيرفر متشفّر (SCRAM) بس.
3. ✅ **`migrate_tenants`**، و`build.sh`، والشغل الليلي لكل عميل، والنسخة الاحتياطية لكل عميل.
   - الخطوات 1 و2 و3 في طلب دمج واحد.
4. ✅ **`render.clients.yaml` لسيرفر العملاء** (`render.yaml` ماتغيّرش)، وخطوات التشغيل لأحمد (فوق).
   - صفحات ريندر مابتقولش إن خطوة الـ build توصل لقاعدة على الشبكة الداخلية، فاخترنا الأضمن: `migrate_tenants --provision-missing` في `preDeployCommand`، والـ build مايعملش migrate خالص في وضع العملاء. (`preDeployCommand` موثّق للخدمات المدفوعة، والخدمة Starter.)
   - باسوردات العملاء ومفاتيحهم لازم تبقى متاحة وقت البناء ووقت الـ pre-deploy (متغيرات بيئة الخدمة نفسها).
   - ✅ **مفتاح سري لكل عميل** (`TENANT_<SLUG>_SECRET_KEY`) متنفّذ ومتجرّب (الاختبارات فوق): كوكي أو رابط تغيير باسورد من عميل مابيشتغلش عند التاني.
   - ✅ `migrate_tenants --provision-missing`: تجهيز عميل جديد بـ deploy واحد.
5. **إصدار 1.1**: دمج فرع التطوير في الفرع الرئيسي بعد ما كل الاختبارات تعدّي.
6. **فتح سيرفر الويب (حوالي 7 دولار)** وتوصيله بالقاعدة، وأول عميل حقيقي.

ولا خطوة من دول بتغيّر منطق محمي (الترحيل، والمخزون، والخزنة، والحسابات، والصلاحيات، والتقارير). لو ظهر إن فيه تغيير محمي لازم: يتسجّل في `docs/AGENT_HARD_GATES.md` ونوقف عنده.

## «طلب تعديل» routine: the API and its token (HG-156)

The customer app has a button «طلب تعديل» for the users the owner allows. A scheduled routine reads the requests and writes the answers through a token-protected API. It is closed until a token is set for the client.

**Set the token (once per client, by whoever holds the Render account; setting it redeploys the service):** an environment variable on the customer service, named

    TENANT_<SLUG>_CHANGE_REQUESTS_TOKEN

(`<SLUG>` is the client's slug in upper case, as in `TENANT_<SLUG>_DB_PASSWORD`). Use a long random value (for example `python -c "import secrets; print(secrets.token_urlsafe(32))"`); never put it in the repository, a PR or a chat message. On a single install without tenancy the variable is `CHANGE_REQUESTS_TOKEN`.

**Call it** on the client's own host (the host picks the client's database), with the header `Authorization: Bearer <token>`:

| Call | What it does |
|---|---|
| `GET /api/change-requests/?status=new` | The requests, oldest first. `status` is `new` (default), `review`, `approved`, `rejected`, `done` or `all`; `limit` up to 200. Each has `id`, `status`, `created_at`, `user`, `screen`, `screen_title`, `message`, `lang`, `reply`, `replied_at`, `seen_by_user`. |
| `GET /api/change-requests/<id>/` | One request. |
| `POST /api/change-requests/<id>/` with JSON `{"status": "approved", "reply": "..."}` | Set the status and/or the reply (at least one). A decision (`approved`, `rejected`, `done`) or a new reply text shows to the user once as a popup on their next page. |

A missing, wrong or unset token answers a plain 404. Statuses: `new` → `review` → `approved` / `rejected` → `done`.

## «طلب تعديل» desk: one round for every client (HG-160)

One address for all clients, `https://<CLIENT_PORTAL_HOST>/ops/requests/<call>/`, always `POST` with a JSON object and `Authorization: Bearer <token>`. **Adding a client needs nothing here**: it is served as soon as it is in `CLIENT_TENANTS` and deployed.

**Set once for the server** (nothing set: every call is a 404):

| Variable | What it is |
|---|---|
| `CHANGE_DESK_WORKER_TOKEN`, `CHANGE_DESK_REVIEWER_TOKEN` | Two different long random values (at least 40 characters), used for nothing else, kept in two separate places. |
| `CHANGE_DESK_KEYS` | **Public** keys: `{"<id>": {"role": "reviewer", "approver" or "tester", "public": "<base64, 32 bytes>"}}`. A private key never goes on the server. |
| `CHANGE_DESK_POLICY` | Which answers a reviewer's signature alone may publish. `signed`: none. `tiered`: "still in progress" only. `reviewed`: everything else. Empty: nothing is published. Refusing any point, or replacing a person's reply, always needs an approver. |
| `CHANGE_DESK_WAKE_URL`, `_TOKEN`, `_HEADERS` | Optional: the scheduler's https address, called with an empty object when a request arrives, at most every ten minutes from each server process. |

**No token reads what a customer wrote.** For each request, the approver's key signs a permission for one client, one request and one role (`change_desk.py let-read --client C --request N --for worker|reviewer`), good for an hour at most. Without it the calls below give numbers, stages and digests only; a wrong or expired one gives nothing. Every reading leaves an audit row at that client.

| Call | Who | Body | What it does |
|---|---|---|---|
| `next` | worker | `run`, `permissions`: a list of `{"client", "request", "permission"}` | One ticket, only among the requests it was let read: the same one for the same `run`, none while another run studies one at that client. The client waiting longest goes first. |
| `propose` | worker | `ref`, `run`, `reply`, `items`, `release` | Writes the draft. The customer sees nothing. |
| `hold` | worker | `ref`, `run`, `note` | Nothing new in this version; the request stays open. Only after a first reply. |
| `stuck` | worker | `ref`, `run`, `note` | A person must look; the client's next request goes on. |
| `list` | reviewer | `show`: `drafts`, `attention` or `open`; `after` | Numbers and stages of open requests, no text, 50 of each client. Call again with the `after` it returned until it is null. |
| `read` | reviewer | `ref`; `permission`; `to_replace` | Where a draft stands while a decision waits, and in `sign` exactly what to sign. With a `permission`, also the request, the draft and the review. With `to_replace`, before there is a draft: only what an approver signs, no text. |
| `review` | reviewer | `ref`, `digest`, `points`, `signature` | A signed check of every point, with the reviewer's own evidence. |
| `return` | reviewer | `ref`, `note` | Sends a draft back, or clears a stuck request. |
| `publish` | reviewer | `ref`, `digest`, `signature` where an approver is needed | Writes the answer and reads it back. |
| `complete` | reviewer | `ref`; `permission`; to approve, also `release`, `state`, `points`, `text`, `tests`, `tested`, `signature` | Without a signature, and with a `permission`: the open request, for whoever decides which features answer it. With both signatures: an answer in fixed words, given by itself once that version runs. |
| `receipt` | reviewer | `ref` | Whether that answer is still what the request says; no text. |
| `reopen` | reviewer | `ref`, `note`; or `state` and a `replace` signature | Queues a request that is not due by itself, or one a person has answered. |

- `items` is every point the customer asked for: `{"key", "state", "evidence", "switch"}`. States: `live`, `needs_owner`, `in_progress`, `declined`. The request's status comes from the least finished one: any `in_progress` is `review`, else any `needs_owner` is `approved`, else `done` (all `declined`: `rejected`). `switch` (optional) names what the owner must turn on, one of `switches`: the request comes back when it is on.
- `release` is the `running_release` that `next` returned. A deploy between the draft and the publish sends a `live` claim back.
- No answer from a call? Send it again: nothing is written twice. `busy` means the same.
- A client in `unavailable` was not read; it is not empty.
- A refusal is a 409 with a short code, and the customer's request is unchanged.
- `scripts/change_desk.py` runs the phases. A scheduler starts `worker`, then `reviewer`, then `publisher`, on the wake and every hour, each with its own credentials. `worker` and `reviewer` take the approver's permissions in `--may-read <file>`, and leave every other request alone. The approver's key is never given to a scheduler: `show` prints one answer that waits, and `approve --digest` signs and publishes that text only.
- `--think <file.py>` runs in a bubblewrap jail (`apt-get install bubblewrap`) with no network and nothing of the script's: without a working jail the run stops before taking a ticket.

**An answer given by a release** (no scheduler, no model). The change that builds a feature adds it to `change_requests/released.py`: its words in both languages, and the tests that prove it. Then, from a clean checkout of the commit to be deployed:

1. `change_desk.py tested --label <tests> > tested.json`, with the tester's key: runs them and signs that this commit passed. A skipped test is not a pass.
2. `change_desk.py complete --client C --request N --tested tested.json --point 1=<feature>`, with the approver's key: prints the request and the exact words. The same with `--digest <D>` approves them.
3. Deploy that commit. The first signed-in page at that client, or the desk's next round, publishes the answer, once. Approving after the deploy publishes it at once.

No model is connected to `worker` or `reviewer`: the jail has no network, so a thinker can only be an offline program.
