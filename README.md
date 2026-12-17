# Internal Call

Internal voice and video calls, messages and online status between users inside the ERPNext Desk.

مكالمات صوت وفيديو ورسائل وحالة الاتصال (Online) بين مستخدمي النظام، من زرار تليفون جوّه الـ Desk.

## اللي فيه / Features

- زرار تليفون جنب الجرس في الـ navbar، بيفتح لوحة فيها: **Keypad** (الطلب برقم الموظف)، **Contacts**
  (بحث وفلتر المتصلين بس)، **Recents** (سجل المكالمات)، **Messages** (محادثات).
- مكالمة صوت أو فيديو بين اتنين (WebRTC)، فيها رد ورفض وكتم وقفل الكاميرا وعدّاد.
- رسائل نصية وملفات وصور ورسائل صوتية، ومعاها علامة القراءة ✓✓.
- مكالمة فايتة بتظهر في جرس الإشعارات حتى لو المستخدم كان قافل المتصفح.
- عربي وإنجليزي، RTL، والوضع الليلي.
- **جروبات شات** (0.2): المشرف بيضيف ويشيل ويغيّر الاسم، وأي عضو يقدر يخرج. ✓✓ لما الكل يقرأ.
- **مين يكلم مين** (0.2): النطاق (الكل، نفس الشركة، نفس القسم، نفس الفرع، فريقي)، وأدوار بتشوف الكل،
  وناس متاحين للكل (زي الاستقبال)، واستثناءات سماح ومنع. اللي اتكلمك الأول تقدر ترد عليه دايماً.
- **عدم الإزعاج** (0.2): زرار القمر في اللوحة؛ المكالمات مابترنش وبتتسجّل فايتة.
- **علامتين** (0.2): أحمر للمكالمات الفايتة وأزرق للرسايل، واللوحة بتفتح على الأخيرة لو فيه فايتة.
- **مفيش تسجيل للمكالمات** (من 0.2.1): الصوت والصورة بيروحوا بين المتصفحين على طول، والسيرفر بيحفظ
  سجل المكالمة بس (مين كلم مين، إمتى، والمدة). الرسايل بتتحفظ على السيرفر عشان توصل للي مش فاتح.
- **مدة الحفظ** (0.2): مسح الرسايل والمرفقات وسجل المكالمات بعد عدد أيام (0 = للأبد).

## التنصيب / Install

```bash
bench get-app https://github.com/Mhossam-a/Cellphone --branch version-16
bench --site <site> install-app internal_call
bench --site <site> migrate
```

Frappe Cloud: Bench Group > Apps > Add App > From GitHub > this repo, branch `version-16` > Deploy, then
Site > Apps > Install App.

The GitHub repo is named `Cellphone`; the app inside it is `internal_call` (that name appears in bench and
Frappe Cloud).

## الإعدادات / Settings

افتح **Internal Call Settings**:

| الحقل | المعنى |
|---|---|
| Enabled | لو اتقفل، الزرار بيختفي وكل المكالمات والرسايل بتترفض |
| Allow Video Calls | السماح بالفيديو |
| Ring Timeout | المكالمة اللي محدش ردّ عليها تبقى Missed بعد كام ثانية (10 لـ 120) |
| STUN URLs | افتراضياً `stun:stun.l.google.com:19302` |
| TURN URLs / Authentication | ضروري قبل التشغيل الفعلي (شوف تحت) |
| Who Can Contact Whom | الأدوار اللي تستخدمه، والنطاق، وأدوار بتشوف الكل، وناس وأدوار متاحين للكل، والاستثناءات |
| Group Chats | السماح بالجروبات، والحد الأقصى للأعضاء، ومين يعمل جروب |
| Data Retention | امسح بعد كام يوم (0 = للأبد). المسح نهائي ومايترجعش |

### TURN server (مهم قبل التشغيل الفعلي)

من غير TURN ممكن المكالمة تفشل بين شبكتين مختلفتين، زي شبكة شركة وشبكة موبايل. Frappe Cloud مايقدرش
يشغّل TURN، فهتحتاج واحد من الاتنين:

1. **خدمة جاهزة** (Metered، Cloudflare، Twilio): حط الروابط، واختار `Static`، واكتب الـ username والـ password.
2. **coturn على VPS** (الأفضل): اختار `Shared Secret` واكتب نفس السر. كل مكالمة بتاخد باسورد مؤقت
   (TURN REST API)، والسر مابيوصلش للمتصفح.

```
# /etc/turnserver.conf
listening-port=3478
tls-listening-port=5349
fingerprint
use-auth-secret
static-auth-secret=<same secret as Internal Call Settings>
realm=turn.example.com
cert=/etc/letsencrypt/live/turn.example.com/fullchain.pem
pkey=/etc/letsencrypt/live/turn.example.com/privkey.pem
```

TURN URLs: `turn:turn.example.com:3478` و `turns:turn.example.com:5349`.

## حدود النسخة دي / Known limits

- المكالمة بترن بس لو المستخدم فاتح تاب ERPNext. لو قافل، بتتسجّل فايتة وبتظهر في الجرس.
- مكالمات بين اتنين بس (مفيش مكالمات جماعية، حتى جوّه الجروب).
- مفيش تعديل أو مسح للرسايل، ومفيش صورة للجروب.
- كل المشاكل اللي اتحللت قبل البناء والقرارات بتاعتها في [`docs/analysis.md`](docs/analysis.md)
  و[`docs/analysis-v2.md`](docs/analysis-v2.md).

### التحديث لـ 0.2 / Updating to 0.2

Update ثم Deploy ثم Migrate. الـ Migrate بيشغّل patch بيحوّل المحادثات القديمة للشكل الجديد
(`internal_call.patches.v0_2.build_threads`)، والرسايل نفسها مابتتغيرش. كل الإعدادات الجديدة افتراضياً
بتسيب الشغل زي ما هو: الكل يكلم الكل، ومفيش مسح.

### التحديث لـ 0.2.1 / Updating to 0.2.1

تسجيل المكالمات اتشال خالص: الإعداد، وعلامة "بيتسجّل"، والتسجيلات في Recents. Update ثم Deploy ثم
Migrate، ومفيش patch. لو كنت فتحت التسجيل على 0.2.0 واتسجّلت مكالمات، ملفاتها فاضلة private على سجل
المكالمة، وبتتمسح مع السجل لو "Delete Call Log After" فيه أيام.

## للمطورين / Development

- Rules live in `internal_call/logic.py` (Python) and `internal_call/public/js/internal_call/logic.js`
  (JS), both without frappe, and are tested without a site:
  - Python: `internal_call/tests/test_logic.py`
  - JS and the real panel against a fake server: serve the repo root
    (`python -m http.server 8765`) and open `/internal_call/tests/js/harness.html`
    (`?rtl=1&dark=1` for Arabic and dark mode).
- Tests that need a site: `bench --site <site> run-tests --app internal_call`.
- Test on a real site with two users: [`docs/test-cycle.md`](docs/test-cycle.md).
- Before every push: run the `frappe-v16-preflight` checks, then Update > Deploy > Migrate on Frappe Cloud.
