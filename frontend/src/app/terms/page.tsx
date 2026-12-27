"use client";

import { LegalPage } from "@/components/legal";

export default function TermsPage() {
  return (
    <LegalPage
      title={{ en: "Terms of Service", ar: "شروط الخدمة" }}
      updated={{
        en: "Closed beta · Last updated 24 December 2026",
        ar: "بيتا مغلقة · آخر تحديث 24 ديسمبر 2026",
      }}
      intro={{
        en: "Testify sends robot visitors to misuse your website the way real customers break it, then reports only bugs it reproduced twice. Short version below — this is the whole agreement for the beta.",
        ar: "Testify بيبعت زوار روبوت يجرّبوا موقعك بقسوة زي ما عملاءك بيكسروه، وبيبلّغ بس عن البجّات اللي قدر يعيدها مرتين. دي النسخة المختصرة — وهي الاتفاق كله في البيتا.",
      }}
      sections={{
        en: [
          {
            h: "Only scan sites you may test",
            p: "You must own the site or have the owner's clear permission to test it. Scanning someone else's site to harm, overload, or probe it is forbidden and ends your account.",
          },
          {
            h: "Safe Live",
            p: "The default gentle check. It reads and clicks public pages within strict request limits. It never submits forms, never clicks checkout, never logs in, and never load-tests.",
          },
          {
            h: "Full Chaos and load testing",
            p: "Aggressive testing — form fuzzing, double-submit attacks, traffic load — runs only on domains you proved you own, by placing our verification file. No proof, no chaos. We never complete a real payment in any mode.",
          },
          {
            h: "Credits",
            p: "New accounts get 4 free credits. One credit = one scan of a real site. If a site blocks us completely and no page could be checked, your credit is refunded automatically. Limited coverage still counts as a scan, because real work was done.",
          },
          {
            h: "Reports are evidence, not guarantees",
            p: "Every reported bug was reproduced twice in fresh browser sessions. Scores cover only what we could see; a blocked or limited scan says so. A clean report does not guarantee a bug-free site.",
          },
          {
            h: "Acceptable use",
            p: "No attacking, scraping at scale, or testing sites you do not own. No trying to bypass our safety gates, rate limits, or domain verification. We may suspend accounts that put other sites or the service at risk.",
          },
          {
            h: "Beta service, as-is",
            p: "Testify is a closed beta. It may change, pause, or lose data. To the extent the law allows, we are not liable for losses from using or being unable to use the service, or from acting on a report. Keep your own backups and judgement.",
          },
          {
            h: "Contact",
            p: "Beta contact is through the person who invited you — a public support email opens with the public launch. Ask us there for account or data deletion.",
          },
        ],
        ar: [
          {
            h: "افحص بس مواقع مسموح لك تختبرها",
            p: "لازم تكون صاحب الموقع أو معاك إذن واضح من صاحبه. فحص موقع غيرك للإضرار بيه أو تحميله أو استكشافه ممنوع وبيقفل حسابك.",
          },
          {
            h: "Safe Live",
            p: "الفحص الخفيف الافتراضي. بيقرا ويدوس على الصفحات العامة في حدود طلبات صارمة. ما بيبعتش فورمات، ما بيدوسش شراء، ما بيسجلش دخول، وما بيعملش اختبار حمل.",
          },
          {
            h: "Full Chaos واختبار الحمل",
            p: "الاختبار العنيف — إدخالات غريبة، دبل سبميت، حمل زيارات — بيشتغل بس على دومينات أثبتّ ملكيتها بملف التحقق بتاعنا. مفيش إثبات، مفيش فوضى. وما بنكملش دفع حقيقي أبدًا في أي وضع.",
          },
          {
            h: "الكريديت",
            p: "الحساب الجديد بياخد 4 كريديت مجاني. كريديت واحد = فحص موقع حقيقي واحد. لو موقع حظرنا بالكامل وما اتفحصتش ولا صفحة، الكريديت بيرجع تلقائيًا. التغطية المحدودة بتتحسب فحص، لأن شغل حقيقي اتعمل.",
          },
          {
            h: "التقارير إثبات، مش ضمان",
            p: "كل بج مبلغ عنه اتعاد مرتين في جلسات متصفح جديدة. الدرجات بتغطي اللي قدرنا نشوفه بس؛ والفحص المحظور أو المحدود بيقول كده صراحة. تقرير نضيف مش ضمان إن الموقع خالي من البجّات.",
          },
          {
            h: "الاستخدام المقبول",
            p: "ممنوع مهاجمة مواقع أو سحبها بكميات أو اختبار مواقع مش بتاعتك. وممنوع محاولة تجاوز بوابات الأمان أو حدود المعدل أو تحقق الملكية. ممكن نوقف حسابات بتعرض مواقع غيرها أو الخدمة للخطر.",
          },
          {
            h: "خدمة بيتا، كما هي",
            p: "Testify بيتا مغلقة. ممكن تتغير أو تقف أو تفقد بيانات. في حدود ما يسمح به القانون، مش مسؤولين عن خسائر من استخدام الخدمة أو تعذرها أو التصرف بناء على تقرير. خلي عندك نسخك وحكمك الخاص.",
          },
          {
            h: "التواصل",
            p: "تواصل البيتا عن طريق الشخص اللي دعاك — إيميل دعم عام هيفتح مع الإطلاق العام. اطلب من هناك حذف حسابك أو بياناتك.",
          },
        ],
      }}
    />
  );
}
