"use client";

import { LegalPage } from "@/components/legal";

export default function PrivacyPage() {
  return (
    <LegalPage
      title={{ en: "Privacy Policy", ar: "سياسة الخصوصية" }}
      updated={{
        en: "Closed beta · Last updated 24 December 2026",
        ar: "بيتا مغلقة · آخر تحديث 24 ديسمبر 2026",
      }}
      intro={{
        en: "We collect the minimum needed to run your scans and show your reports. We do not sell data. Short version below.",
        ar: "بنجمع الحد الأدنى اللازم لتشغيل فحوصاتك وعرض تقاريرك. ما بنبيعش بيانات. دي النسخة المختصرة.",
      }}
      sections={{
        en: [
          {
            h: "What we store",
            p: "Your account (name, email, hashed password), your credits and plan, the site addresses you scan, scan results and findings, screenshots taken during scans, generated reports, and domains you verify.",
          },
          {
            h: "What scans see",
            p: "Only public pages of the address you give us. We never log in as you, never complete real payments, and never ask for your site's passwords. Screenshots may show whatever is public on those pages — do not scan pages showing private data.",
          },
          {
            h: "Live view frames",
            p: "While a scan runs, we capture temporary frames so you can watch it live. Frames are deleted when the scan finishes or fails. Annotated screenshots in your final report stay with the report.",
          },
          {
            h: "How we use it",
            p: "To run scans, build reports, enforce safety gates and credits, and improve detection quality. AI features may process page content and screenshots to classify findings; unverified AI suggestions are labelled as such.",
          },
          {
            h: "Sharing",
            p: "We do not sell your data and do not show ads. Data is processed by our hosting and database providers only to run the service. Your reports are private to your account; other users cannot open them.",
          },
          {
            h: "Retention and deletion",
            p: "We keep account and scan data while your account exists. Ask us to delete your account and we delete your scans, screenshots, and reports with it. Beta backups may retain copies briefly before rotation.",
          },
          {
            h: "Security",
            p: "Passwords are hashed, access is account-scoped, and aggressive testing is gated behind domain-ownership proof. No system is perfect — do not reuse an important password here.",
          },
          {
            h: "Contact",
            p: "Beta contact is through the person who invited you — a public support email opens with the public launch. Use it for access, correction, or deletion requests.",
          },
        ],
        ar: [
          {
            h: "بنخزن إيه",
            p: "حسابك (الاسم، الإيميل، باسورد مشفر)، الكريديت والخطة، عناوين المواقع اللي بتفحصها، نتائج الفحص والبجّات، سكرين شوتس أثناء الفحص، التقارير، والدومينات اللي أثبتّ ملكيتها.",
          },
          {
            h: "الفحص بيشوف إيه",
            p: "الصفحات العامة بس من العنوان اللي بتديهولنا. ما بندخلش بحسابك، ما بنكملش دفع حقيقي، وما بنطلبش باسوردات موقعك. السكرين شوتس ممكن تبين أي حاجة عامة على الصفحات دي — ما تفحصش صفحات فيها بيانات خاصة.",
          },
          {
            h: "فريمات اللايف فيو",
            p: "أثناء الفحص بناخد فريمات مؤقتة عشان تتفرج لايف. الفريمات بتتمسح لما الفحص يخلص أو يفشل. السكرين شوتس المعلّمة في تقريرك النهائي بتفضل مع التقرير.",
          },
          {
            h: "بنستخدمها إزاي",
            p: "لتشغيل الفحوصات وبناء التقارير وتطبيق بوابات الأمان والكريديت وتحسين جودة الكشف. مزايا الذكاء الاصطناعي ممكن تعالج محتوى الصفحة والسكرين شوتس لتصنيف النتائج؛ واقتراحات الذكاء غير المؤكدة متعلمة كده.",
          },
          {
            h: "المشاركة",
            p: "ما بنبيعش بياناتك وما بنعرضش إعلانات. البيانات بتتعالج عند مزودي الاستضافة والداتابيز لتشغيل الخدمة بس. تقاريرك خاصة بحسابك؛ مستخدم تاني ما يقدرش يفتحها.",
          },
          {
            h: "الاحتفاظ والحذف",
            p: "بنحتفظ ببيانات الحساب والفحوصات طول ما حسابك موجود. اطلب حذف حسابك وهنحذف فحوصاتك وسكرين شوتس وتقاريرك معاه. نسخ البيتا الاحتياطية ممكن تحتفظ بنسخ لفترة قصيرة قبل التدوير.",
          },
          {
            h: "الأمان",
            p: "الباسوردات مشفرة، والوصول مقيد بحسابك، والاختبار العنيف ورا إثبات ملكية الدومين. مفيش نظام كامل — ما تعيدش استخدام باسورد مهم هنا.",
          },
          {
            h: "التواصل",
            p: "تواصل البيتا عن طريق الشخص اللي دعاك — إيميل دعم عام هيفتح مع الإطلاق العام. استخدمه لطلبات الوصول أو التصحيح أو الحذف.",
          },
        ],
      }}
    />
  );
}
