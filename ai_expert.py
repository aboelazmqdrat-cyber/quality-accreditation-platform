"""وحدة خبير الجودة الذكي – AI Quality Expert."""
from __future__ import annotations

import json
import re
from typing import Any, Optional

from sqlalchemy.orm import Session

from app.models import (
    AIConsultation,
    AuditChecklistItem,
    Domain,
    Evidence,
    ImprovementPlan,
    Indicator,
    Institution,
    LearningOutcomeRecord,
    PerformanceLevel,
    SelfEvaluation,
    Standard,
)

AI_MANDATORY_DISCLAIMER = (
    "تنبيه حوكمة الجودة: هذا المخرج استشاري لمساندة فريق الجودة ولا يمثل قرار اعتماد رسمي. "
    "كما أن مجرد وجود ملف أو شاهد مرفوع لا يُعد دليلاً كافياً على تحقق المؤشر ما لم يُتحقق من جودته وتفعيله وأثره، "
    "وتخضع جميع التوصيات للمراجعة والاعتماد البشري."
)


def _match_indicators_by_keywords(db: Session, framework_id: int, text: str, limit: int = 5) -> list[Indicator]:
    indicators = (
        db.query(Indicator)
        .join(Standard)
        .join(Domain)
        .filter(Domain.framework_id == framework_id)
        .all()
    )
    if not indicators:
        return []
    # مطابقة مباشرة برمز المؤشر إن وجد
    explicit_codes = set(re.findall(r"\b\d+-\d+-\d+-\d+\b", text))
    if explicit_codes:
        exact = [ind for ind in indicators if ind.code in explicit_codes]
        if exact:
            return exact[:limit]
    scored: list[tuple[int, Indicator]] = []
    tokens = [t for t in re.split(r"[\s،.,؛:()\-]+", text) if len(t) >= 3]
    for ind in indicators:
        score = 0
        hay = f"{ind.text} {ind.measurement_tools} {ind.standard.name} {ind.standard.domain.name}"
        for tok in tokens:
            if tok in hay:
                score += 2
        if score > 0:
            scored.append((score, ind))
    scored.sort(key=lambda x: x[0], reverse=True)
    return [ind for _, ind in scored[:limit]]


def _format_citation(ind: Indicator) -> dict[str, Any]:
    return {
        "indicator_code": ind.code,
        "indicator_text": ind.text,
        "domain": ind.standard.domain.name,
        "standard": ind.standard.name,
        "source_document": ind.source_document,
        "source_version": ind.source_version,
        "source_page": ind.source_page,
    }


def _build_official_section(db: Session, inst: Institution, matched: list[Indicator]) -> tuple[str, list[dict[str, Any]]]:
    fw = inst.framework
    citations = [_format_citation(i) for i in matched]
    if not fw.is_official_loaded:
        return (
            f"الإطار المرتبط بهذه المؤسسة هو ({fw.authority_name} - {fw.country_name})، "
            "ولم يتم استيراد دليل رسمي معتمد له حتى الآن؛ لذا لا يمكن تقديم أي معلومات معيارية موثقة دون رفع المصدر الرسمي.",
            [],
        )

    lines = [
        f"المرجع الرسمي المعتمد: {fw.source_document} ({fw.version}) – {fw.authority_name}.",
    ]
    if matched:
        lines.append("المؤشرات الرسمية ذات الصلة:")
        for c in citations:
            pg = f"صفحة {c['source_page']}" if c["source_page"] else "صفحة غير محددة"
            lines.append(f"- المؤشر ({c['indicator_code']}) [{c['domain']} / {c['standard']}]: «{c['indicator_text']}» (المصدر: {c['source_document']}، {pg}).")
    else:
        lines.append("لم يرد في سؤالك تطابق مباشر مع مؤشر محدد في الإطار المحمل، ويمكنك ذكر رمز المؤشر مثل (1-1-1-1) لربطه بالصفحة الرسمية بدقة.")
    return "\n".join(lines), citations


def run_ai_expert(
    db: Session,
    inst: Institution,
    user_id: Optional[int],
    task_type: str,
    prompt_text: str,
    evidence_id: Optional[int] = None,
    survey_data_json: Optional[str] = None,
) -> AIConsultation:
    """تشغيل مهام خبير الجودة الذكي الـ 14 مع التوثيق الرسمي وحفظ السجل للمراجعة البشرية."""
    ev: Optional[Evidence] = None
    if evidence_id is not None:
        ev = db.query(Evidence).filter(Evidence.id == evidence_id, Evidence.institution_id == inst.id).first()

    search_blob = prompt_text + ("\n" + ev.extracted_text[:2000] if ev and ev.extracted_text else "")
    matched = _match_indicators_by_keywords(db, inst.framework_id, search_blob)
    official_text, citations = _build_official_section(db, inst, matched)

    # تجميع بيانات حقيقية من المؤسسة للتحليل
    evals = db.query(SelfEvaluation).filter(SelfEvaluation.institution_id == inst.id).all()
    evidences = db.query(Evidence).filter(Evidence.institution_id == inst.id).all()
    plans = db.query(ImprovementPlan).filter(ImprovementPlan.institution_id == inst.id).all()
    outcomes = db.query(LearningOutcomeRecord).filter(LearningOutcomeRecord.institution_id == inst.id).all()
    levels = db.query(PerformanceLevel).filter(PerformanceLevel.framework_id == inst.framework_id).all()

    avg_score = round(sum(e.achievement_score for e in evals) / len(evals), 1) if evals else 0.0
    low_evals = sorted([e for e in evals if e.achievement_score < 75], key=lambda x: x.achievement_score)[:5]
    unlinked_evals = [e for e in evals if not any(ev_i.indicator_id == e.indicator_id for ev_i in evidences)]

    advisory_parts: list[str] = []

    if task_type == "analyze_evidence":
        if ev:
            words_count = len((ev.extracted_text or "").split())
            advisory_parts.append(f"تحليل الشاهد المرفوع: «{ev.title}» (الملف: {ev.file_name}، النوع: {ev.category}).")
            advisory_parts.append(f"- حجم النص المستخرج: {words_count} كلمة.")
            if words_count < 15:
                advisory_parts.append("- تنبيه جودة: النص المستخرج قليل جداً أو عبارة عن صورة/مسح ضوئي؛ يُنصح بإرفاق وصف تنفيذي وتاريخ اعتماد ومؤشر قياس الأثر.")
            else:
                snippet = " ".join((ev.extracted_text or "").split()[:60])
                advisory_parts.append(f"- مقتطف من المحتوى ذي الصلة: «{snippet}...»")
            advisory_parts.append("- تذكير منهجي: وجود الملف في المكتبة لا يكفي وحده لإثبات تحقق المؤشر، بل يلزم التحقق من اكتمال التوقيعات والتنفيذ الفعلي والأثر التربوي.")
        else:
            advisory_parts.append("يرجى اختيار شاهد محدد من مكتبة الشواهد لتحليل محتواه وربطه بالمؤشرات.")

    elif task_type == "detect_gaps":
        advisory_parts.append(f"تحليل الفجوات والنواقص للمؤسسة ({inst.name}):")
        advisory_parts.append(f"- إجمالي المؤشرات المقيمة: {len(evals)} | متوسط الجاهزية الحالي: {avg_score}%.")
        advisory_parts.append(f"- مؤشرات مقيمة دون شاهد مرفوع في المكتبة: {len(unlinked_evals)} مؤشراً.")
        if low_evals:
            advisory_parts.append("- أبرز المؤشرات ذات الأولوية للتحسين (أقل من 75%):")
            for le in low_evals:
                ind = db.query(Indicator).filter(Indicator.id == le.indicator_id).first()
                if ind:
                    advisory_parts.append(f"  * ({ind.code}) بنسبة {le.achievement_score}% — النواقص المسجلة: {le.missing_evidence or 'لم توثق بعد'}")
        expired_or_soon = [e_i for e_i in evidences if e_i.expires_at and e_i.expires_at <= "2027-01-15"]
        if expired_or_soon:
            advisory_parts.append(f"- يوجد {len(expired_or_soon)} شاهد/شواهد قريبة من انتهاء الصلاحية وتحتاج تحديثاً.")

    elif task_type == "suggest_evidence":
        advisory_parts.append("الشواهد المقترحة للمؤشرات المطابقة (اقتراح استشاري بناءً على أدوات التقويم):")
        if matched:
            for m in matched:
                advisory_parts.append(f"- المؤشر ({m.code}): {m.suggested_evidence or 'محضر توثيق + خطة تنفيذ + تقرير قياس أثر'}")
        else:
            advisory_parts.append("اذكر رمز المؤشر أو موضوعه لاقتراح قائمة الشواهد المناسبة بدقة.")

    elif task_type == "suggest_pdca":
        advisory_parts.append("مسودة خطة تحسين مقترحة وفق منهجية PDCA:")
        target_ind = matched[0] if matched else None
        advisory_parts.append(f"1. التخطيط (Plan): معالجة فجوة المؤشر {target_ind.code if target_ind else 'المستهدف'} عبر تحليل السبب الجذري وتحديد هدف ذكي (رفع التحقق إلى >= 90% خلال 8 أسابيع).")
        advisory_parts.append("2. التنفيذ (Do): تدريب الفريق المعني، تطبيق الإجراء التحسيني في الفصول/الأقسام، وتوثيق التنفيذ أسبوعياً.")
        advisory_parts.append("3. التحقق (Check): قياس الأثر عبر أدوات التقويم المعتمدة (الملاحظة الصفية / تحليل النتائج / الاستبانات) ومقارنة القبلي بالبعدي.")
        advisory_parts.append("4. التصحيح والاستدامة (Act): تعميم الممارسات الناجحة وتحديث الإجراء التشغيلي الدائم.")

    elif task_type == "draft_report":
        level_name = "غير مصنف"
        for lv in levels:
            if lv.min_percent <= avg_score <= lv.max_percent:
                level_name = lv.name
                break
        advisory_parts.append(f"مسودة التقرير التنفيذي لمؤسسة: {inst.name}")
        advisory_parts.append(f"- متوسط الأداء المقدر من التقييمات المدخلة: {avg_score}% (المستوى المقابل في الدليل ص 13: {level_name}).")
        advisory_parts.append(f"- عدد الشواهد المرفوعة: {len(evidences)} | خطط التحسين المسجلة: {len(plans)}.")
        advisory_parts.append("- الخلاصة الاستشارية: يُنصح بتكثيف استكمال الشواهد الناقصة في المؤشرات دون 75% وإغلاق الخطط المتأخرة قبل المراجعة الخارجية.")

    elif task_type == "meeting_minutes":
        advisory_parts.append(
            f"مسودة محضر اجتماع فريق الجودة / التقويم الذاتي\n"
            f"المؤسسة: {inst.name} | الموضوع: {prompt_text or 'متابعة جاهزية التقويم الذاتي'}\n"
            "الحضور: مدير المؤسسة (رئيس الفريق)، منسق الجودة، أعضاء فريق التقويم الذاتي.\n"
            "جدول الأعمال:\n"
            f"1. استعراض مؤشر الجاهزية الحالي ({avg_score}%) ومراجعة المؤشرات الأقل من 75%.\n"
            "2. فحص كفاية الشواهد المرفوعة ومطابقتها لمتطلبات التحقق.\n"
            "3. متابعة تنفيذ خطط التحسين (PDCA) وتوزيع المهام والمسؤوليات.\n"
            "التوصيات المقترحة: اعتماد جدول زمني أسبوعي لإغلاق الفجوات ورفع الأدلة المعتمدة."
        )

    elif task_type == "design_survey":
        advisory_parts.append(
            "مسودة استبانة رضا المستفيدين (مصممة وفق مقياس الدليل الإجرائي ص 15: نادراً / أحياناً / غالباً / دائماً):\n"
            f"المحور المقترح: {prompt_text or 'جودة البيئة التعليمية والتواصل مع الأسرة'}\n"
            "1. توفر المدرسة بيئة تعليمية آمنة ومحفزة للتعلم.\n"
            "2. ينوع المعلمون في استراتيجيات التدريس والتقويم بما يراعي الفروق الفردية.\n"
            "3. تتواصل المدرسة بفعالية مع أولياء الأمور وتقدم تغذية راجعة مستمرة.\n"
            "4. تلتزم المدرسة بقواعد الانضباط والسلوك الإيجابي.\n"
            "تذكير رسمي (ص 15): يجب الحفاظ على سرية الاستبانات، واستيفاء الحد الأدنى لحجم العينة (المتعلم 30%-50%، المعلم 50%-70%، الأسرة 10%-25% حسب عدد الفئة)."
        )

    elif task_type == "analyze_survey":
        advisory_parts.append("تحليل نتائج الاستبانات:")
        if survey_data_json:
            try:
                parsed = json.loads(survey_data_json)
                if isinstance(parsed, dict):
                    for k, v in parsed.items():
                        advisory_parts.append(f"- البند ({k}): النتيجة المدخلة = {v}")
            except Exception:
                advisory_parts.append(f"- ملخص البيانات المدخلة: {survey_data_json[:400]}")
        advisory_parts.append("- توصية استشارية: ربط البنود التي تقل نسبة الموافقة فيها عن 75% بخطط تحسين مباشرة وتحديد السبب الجذري.")

    elif task_type == "design_kpis":
        advisory_parts.append(
            "مؤشرات أداء مقترحة (KPIs) قابلة للقياس:\n"
            "1. نسبة اكتمال الشواهد المعتمدة لكل مؤشر = (عدد المؤشرات ذات الشواهد الكافية ÷ إجمالي المؤشرات المطبقة) × 100.\n"
            "2. معدل إغلاق خطط التحسين في موعدها = (الخطط المكتملة في الموعد ÷ إجمالي الخطط المستحقة) × 100.\n"
            "3. نسبة التحسن في متوسط نواتج التعلم عبر الفترات الدراسية.\n"
            "4. نسبة استيفاء عينات الملاحظة الصفية (لا تقل عن 15-17 نموذجاً حسب حالة الاستقلال - ص 17)."
        )

    elif task_type == "capa":
        advisory_parts.append(
            "مقترح الإجراءات التصحيحية والوقائية (CAPA):\n"
            f"- الحالة المستهدفة: {prompt_text or 'معالجة الفجوات المتكررة في الأدلة ونواتج التعلم'}\n"
            "- الإجراء التصحيحي الفوري: استكمال الشواهد الناقصة وتكليف مسؤول المؤشر بالتحقق خلال 14 يوماً.\n"
            "- الإجراء الوقائي طويل المدى: إدراج قائمة التحقق (Checklist) ضمن الروتين الشهري لمنسق الجودة لمنع تكرار الفجوة."
        )

    else:  # qa / self_eval_analysis
        advisory_parts.append(f"إجابة استشارية حول استفسارك: «{prompt_text}»")
        advisory_parts.append(
            f"بناءً على بيانات مؤسستك الحالية ({inst.name}): يبلغ متوسط مؤشر الجاهزية {avg_score}% "
            f"من أصل {len(evals)} مؤشراً مقيّماً، مع وجود {len(evidences)} شاهداً مرفوعاً و{len(plans)} خطط تحسين."
        )
        if outcomes:
            avg_lo = round(sum(o.average_score for o in outcomes) / len(outcomes), 1)
            advisory_parts.append(f"كما يبلغ متوسط التحصيل المسجل في وحدة نواتج التعلم {avg_lo}%.")
        advisory_parts.append("يوصى بالتركيز أولاً على المؤشرات الأقل من 75% وتوثيق أثر الإجراءات التصحيحية قبل جدولة المراجعة الخارجية.")

    full_response = (
        "【أولاً: المعلومة الرسمية الموثقة】\n"
        + official_text
        + "\n\n【ثانياً: التحليل والاقتراح الاستشاري (قابل للتعديل والاعتماد البشري)】\n"
        + "\n".join(advisory_parts)
        + "\n\n【ضوابط الحوكمة والاعتماد】\n"
        + AI_MANDATORY_DISCLAIMER
    )

    record = AIConsultation(
        institution_id=inst.id,
        user_id=user_id,
        task_type=task_type,
        prompt_text=prompt_text,
        official_citations_json=json.dumps(citations, ensure_ascii=False),
        advisory_response=full_response,
        human_review_status="بانتظار المراجعة البشرية",
    )
    db.add(record)
    db.commit()
    db.refresh(record)
    return record
