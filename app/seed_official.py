"""تغذية البيانات الرسمية المعتمدة من الدليل الإجرائي المرفق + بيانات تجريبية موسومة بوضوح."""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta, timezone

from sqlalchemy.orm import Session

from app.config import UPLOAD_DIR
from app.models import (
    AccreditationFramework,
    AuditChecklistItem,
    AuditSession,
    CurriculumMap,
    Domain,
    Evidence,
    EvidenceRevision,
    ImprovementPlan,
    Indicator,
    Institution,
    InstitutionSubscription,
    InstitutionWorkflowState,
    LearningOutcomeRecord,
    Notification,
    PerformanceLevel,
    SelfEvaluation,
    Standard,
    SubscriptionPlan,
    TeacherPerformance,
    User,
)
from app.security import (
    ROLE_DOMAIN_LEAD,
    ROLE_EXTERNAL_AUDITOR,
    ROLE_INSTITUTION_DIRECTOR,
    ROLE_INTERNAL_AUDITOR,
    ROLE_QUALITY_COORDINATOR,
    ROLE_QUALITY_TEAM,
    ROLE_SUPER_ADMIN,
    ROLE_TEACHER,
    ROLE_VIEWER,
    hash_password,
)

SA_DOC_TITLE = "الدليل الإجرائي للتقويم المدرسي الذاتي للتعليم العام"
SA_DOC_VERSION = "الإصدار الثالث 1447 هـ - 2026 م"

# المعايير والمؤشرات الرسمية الحرفية من الصفحات 21-25 في الدليل المرفق
SA_OFFICIAL_TREE = [
    {
        "code": "1",
        "name": "الإدارة المدرسية",
        "page": 21,
        "description": "تركز الإدارة المدرسية على عمليات التأثير الفاعل في المجتمع المدرسي؛ لتحقيق مستويات متقدمة من الأداء المتميز، ودعم تنفيذ الخطط وإدارة عمليات التعليم والتعلم والتطوير المهني المستمر لمنسوبيها، وتحسين نواتج التعلم، وتعزيز الشراكة مع الأسرة والمجتمع المحلي، والالتزام بحقوق المتعلمين وحمايتهم.",
        "standards": [
            {
                "code": "1-1-1",
                "name": "التخطيط",
                "page": 21,
                "indicators": [
                    ("1-1-1-1", "تضع المدرسة خطة تشغيلية شاملة وفق أهداف تطويرية محددة.", 21, "الكل", "خطة المدرسة التشغيلية (ص 14)"),
                    ("1-1-1-2", "تتابع المدرسة تنفيذ خطتها التشغيلية وتطورها بما يضمن تحقيق أهدافها.", 21, "الكل", "خطة متابعة مؤشرات الأداء وتقاريرها (ص 14)"),
                ],
            },
            {
                "code": "1-2-1",
                "name": "قيادة العملية التعليمية",
                "page": 21,
                "indicators": [
                    ("1-2-1-1", "تعزز المدرسة القيم الإسلامية، والهوية الوطنية.", 21, "الكل", "خطة النشاط المدرسي وتقاريره، استبانات المتعلم والأسرة (ص 14-15)"),
                    ("1-2-1-2", "تطبق المدرسة قيم مهنة التعليم وأخلاقياتها، وتتابع الالتزام بها.", 21, "الكل", "تحليل وثائق المدرسة، استبانة المعلم (ص 14-15)"),
                    ("1-2-1-3", "تطبق المدرسة إجراءات محددة؛ لدعم الانضباط المدرسي، وتتابع الالتزام بها.", 21, "الكل", "تقارير الانضباط المدرسي والسلوك (ص 15)"),
                    ("1-2-1-4", "تنفذ المدرسة برامج وأنشطة تربوية داعمة للسلوك الإيجابي لدى المتعلمين، ومنهم ذوو الإعاقة والموهوبون، وتتابعها.", 21, "الكل", "خطة التوجيه الطلابي وتقاريره (ص 14)"),
                    ("1-2-1-5", "تنفذ المدرسة برامج وأنشطة إثرائية؛ لتطوير مواهب المتعلمين، وتهيئهم للمستقبل، وتتابعها.", 21, "الكل", "البرامج والأنشطة الإثرائية وتقارير المشاركات والمسابقات (ص 14-15)"),
                ],
            },
            {
                "code": "1-3-1",
                "name": "المجتمع المدرسي",
                "page": 21,
                "indicators": [
                    ("1-3-1-1", "تعزز المدرسة بناء العلاقات الإيجابية والتعاون في المجتمع المدرسي.", 21, "الكل", "الاستبانات والمقابلات (ص 15، 17)"),
                    ("1-3-1-2", "تعزز المدرسة مشاركة الأسرة في تعلم أبنائهم، والتحضير لمستقبلهم.", 21, "الكل", "استبانة الأسرة ووثائق التواصل مع أولياء الأمور (ص 15)"),
                    ("1-3-1-3", "تعزز المدرسة الشراكة المجتمعية؛ لدعم التعلم والتأثير الإيجابي في المجتمع.", 21, "الكل", "وثائق الشراكة المجتمعية وتقارير النشاط (ص 14)"),
                ],
            },
            {
                "code": "1-4-1",
                "name": "التطوير المؤسسي",
                "page": 22,
                "indicators": [
                    ("1-4-1-1", "(*) توفر المدرسة كادراً تعليمياً مكتملاً ومؤهلاً بما يتسق مع المهام الموكلة له.", 22, "الأهلية والعالمية فقط", "بيانات المعلمين وتخصصاتهم ومؤهلاتهم وسنوات الخبرة (ص 10، 19)"),
                    ("1-4-1-2", "(*) توفر المدرسة كادراً إدارياً مكتملاً ومؤهلاً بما يتسق مع المهام الموكلة له.", 22, "الأهلية والعالمية فقط", "بيانات الهيئة الإدارية في نموذج الجاهزية (ص 18)"),
                    ("1-4-1-3", "(*) تظهر المدرسة الملاءة والاستدامة المالية.", 22, "الأهلية والعالمية فقط", "وثائق الملاءة والاستدامة المالية للمدارس الأهلية والعالمية (ص 22)"),
                    ("1-4-1-4", "تدعم المدرسة منسوبيها للحصول على الرخصة المهنية، وتتابعها.", 22, "الكل", "نظام الرخص المهنية للمعلمين (ص 8)"),
                    ("1-4-1-5", "تدعم المدرسة التطوير المهني لمنسوبيها وفقاً لنتائج التقويم وتحليل احتياجاتهم.", 22, "الكل", "خطة التطوير المهني لمنسوبي المدرسة (ص 14)"),
                    ("1-4-1-6", "تطبق المدرسة التقويم الذاتي المبني على المعايير المعتمدة من الهيئة بشكل مستمر.", 22, "الكل", "ملف التقويم الذاتي ومنصة تميز الرقمية (ص 12-13، 19)"),
                    ("1-4-1-7", "تنفذ المدرسة خطة التحسين بناء على نتائج التقويم المدرسي، وتتابعها.", 22, "الكل", "نموذج خطة التحسين ومتابعة تنفيذها (ص 13، 19)"),
                ],
            },
            {
                "code": "1-5-1",
                "name": "حقوق المتعلم وحمايته",
                "page": 22,
                "indicators": [
                    ("1-5-1-1", "تلتزم المدرسة بالمحافظة على حقوق المتعلمين، وحمايتهم.", 22, "الكل", "الإجراءات المتبعة لحماية المتعلم والحفاظ على حقوقه (ص 14)"),
                    ("1-5-1-2", "توفر المدرسة مناخاً آمناً للتعلم والنمو نفسياً واجتماعياً.", 22, "الكل", "مقابلات المتعلمين والموجه الطلابي واستبانات الأمان (ص 15، 17)"),
                ],
            },
        ],
    },
    {
        "code": "2",
        "name": "التعليم والتعلم",
        "page": 23,
        "description": "ترتكز بيئة التعلم حول المتعلم، وتتنوع إستراتيجيات وأنشطة التعليم والتعلم فيها لتلبية احتياجات المتعلمين، وتنمية قدراتهم في اكتساب المعارف والمهارات وتطبيقها وتحليلها وتقويمها، وتطبيق أساليب وأدوات تقويم متنوعة وفاعلة لدعم تعلمهم، وتحسين أدائهم.",
        "standards": [
            {
                "code": "2-1-1",
                "name": "بناء خبرات التعلم",
                "page": 23,
                "indicators": [
                    ("2-1-1-1", "توفر المدرسة فرصاً متكافئة للتعلم تلبي احتياجات المتعلمين، ومنهم ذوو الإعاقة والموهوبون.", 23, "الكل", "الملاحظة الصفية - بند توفير فرص تعلم متكافئة (ص 16)"),
                    ("2-1-1-2", "تدعم المدرسة تنفيذ المناهج بما يحقق نواتج التعلم المستهدفة.", 23, "الكل", "تحليل الوثائق والملاحظة الصفية (ص 14، 16)"),
                    ("2-1-1-3", "تنوع المدرسة في إستراتيجيات التعليم والتعلم؛ لتلبية احتياجات المتعلمين، ودعم تعلمهم.", 23, "الكل", "الملاحظة الصفية - بند أنواع إستراتيجيات التعليم والتعلم (ص 16)"),
                    ("2-1-1-4", "تفعل المدرسة التقنية الرقمية؛ لدعم تعلم المتعلمين وتلبية احتياجاتهم.", 23, "الكل", "الملاحظة الصفية - الدمج بين التعلم الصفي والإلكتروني (ص 16)"),
                    ("2-1-1-5", "تنفذ المدرسة أنشطة تعلم تطبيقية ترتبط بحياة المتعلمين.", 23, "الكل", "نماذج من أنشطة التعليم والتعلم (ص 14)"),
                    ("2-1-1-6", "تنمي المدرسة المهارات القرائية والعددية الأساسية لدى المتعلمين.", 23, "الكل", "الملاحظة الصفية - تنمية المهارات القرائية والعددية الأساسية (ص 16)"),
                    ("2-1-1-7", "تنمي المدرسة مهارات التفكير والبحث والابتكار لدى المتعلمين.", 23, "الكل", "الملاحظة الصفية - مهارات التفكير والاستقصاء (ص 16)"),
                    ("2-1-1-8", "تنمي المدرسة المهارات العاطفية والاجتماعية لدى المتعلمين.", 23, "الكل", "الملاحظة الصفية - المهارات الاجتماعية والعاطفية والجو النفسي (ص 16)"),
                    ("2-1-1-9", "تعزز المدرسة دافعية المتعلمين للتعلم، والاستمتاع به.", 23, "الكل", "الملاحظة الصفية واستبانة المتعلم (ص 15-16)"),
                ],
            },
            {
                "code": "2-2-1",
                "name": "تقويم التعلم",
                "page": 23,
                "indicators": [
                    ("2-2-1-1", "تطبق المدرسة أساليب وأدوات تقويم متنوعة؛ للكشف عن مستويات أداء المتعلمين المختلفة.", 23, "الكل", "عينة من نماذج تقويم أداء المتعلمين والملاحظة الصفية (ص 14، 16)"),
                    ("2-2-1-2", "تطبق المدرسة أساليب وأدوات متنوعة؛ لتقويم نواتج التعلم المستهدفة في مناهج التعليم.", 23, "الكل", "عينة من سجلات متابعة أداء المتعلمين وملفات الإنجاز (ص 14)"),
                    ("2-2-1-3", "تحلل المدرسة نتائج التقويم، وتوظفها في تحسين عمليات التعليم والتعلم والتقويم.", 23, "الكل", "تقارير الإنجاز التعليمي والتحصيل الدراسي (ص 19)"),
                    ("2-2-1-4", "تقدم المدرسة التغذية الراجعة للمتعلمين وأولياء أمورهم، وتتابع تقدمهم بشكل مستمر.", 23, "الكل", "الملاحظة الصفية - جودة التغذية الراجعة واستبانة الأسرة (ص 15-16)"),
                ],
            },
        ],
    },
    {
        "code": "3",
        "name": "نواتج التعلم",
        "page": 24,
        "description": "تمثل نواتج التعلم المعارف والمهارات والاتجاهات والقيم المتوقع تحقيقها لدى المتعلمين نتيجة مرورهم بخبرات تربوية مخطط لها وترتبط بالتحصيل التعليمي، والتطور الشخصي، والصحي والاجتماعي.",
        "standards": [
            {
                "code": "3-1-1",
                "name": "التحصيل التعليمي",
                "page": 24,
                "indicators": [
                    ("3-1-1-1", "يحقق المتعلمون نتائج مرتفعة في مجال القراءة وفقاً للاختبارات الوطنية.", 24, "الكل", "الاختبارات الوطنية (نافس) / القدرات والتحصيلي (ص 8)"),
                    ("3-1-1-2", "يحقق المتعلمون نتائج مرتفعة في مجال الرياضيات وفقاً للاختبارات الوطنية.", 24, "الكل", "الاختبارات الوطنية (نافس) / القدرات والتحصيلي (ص 8)"),
                    ("3-1-1-3", "يحقق المتعلمون نتائج مرتفعة في مجال العلوم وفقاً للاختبارات الوطنية.", 24, "الكل", "الاختبارات الوطنية (نافس) / القدرات والتحصيلي (ص 8)"),
                    ("3-1-1-4", "يحقق المتعلمون تقدماً في مجال القراءة قياساً على مستوى أداء المدرسة السابق في الاختبارات الوطنية.", 24, "الكل", "مقارنة نتائج الاختبارات الوطنية عبر الدورات (ص 8، 24)"),
                    ("3-1-1-5", "يحقق المتعلمون تقدماً في مجال الرياضيات قياساً على مستوى أداء المدرسة السابق في الاختبارات الوطنية.", 24, "الكل", "مقارنة نتائج الاختبارات الوطنية عبر الدورات (ص 8، 24)"),
                    ("3-1-1-6", "يحقق المتعلمون تقدماً في مجال العلوم قياساً على مستوى أداء المدرسة السابق في الاختبارات الوطنية.", 24, "الكل", "مقارنة نتائج الاختبارات الوطنية عبر الدورات (ص 8، 24)"),
                ],
            },
            {
                "code": "3-2-1",
                "name": "التطور الشخصي والصحي والاجتماعي",
                "page": 24,
                "indicators": [
                    ("3-2-1-1", "يظهر المتعلمون الاعتزاز بالقيم والهوية الوطنية.", 24, "الكل", "مقابلات المتعلمين والاستبانات (ص 15، 17)"),
                    ("3-2-1-2", "يظهر المتعلمون اتجاهات إيجابية نحو ذواتهم والآخرين.", 24, "الكل", "مقابلات المتعلمين والموجه الطلابي (ص 17)"),
                    ("3-2-1-3", "يظهر المتعلمون التزاماً بالممارسات الصحية السليمة.", 24, "الكل", "البرامج والأنشطة المعززة للصحة (ص 15)"),
                    ("3-2-1-4", "يشارك المتعلمون في الأنشطة المجتمعية والأعمال التطوعية.", 24, "الكل", "تقارير المشاركات والمسابقات والأنشطة (ص 15)"),
                    ("3-2-1-5", "يلتزم المتعلمون بقواعد السلوك والانضباط المدرسي.", 24, "الكل", "تقارير الانضباط المدرسي والسلوك (ص 15)"),
                    ("3-2-1-6", "يظهر المتعلمون الاستقلالية، والقدرة على التعلم الذاتي.", 24, "الكل", "عينة من ملفات إنجاز المتعلمين (ص 14)"),
                    ("3-2-1-7", "يظهر المتعلمون اعتزازاً بثقافتهم واحتراماً للتنوع الثقافي في المجتمع.", 24, "الكل", "مقابلات المتعلمين واستبانة المتعلم (ص 15، 17)"),
                ],
            },
        ],
    },
    {
        "code": "4",
        "name": "البيئة المدرسية",
        "page": 25,
        "description": "تحقق البيئة المدرسية المتطلبات الأساسية وضمان جودة عناصر الأمن والسلامة؛ لتمكين مجتمع المدرسة بمختلف فئاتهم من تحقيق الأهداف التعليمية والتوقعات العالية لنواتج التعلم المستهدفة لدى المتعلمين.",
        "standards": [
            {
                "code": "4-1-1",
                "name": "المبنى المدرسي",
                "page": 25,
                "indicators": [
                    ("4-1-1-1", "توفر المدرسة مبنى تعليمي يستوفي المواصفات والاشتراطات المعتمدة من حيث النوع والخدمات المساندة.", 25, "الكل", "تقارير حالة المبنى وملاحظة البيئة التعليمية (ص 10، 17)"),
                    ("4-1-1-2", "تنظيم مبنى المدرسة ملائم لعدد المتعلمين وخصائص المرحلة العمرية، ومنهم ذوو الإعاقة.", 25, "الكل", "ملاحظة البيئة التعليمية - تنظيم الفصول وتجهيزات ذوي الإعاقة (ص 17)"),
                    ("4-1-1-3", "تتوافر فصول ومعامل ملائمة للعملية التعليمية تلبي احتياجات المتعلمين، ومنهم ذوو الإعاقة.", 25, "الكل", "أعداد الفصول والمعامل والتجهيزات التقنية (ص 10، 17)"),
                    ("4-1-1-4", "تلبي المرافق والتجهيزات والخدمات المساندة احتياجات المتعلمين، ومنهم ذوو الإعاقة.", 25, "الكل", "ملاحظة البيئة التعليمية - المقصف والفناء والمرافق (ص 17)"),
                ],
            },
            {
                "code": "4-2-1",
                "name": "الأمن والسلامة",
                "page": 25,
                "indicators": [
                    ("4-2-1-1", "تتوافر في مبنى المدرسة ومرافقها جميع متطلبات الأمن والسلامة.", 25, "الكل", "خطة الأمن والسلامة وخطط الإخلاء وتقويمها (ص 14)"),
                    ("4-2-1-2", "تتابع المدرسة صيانة المبنى وجميع مرافقه وتجهيزاته بشكل دوري.", 25, "الكل", "ملاحظة البيئة التعليمية - وسائل الأمن والسلامة والصيانة (ص 17)"),
                    ("4-2-1-3", "تتابع المدرسة نظافة المبنى المدرسي وجميع مرافقه بشكل مستمر.", 25, "الكل", "ملاحظة البيئة التعليمية - المرافق والخدمات (ص 17)"),
                ],
            },
        ],
    },
]


def seed_initial_data(db: Session) -> None:
    """تهيئة الأطر الرسمية والباقات والبيانات التجريبية عند التشغيل الأول فقط."""
    if db.query(AccreditationFramework).count() > 0:
        return

    # 1) الإطار السعودي الرسمي (ETEC 2026)
    sa_fw = AccreditationFramework(
        code="SA-ETEC-2026",
        country_code="SA",
        country_name="المملكة العربية السعودية",
        authority_name="هيئة تقويم التعليم والتدريب (ETEC)",
        title="معايير التقويم والتصنيف والاعتماد المدرسي للتعليم العام",
        version=SA_DOC_VERSION,
        source_document=SA_DOC_TITLE,
        is_official_loaded=True,
        notes="مستورد بالكامل من الدليل الرسمي المرفق (صفحات 8، 13، 14-18، 21-25). لا ينص الدليل على أوزان رقمية منفردة للمؤشرات، وتطبق المؤشرات ذات النجمة (*) على المدارس الأهلية والعالمية فقط.",
    )
    db.add(sa_fw)
    db.flush()

    # مستويات الأداء الرسمية (صفحة 13)
    levels = [
        ("التميز", 90.0, 100.0, "مستوى أداء متميز متوسط األداء من (90% فأعلى)، ويتطلب استدامة التميز والابتكار.", "#108A65", 13),
        ("التقدم", 75.0, 89.99, "مستوى أداء جيد متوسط الأداء من (75% إلى أقل من 90%)، ويتطلب استمرار المتابعة للتحسين والتطوير.", "#1D6FA5", 13),
        ("الانطالق", 50.0, 74.99, "مستوى أداء مقبول متوسط الأداء من (50% إلى أقل من 75%)، ويتطلب تحسينات كبيرة في بعض المجالات.", "#D97706", 13),
        ("التهيئة", 0.0, 49.99, "مستوى أداء منخفض متوسط الأداء (أقل من 50%)، ويتطلب إحداث تدخلات جوهرية للتحسين والتطوير في معظم مجالات التقويم.", "#DC2626", 13),
    ]
    for name, mn, mx, desc, color, pg in levels:
        db.add(PerformanceLevel(
            framework_id=sa_fw.id,
            name=name,
            min_percent=mn,
            max_percent=mx,
            description=desc,
            color_hex=color,
            source_page=pg,
        ))

    # بناء الشجرة الهرمية الرسمية لـ ETEC
    all_sa_indicators: list[Indicator] = []
    first_domain_id = None
    for d_idx, dom in enumerate(SA_OFFICIAL_TREE, start=1):
        d_obj = Domain(
            framework_id=sa_fw.id,
            code=dom["code"],
            name=dom["name"],
            description=dom["description"],
            sort_order=d_idx,
            source_document=SA_DOC_TITLE,
            source_version=SA_DOC_VERSION,
            source_page=dom["page"],
        )
        db.add(d_obj)
        db.flush()
        if first_domain_id is None:
            first_domain_id = d_obj.id

        for s_idx, std in enumerate(dom["standards"], start=1):
            s_obj = Standard(
                domain_id=d_obj.id,
                code=std["code"],
                name=std["name"],
                description=f"معيار {std['name']} ضمن مجال {dom['name']}",
                sort_order=s_idx,
                source_document=SA_DOC_TITLE,
                source_version=SA_DOC_VERSION,
                source_page=std["page"],
            )
            db.add(s_obj)
            db.flush()

            for code, text, page, applies_to, tools in std["indicators"]:
                ind = Indicator(
                    standard_id=s_obj.id,
                    code=code,
                    text=text,
                    practices="ممارسات التقويم الذاتي المحددة وفق الدليل الإجرائي وتطبيق أدوات الجمع (ص 14-18).",
                    verification_requirements="تحليل الوثائق، الاستبانات، الملاحظة الصفية، ملاحظة البيئة التعليمية، والمقابلات.",
                    suggested_evidence=tools,
                    measurement_tools=tools,
                    applies_to_school_types=applies_to,
                    official_weight=None,  # لا نخترع أوزاناً غير مذكورة في المصدر الرسمي
                    source_document=SA_DOC_TITLE,
                    source_version=SA_DOC_VERSION,
                    source_page=page,
                )
                db.add(ind)
                db.flush()
                all_sa_indicators.append(ind)

    # 2) باقات الاشتراك التجاري للمدارس السعودية
    plans = [
        SubscriptionPlan(
            code="SOLO-COORD",
            name="الباقة الفردية (مستشار / منسق جودة)",
            tier_type="individual",
            monthly_price_sar=149.0,
            annual_price_sar=1490.0,
            max_users=3,
            max_storage_mb=2048,
            max_institutions=1,
            trial_days=14,
            features_json=json.dumps(["التقويم الذاتي", "مكتبة الشواهد", "التقارير الأساسية", "استشارات خبير الجودة الذكي"], ensure_ascii=False),
        ),
        SubscriptionPlan(
            code="INST-PRO",
            name="باقة المؤسسة التعليمية المتكاملة",
            tier_type="institution",
            monthly_price_sar=490.0,
            annual_price_sar=4900.0,
            max_users=35,
            max_storage_mb=20480,
            max_institutions=1,
            trial_days=14,
            features_json=json.dumps(["جميع الوحدات التسع", "خطط PDCA", "نواتج التعلم وأداء المعلمين", "المراجعة الداخلية والخارجية", "تصدير Word/Excel/PDF", "خبير الجودة الذكي"], ensure_ascii=False),
        ),
        SubscriptionPlan(
            code="MULTI-GROUP",
            name="باقة الإدارات والمجموعات متعددة المؤسسات",
            tier_type="multi_institution",
            monthly_price_sar=1490.0,
            annual_price_sar=14900.0,
            max_users=250,
            max_storage_mb=102400,
            max_institutions=25,
            trial_days=30,
            features_json=json.dumps(["حوكمة مركزية لعدة مدارس ومجمعات", "معايير ETEC 2026 المعتمدة", "تقارير مقارنة قيادية", "دعم API ونسخ احتياطي متقدم"], ensure_ascii=False),
        ),
    ]
    for p in plans:
        db.add(p)
    db.flush()

    # 3) مؤسسة سعودية تجريبية موسومة بوضوح
    sa_school = Institution(
        name="مدرسة الرواد الأهلية النموذجية (بيانات تجريبية)",
        code="DEMO-SA-01",
        country_code="SA",
        framework_id=sa_fw.id,
        institution_type="أهلية",
        stage="متوسط وثانوي",
        education_admin="إدارة تعليم الرياض",
        city="الرياض",
        students_count=420,
        teachers_count=34,
        classrooms_count=18,
        labs_count=4,
        is_demo=True,
    )
    db.add(sa_school)
    db.flush()

    db.add(InstitutionWorkflowState(
        institution_id=sa_school.id,
        independence_status="independent",
        families_count=280,
        stages_checklist_json=json.dumps({
            "st-1": True, "st-2": True, "st-3": True, "st-4": True,
            "st-5": True, "st-6": True, "st-7": False, "st-8": False,
            "st-9": False, "st-10": False,
        }),
    ))

    now = datetime.now(timezone.utc)
    db.add(InstitutionSubscription(
        institution_id=sa_school.id,
        plan_id=plans[1].id,
        billing_cycle="trial",
        status="trialing",
        started_at=now,
        expires_at=now + timedelta(days=14),
    ))

    # 4) حسابات المستخدمين التسعة للتجربة والاختبار
    demo_pw = hash_password("Quality@2026")
    demo_users = [
        ("admin", "م. عبدالله المنصور (مدير النظام - تجريبي)", "admin@quality.local", ROLE_SUPER_ADMIN, None, None),
        ("director", "أ. فهد العتيبي (مدير المدرسة - تجريبي)", "director@quality.local", ROLE_INSTITUTION_DIRECTOR, sa_school.id, None),
        ("coordinator", "د. سارة القحطاني (منسقة الجودة - تجريبي)", "coord@quality.local", ROLE_QUALITY_COORDINATOR, sa_school.id, None),
        ("domain_lead", "أ. خالد الدوسري (مسؤول مجال الإدارة - تجريبي)", "lead@quality.local", ROLE_DOMAIN_LEAD, sa_school.id, first_domain_id),
        ("teacher", "أ. نورة الشهري (معلمة رياضيات - تجريبي)", "teacher@quality.local", ROLE_TEACHER, sa_school.id, None),
        ("team_member", "أ. ماجد الحربي (عضو فريق التقويم الذاتي - تجريبي)", "team@quality.local", ROLE_QUALITY_TEAM, sa_school.id, None),
        ("internal_auditor", "أ. ريم السبيعي (المراجعة الداخلية - تجريبي)", "iaudit@quality.local", ROLE_INTERNAL_AUDITOR, sa_school.id, None),
        ("external_auditor", "د. طارق الغامدي (المراجع الخارجي - تجريبي)", "eaudit@quality.local", ROLE_EXTERNAL_AUDITOR, sa_school.id, None),
        ("viewer", "أ. ليلى الزهراني (مستخدم مشاهد - تجريبي)", "viewer@quality.local", ROLE_VIEWER, sa_school.id, None),
    ]
    user_map: dict[str, User] = {}
    for uname, fname, email, role, inst_id, dom_id in demo_users:
        u = User(
            username=uname,
            full_name=fname,
            email=email,
            password_hash=demo_pw,
            role=role,
            institution_id=inst_id,
            assigned_domain_id=dom_id,
            is_active=True,
            is_demo=True,
        )
        db.add(u)
        db.flush()
        user_map[uname] = u

    # 6) تقييمات ذاتية تجريبية على مؤشرات ETEC الرسمية (موسومة بوضوح is_demo=True)
    demo_scores = [
        92, 85, 95, 88, 78, 80, 72, 90, 76, 68,
        84, 82, 80, 65, 74, 88, 70, 94, 91,
        86, 84, 78, 72, 75, 88, 69, 82, 85, 77, 81, 64, 73,
        74, 71, 68, 76, 73, 70, 92, 86, 80, 75, 88, 79, 84,
        88, 85, 82, 78, 91, 83, 87,
    ]
    for idx, ind in enumerate(all_sa_indicators):
        sc = float(demo_scores[idx % len(demo_scores)])
        status_label = "متحقق كلياً" if sc >= 90 else ("متحقق جزئياً (تقدم)" if sc >= 75 else "يحتاج تحسين")
        missing = "" if sc >= 85 else "يحتاج استكمال توثيق محاضر المتابعة الدورية وتحليل الأثر."
        db.add(SelfEvaluation(
            institution_id=sa_school.id,
            indicator_id=ind.id,
            cycle_name="الدورة التجريبية 1447هـ - 2026م",
            achievement_score=sc,
            achievement_status=status_label,
            available_evidence=f"وثيقة مسجلة مبدئياً ({ind.measurement_tools})",
            missing_evidence=missing,
            strengths="تعاون واضح بين فريق التقويم الذاتي ومنسوبي المدرسة." if sc >= 80 else "توفر الحد الأدنى من التخطيط الأساسي.",
            weaknesses="تفاوت في توثيق الأدلة الرقمية لبعض الفصول." if sc < 85 else "",
            challenges="ضيق الوقت بين الدورات التشغيلية.",
            improvement_suggestions="أتمتة جمع الشواهد أسبوعياً وربطها مباشرة بالمؤشر.",
            responsible_person="د. سارة القحطاني",
            evaluation_date="2026-12-01",
            updated_by_user_id=user_map["coordinator"].id,
            is_demo=True,
        ))

    # 7) شواهد تجريبية فعلية مخزنة على القرص
    sample_files = [
        (
            "الخطة التشغيلية للمدرسة 1447هـ (تجريبي).txt",
            "الخطة التشغيلية السنوية للمدرسة - تشمل الأهداف الاستراتيجية ومؤشرات الأداء وجدول المتابعة الربعي للمؤشر (1-1-1-1) و(1-1-1-2).",
            "الخطط التشغيلية والتحسين",
            "1-1-1-1",
            "2027-06-30",
        ),
        (
            "محضر تشكيل فريق التقويم الذاتي (تجريبي).txt",
            "محضر اجتماع تشكيل فريق التقويم الذاتي برئاسة مدير المدرسة وعضوية أربعة معلمين من ذوي الخبرة والتميز وفق الدليل الإجرائي صفحة 11.",
            "محاضر الاجتماعات",
            "1-4-1-6",
            "2027-03-01",
        ),
        (
            "تقرير نتائج الاختبارات الوطنية نافس (تجريبي).txt",
            "تحليل نتائج المتعلمين في القراءة والرياضيات والعلوم وفق اختبارات نافس، مع خطة علاجية للفجوات المهارية في الصفوف المتوسطة.",
            "نتائج الطلاب والاختبارات",
            "3-1-1-2",
            "2027-05-15",
        ),
        (
            "خطة الأمن والسلامة وتقارير الإخلاء (تجريبي).txt",
            "خطة الإخلاء الفرضية وسجل فحص طفايات الحريق ومخارج الطوارئ وتدريب المنسوبين على الأمن والسلامة.",
            "سجلات المتابعة والأمن والسلامة",
            "4-2-1-1",
            "2026-12-20",
        ),
    ]
    ind_by_code = {i.code: i for i in all_sa_indicators}
    for fname, content, cat, icode, exp in sample_files:
        raw = content.encode("utf-8")
        sha = hashlib.sha256(raw).hexdigest()
        dest = UPLOAD_DIR / f"demo_{sha[:10]}_{fname}"
        dest.write_bytes(raw)
        ind_obj = ind_by_code.get(icode)
        ev = Evidence(
            institution_id=sa_school.id,
            domain_id=ind_obj.standard.domain_id if ind_obj else None,
            standard_id=ind_obj.standard_id if ind_obj else None,
            indicator_id=ind_obj.id if ind_obj else None,
            title=fname.replace(".txt", ""),
            category=cat,
            suggested_category=cat,
            file_name=fname,
            stored_path=str(dest),
            mime_type="text/plain",
            file_size_bytes=len(raw),
            sha256_hash=sha,
            extracted_text=content,
            access_level="internal",
            expires_at=exp,
            status="معتمد",
            uploaded_by_user_id=user_map["coordinator"].id,
            is_demo=True,
        )
        db.add(ev)
        db.flush()
        db.add(EvidenceRevision(
            evidence_id=ev.id,
            action="رفع أولي (بيانات تجريبية)",
            notes="تمت أرشفة الشاهد وربطه بالمؤشر المرجعي.",
            actor_name=user_map["coordinator"].full_name,
        ))

    # 8) خطط تحسين PDCA تجريبية
    pdca_items = [
        ("رفع كفاءة توظيف مهارات التفكير والبحث في الحصص", "2-1-1-7", "Do", "قيد التنفيذ", 65, "2027-01-15"),
        ("تطوير متابعة حصول المعلمين على الرخصة المهنية", "1-4-1-4", "Check", "قيد التنفيذ", 80, "2026-12-30"),
        ("تحسين نواتج التعلم في الرياضيات بالاختبارات الوطنية", "3-1-1-2", "Plan", "متأخرة", 35, "2026-12-01"),
        ("تفعيل الشراكة المجتمعية مع مؤسسات الحي", "1-3-1-3", "Act", "مكتملة", 100, "2026-11-20"),
    ]
    for title, icode, stage, st, prog, due in pdca_items:
        ind_obj = ind_by_code.get(icode)
        db.add(ImprovementPlan(
            institution_id=sa_school.id,
            indicator_id=ind_obj.id if ind_obj else None,
            title=f"{title} (تجريبي)",
            problem_statement="انخفاض نسبي في مستوى تحقق المؤشر مقارنة بالهدف المؤسسي (>=90%).",
            root_cause_analysis="نقص أدوات القياس الدورية وتفاوت تطبيق الاستراتيجيات بين الفصول.",
            priority="عالية",
            smart_goal="رفع نسبة تحقق المؤشر إلى 90% فأعلى قبل نهاية الفصل الدراسي.",
            pdca_stage=stage,
            executive_actions="تنفيذ ورش تطبيقية، زيارات تبادلية، ومتابعة أسبوعية لمؤشرات التقدم.",
            responsible_person="د. سارة القحطاني",
            resources_needed="حقيبة تدريبية رقمية + نماذج متابعة صفية.",
            start_date="2026-10-01",
            due_date=due,
            success_kpi="نسبة تحقق >= 90% في دورة القياس التالية.",
            execution_progress=prog,
            impact_measurement="تحسن مبدئي في عينات الملاحظة الصفية." if prog >= 60 else "قيد الرصد.",
            sustainability_check="تضمين الأداة ضمن الإجراءات التشغيلية المعتمدة." if st == "مكتملة" else "",
            status=st,
            is_demo=True,
        ))

    # 9) نواتج التعلم وخرائط المنهج (تجريبية)
    db.add_all([
        LearningOutcomeRecord(
            institution_id=sa_school.id,
            subject_name="الرياضيات",
            grade_level="الثالث المتوسط",
            classroom_name="3/أ",
            term_name="الفصل الأول 1447هـ",
            exam_type="نافس",
            total_students=32,
            average_score=74.5,
            pass_rate=87.5,
            struggling_students_count=4,
            excellent_students_count=10,
            strengths="إتقان العمليات الجبرية الأساسية.",
            weaknesses="تحتاج مهارات حل المسائل الهندسية والاستدلال دعمًا إضافيًا.",
            remedial_or_enrichment_plan="خطة علاجية أسبوعية لـ 4 طلاب + مجموعات إثرائية للمتفوقين.",
            improvement_follow_up="تحسن المتوسط بنسبة 6% في الاختبار التشخيصي الثاني.",
            is_demo=True,
        ),
        LearningOutcomeRecord(
            institution_id=sa_school.id,
            subject_name="اللغة العربية (القراءة)",
            grade_level="الثالث المتوسط",
            classroom_name="3/ب",
            term_name="الفصل الأول 1447هـ",
            exam_type="نافس",
            total_students=30,
            average_score=86.2,
            pass_rate=96.7,
            struggling_students_count=1,
            excellent_students_count=16,
            strengths="الفهم القرائي والتحليل النصي.",
            weaknesses="تنوع بسيط في مهارات الكتابة الإقناعية.",
            remedial_or_enrichment_plan="برنامج القارئ المبدع الإثرائي.",
            improvement_follow_up="متابعة مستمرة في ملف الإنجاز.",
            is_demo=True,
        ),
    ])
    db.add(CurriculumMap(
        institution_id=sa_school.id,
        subject_name="الرياضيات",
        grade_level="الثالث المتوسط",
        unit_title="الدوال الخطية والتحليل البياني (تجريبي)",
        learning_objectives="تمثيل الدوال الخطية وتحليل الميل في مواقف حياتية.",
        target_outcomes="استنتاج العلاقة الخطية وحل مسائل تطبيقية بدقة >= 85%.",
        teaching_strategies="التعلم القائم على المشكلات + المحاكاة الرقمية.",
        assessment_tools="اختبار قصير + مهمة أدائية + ملف إنجاز.",
        linked_indicator_code="2-1-1-2",
        is_demo=True,
    ))

    # 10) أداء المعلمين والزيارات الصفية (تجريبي)
    db.add(TeacherPerformance(
        institution_id=sa_school.id,
        teacher_name="أ. نورة الشهري (تجريبي)",
        specialty="الرياضيات",
        professional_license_status="سارية (مستوى ممارس)",
        visit_purpose="ملاحظة صفية لأغراض التقويم الذاتي (غير مرتبطة بتقويم الأداء الوظيفي - ص 16)",
        visit_date="2026-11-18",
        observer_name="د. سارة القحطاني",
        lesson_planning_score=92.0,
        lesson_execution_score=89.0,
        teaching_strategies_score=86.0,
        classroom_management_score=94.0,
        assessment_score=84.0,
        differentiation_score=80.0,
        student_outcomes_impact_score=85.0,
        professional_dev_hours=24,
        feedback_notes="تفعيل متميز للتقنية الرقمية؛ يوصى بتوسيع أنشطة التفريق للمتعلمين ذوي الاحتياج الإضافي.",
        pd_plan="حضور ورشة التعليم المتمايز وتصميم التقويم البنائي.",
        is_demo=True,
    ))

    # 11) مراجعة داخلية تجريبية
    audit = AuditSession(
        institution_id=sa_school.id,
        audit_type="internal",
        title="محاكاة المراجعة الداخلية - الفصل الأول (تجريبي)",
        lead_auditor="أ. ريم السبيعي",
        audit_date="2026-11-25",
        status="جارية",
        overall_summary="جاهزية مرتفعة في مجالي الإدارة المدرسية والبيئة المدرسية، مع حاجة لاستكمال شواهد التحصيل الدراسي.",
        is_demo=True,
    )
    db.add(audit)
    db.flush()
    for code, passed, suff, notes in [
        ("1-1-1-1", True, "كافية", "الخطة التشغيلية مكتملة ومعتمدة."),
        ("2-1-1-7", False, "جزئية", "الشواهد المرفوعة تحتاج عينات أكثر من أنشطة البحث والابتكار."),
        ("3-1-1-2", False, "غير كافية", "مطلوب إرفاق مقارنة نتائج نافس للعام السابق."),
        ("4-2-1-1", True, "كافية", "خطط الإخلاء وتقارير السلامة محدثة."),
    ]:
        ind_obj = ind_by_code.get(code)
        if ind_obj:
            db.add(AuditChecklistItem(
                session_id=audit.id,
                indicator_id=ind_obj.id,
                checklist_passed=passed,
                evidence_sufficiency=suff,
                auditor_notes=notes,
                strengths_found="التزام فريق الجودة" if passed else "",
                improvement_opportunities="توثيق الأثر" if not passed else "",
                corrective_action="" if passed else "استكمال الشاهد خلال 14 يوماً.",
                corrective_status="مغلق" if passed else "مفتوح",
            ))

    # 12) تنبيهات
    db.add_all([
        Notification(
            institution_id=sa_school.id,
            severity="warning",
            title="قرب انتهاء صلاحية شاهد أمن وسلامة",
            message="ينتهي تاريخ صلاحية ملف 'خطة الأمن والسلامة وتقارير الإخلاء' بتاريخ 2026-12-20.",
        ),
        Notification(
            institution_id=sa_school.id,
            severity="danger",
            title="خطة تحسين متأخرة عن الموعد",
            message="خطة 'تحسين نواتج التعلم في الرياضيات بالاختبارات الوطنية' تجاوزت تاريخ الاستحقاق (2026-12-01).",
        ),
    ])

    db.commit()
