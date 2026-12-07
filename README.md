# منصة جودة واعتماد – Quality & Accreditation Platform
**الشعار:** نحو تعليم متميز.. وجودة مستدامة

## التشغيل المحلي السريع
1. الانتقال إلى مجلد المشروع:
   ```powershell
   cd "c:\Users\u\Downloads\smart BUY AI\quality-accreditation-platform"
   ```
2. تشغيل الخادم:
   ```powershell
   python run.py
   ```
3. فتح المتصفح على العنوان:
   `http://127.0.0.1:8000`

## الحسابات التجريبية (كلمة المرور الموحدة: `Quality@2026`)
- `admin`: مدير النظام (Super Admin)
- `director`: مدير المؤسسة
- `coordinator`: منسق الجودة
- `domain_lead`: مسؤول المجال / المعيار
- `teacher`: المعلم
- `team_member`: عضو فريق الجودة
- `internal_auditor`: المراجع الداخلي
- `external_auditor`: المراجع الخارجي
- `viewer`: المستخدم المشاهد
- `eg_coordinator`: منسق جودة مصر (لإطار NAQAAE المفصول تماماً)

## تشغيل الاختبارات الآلية
```powershell
python tests/test_platform.py
```
