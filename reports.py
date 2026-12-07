"""مولد التقارير الاحترافية الـ 8 باللغة العربية (RTL) بصيغ PDF/Print وWord وExcel."""
from __future__ import annotations

import html
from datetime import datetime, timezone
from typing import Any

from sqlalchemy.orm import Session

from app.models import (
    AuditChecklistItem,
    AuditSession,
    Domain,
    Evidence,
    ImprovementPlan,
    Indicator,
    Institution,
    LearningOutcomeRecord,
    PerformanceLevel,
    SelfEvaluation,
    Standard,
    TeacherPerformance,
)

REPORT_TYPES = {
    "self_evaluation": "تقرير التقويم الذاتي",
    "gap_analysis": "تقرير تحليل الفجوات",
    "internal_audit": "تقرير المراجعة الداخلية",
    "evidence_inventory": "تقرير الشواهد والأدلة",
    "learning_outcomes": "تقرير نواتج التعلم",
    "improvement_plans": "تقرير خطط التحسين المستمر (PDCA)",
    "readiness": "تقرير جاهزية المؤسسة للاعتماد",
    "annual_quality": "التقرير السنوي الشامل للجودة",
}


def build_report_data(db: Session, inst: Institution, report_type: str) -> dict[str, Any]:
    """تجميع البيانات الفعلية من قاعدة البيانات للتقرير المطلوب."""
    if report_type not in REPORT_TYPES:
        report_type = "readiness"

    fw = inst.framework
    domains = db.query(Domain).filter(Domain.framework_id == fw.id).order_by(Domain.sort_order).all()
    evals = db.query(SelfEvaluation).filter(SelfEvaluation.institution_id == inst.id).all()
    eval_by_ind = {e.indicator_id: e for e in evals}
    evidences = db.query(Evidence).filter(Evidence.institution_id == inst.id).all()
    plans = db.query(ImprovementPlan).filter(ImprovementPlan.institution_id == inst.id).all()
    outcomes = db.query(LearningOutcomeRecord).filter(LearningOutcomeRecord.institution_id == inst.id).all()
    teachers = db.query(TeacherPerformance).filter(TeacherPerformance.institution_id == inst.id).all()
    audits = db.query(AuditSession).filter(AuditSession.institution_id == inst.id).all()
    levels = db.query(PerformanceLevel).filter(PerformanceLevel.framework_id == fw.id).all()

    applicable_evals = [
        e for d in domains for s in d.standards for ind in s.indicators
        if not (inst.institution_type == "حكومية" and ind.applies_to_school_types == "الأهلية والعالمية فقط")
        and (e := eval_by_ind.get(ind.id)) is not None
    ]
    avg_score = round(sum(e.achievement_score for e in applicable_evals) / len(applicable_evals), 1) if applicable_evals else 0.0
    level_label = "غير محدد"
    for lv in levels:
        if lv.min_percent <= avg_score <= lv.max_percent:
            level_label = lv.name
            break

    columns: list[str] = []
    rows: list[list[str]] = []
    summary_cards: list[dict[str, str]] = [
        {"label": "المؤسسة التعليمية", "value": inst.name},
        {"label": "تصنيف المدرسة", "value": f"{inst.institution_type} ({'49 مؤشراً' if inst.institution_type == 'حكومية' else '52 مؤشراً'})"},
        {"label": "متوسط الجاهزية المحسوب", "value": f"{avg_score}% ({level_label})"},
        {"label": "تاريخ الإصدار", "value": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")},
    ]

    if report_type in {"self_evaluation", "readiness", "annual_quality"}:
        columns = ["المجال", "المعيار", "رمز المؤشر", "نص المؤشر", "نسبة التحقق", "الحالة", "الأدلة الناقصة", "المصدر والصفحة"]
        for d in domains:
            for s in d.standards:
                for ind in s.indicators:
                    if inst.institution_type == "حكومية" and ind.applies_to_school_types == "الأهلية والعالمية فقط":
                        continue
                    ev_obj = eval_by_ind.get(ind.id)
                    sc = f"{ev_obj.achievement_score:.0f}%" if ev_obj else "غير مقيم"
                    st = ev_obj.achievement_status if ev_obj else "غير مقيم"
                    missing = (ev_obj.missing_evidence if ev_obj and ev_obj.missing_evidence else "لا توجد نواقص مسجلة")
                    src = f"{ind.source_document} (ص {ind.source_page or '-'})"
                    rows.append([d.name, s.name, ind.code, ind.text, sc, st, missing, src])

    elif report_type == "gap_analysis":
        columns = ["رمز المؤشر", "المجال", "نص المؤشر", "التحقق الحالي", "الفجوة عن 90%", "الأدلة الناقصة", "مقترح التحسين"]
        for d in domains:
            for s in d.standards:
                for ind in s.indicators:
                    if inst.institution_type == "حكومية" and ind.applies_to_school_types == "الأهلية والعالمية فقط":
                        continue
                    ev_obj = eval_by_ind.get(ind.id)
                    if not ev_obj or ev_obj.achievement_score < 90:
                        score_val = ev_obj.achievement_score if ev_obj else 0.0
                        gap_val = round(max(0.0, 90.0 - score_val), 1)
                        rows.append([
                            ind.code,
                            d.name,
                            ind.text,
                            f"{score_val:.0f}%",
                            f"{gap_val}%",
                            ev_obj.missing_evidence if ev_obj else "غير مقيم بعد",
                            ev_obj.improvement_suggestions if ev_obj else "إجراء التقييم الذاتي أولاً",
                        ])

    elif report_type == "internal_audit":
        columns = ["الجلسة", "رمز المؤشر", "قائمة التحقق", "كفاية الشواهد", "ملاحظات المراجع", "الإجراء التصحيحي", "حالة الإغلاق"]
        ind_map = {
            ind.id: ind
            for d in domains
            for s in d.standards
            for ind in s.indicators
        }
        for a in audits:
            for item in a.items:
                ind = ind_map.get(item.indicator_id)
                rows.append([
                    a.title,
                    ind.code if ind else "-",
                    "مستوفٍ" if item.checklist_passed else "غير مستوفٍ",
                    item.evidence_sufficiency,
                    item.auditor_notes or "-",
                    item.corrective_action or "-",
                    item.corrective_status,
                ])

    elif report_type == "evidence_inventory":
        columns = ["عنوان الشاهد", "التصنيف", "اسم الملف", "الحالة", "مستوى السرية", "تاريخ الانتهاء", "تاريخ الرفع"]
        for ev_item in evidences:
            rows.append([
                ev_item.title,
                ev_item.category,
                ev_item.file_name,
                ev_item.status,
                ev_item.access_level,
                ev_item.expires_at or "بدون انتهاء",
                ev_item.uploaded_at.strftime("%Y-%m-%d") if ev_item.uploaded_at else "-",
            ])

    elif report_type == "learning_outcomes":
        columns = ["المادة", "الصف", "الفصل", "الفترة", "نوع الاختبار", "عدد الطلاب", "المتوسط", "نسبة النجاح", "المتعثرون", "الخطة العلاجية/الإثرائية"]
        for o in outcomes:
            rows.append([
                o.subject_name,
                o.grade_level,
                o.classroom_name,
                o.term_name,
                o.exam_type,
                str(o.total_students),
                f"{o.average_score:.1f}%",
                f"{o.pass_rate:.1f}%",
                str(o.struggling_students_count),
                o.remedial_or_enrichment_plan or "-",
            ])

    elif report_type == "improvement_plans":
        columns = ["عنوان الخطة", "المشكلة", "مرحلة PDCA", "الأولوية", "المسؤول", "نسبة الإنجاز", "تاريخ الاستحقاق", "الحالة"]
        for p in plans:
            rows.append([
                p.title,
                p.problem_statement,
                p.pdca_stage,
                p.priority,
                p.responsible_person or "-",
                f"{p.execution_progress}%",
                p.due_date or "-",
                p.status,
            ])

    if report_type == "annual_quality":
        summary_cards.extend([
            {"label": "إجمالي الشواهد المرفوعة", "value": str(len(evidences))},
            {"label": "خطط التحسين (PDCA)", "value": str(len(plans))},
            {"label": "زيارات تقييم المعلمين", "value": str(len(teachers))},
        ])

    return {
        "report_type": report_type,
        "title": REPORT_TYPES[report_type],
        "institution_name": inst.name,
        "is_demo_institution": inst.is_demo,
        "summary_cards": summary_cards,
        "columns": columns,
        "rows": rows,
        "note": "تنويه: في حال كانت المؤسسة تجريبية، فإن الأرقام الظاهرة لأغراض العرض والاختبار فقط ولا تمثل اعتماداً رسمياً.",
    }


def render_report_html(report: dict[str, Any], for_word: bool = False) -> str:
    """توليد مستند HTML/Word باللغة العربية واتجاه RTL جاهز للطباعة أو الفتح في Word."""
    title = html.escape(report["title"])
    inst_name = html.escape(report["institution_name"])
    cards_html = "".join(
        f'<div class="card"><span>{html.escape(c["label"])}</span><strong>{html.escape(c["value"])}</strong></div>'
        for c in report["summary_cards"]
    )
    ths = "".join(f"<th>{html.escape(col)}</th>" for col in report["columns"])
    trs = ""
    for row in report["rows"]:
        tds = "".join(f"<td>{html.escape(str(cell))}</td>" for cell in row)
        trs += f"<tr>{tds}</tr>"
    if not trs:
        trs = f'<tr><td colspan="{max(1, len(report["columns"]))}" style="text-align:center;">لا توجد بيانات مسجلة لهذا التقرير حالياً</td></tr>'

    xmlns = 'xmlns:o="urn:schemas-microsoft-com:office:office" xmlns:w="urn:schemas-microsoft-com:office:word" xmlns="http://www.w3.org/TR/REC-html40"' if for_word else ""
    print_btn = "" if for_word else '<div class="no-print" style="margin-bottom:16px;"><button onclick="window.print()" style="background:#0F2A4A;color:#fff;border:none;padding:10px 20px;border-radius:8px;cursor:pointer;font-family:inherit;">طباعة / حفظ كملف PDF</button></div>'

    return f"""<!DOCTYPE html>
<html lang="ar" dir="rtl" {xmlns}>
<head>
<meta charset="UTF-8">
<title>{title} - {inst_name}</title>
<style>
  body {{ font-family: 'Segoe UI', Tahoma, Arial, sans-serif; direction: rtl; color: #1E293B; margin: 24px; background: #fff; }}
  .header {{ border-bottom: 3px solid #0F2A4A; padding-bottom: 12px; margin-bottom: 18px; display: flex; justify-content: space-between; align-items: center; }}
  .header h1 {{ margin: 0; color: #0F2A4A; font-size: 22px; }}
  .subtitle {{ color: #108A65; font-weight: bold; font-size: 13px; }}
  .cards {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(180px, 1fr)); gap: 10px; margin-bottom: 18px; }}
  .card {{ background: #F8FAFC; border: 1px solid #E2E8F0; border-right: 4px solid #108A65; padding: 10px 12px; border-radius: 6px; }}
  .card span {{ display: block; font-size: 12px; color: #64748B; }}
  .card strong {{ display: block; font-size: 14px; color: #0F2A4A; margin-top: 4px; }}
  table {{ width: 100%; border-collapse: collapse; font-size: 12px; margin-top: 10px; }}
  th {{ background: #0F2A4A; color: #fff; padding: 8px; border: 1px solid #CBD5E1; text-align: right; }}
  td {{ padding: 7px 8px; border: 1px solid #CBD5E1; vertical-align: top; }}
  tr:nth-child(even) td {{ background: #F8FAFC; }}
  .note {{ margin-top: 16px; padding: 10px; background: #FEF3C7; border: 1px solid #F59E0B; border-radius: 6px; font-size: 12px; color: #92400E; }}
  @media print {{ .no-print {{ display: none; }} body {{ margin: 10mm; }} }}
</style>
</head>
<body>
  {print_btn}
  <div class="header">
    <div>
      <div class="subtitle">منصة جودة واعتماد – نحو تعليم متميز.. وجودة مستدامة</div>
      <h1>{title}</h1>
    </div>
    <div style="text-align:left;font-size:12px;color:#475569;">{inst_name}</div>
  </div>
  <div class="cards">{cards_html}</div>
  <table>
    <thead><tr>{ths}</tr></thead>
    <tbody>{trs}</tbody>
  </table>
  <div class="note">{html.escape(report["note"])}</div>
</body>
</html>"""


def render_report_excel_xml(report: dict[str, Any]) -> str:
    """توليد ملف Excel SpreadsheetML متوافق مع Microsoft Excel باتجاه RTL ودعم كامل للعربية."""
    header_cells = "".join(
        f'<Cell ss:StyleID="Header"><Data ss:Type="String">{html.escape(str(c))}</Data></Cell>'
        for c in report["columns"]
    )
    rows_xml = [f"<Row>{header_cells}</Row>"]
    for row in report["rows"]:
        cells = "".join(
            f'<Cell><Data ss:Type="String">{html.escape(str(cell))}</Data></Cell>'
            for cell in row
        )
        rows_xml.append(f"<Row>{cells}</Row>")

    sheet_name = html.escape(report["title"][:28])
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<?mso-application progid="Excel.Sheet"?>
<Workbook xmlns="urn:schemas-microsoft-com:office:spreadsheet"
 xmlns:ss="urn:schemas-microsoft-com:office:spreadsheet">
 <Styles>
  <Style ss:ID="Default" ss:Name="Normal">
   <Alignment ss:Horizontal="Right" ss:Vertical="Center" ss:ReadingOrder="RightToLeft" ss:WrapText="1"/>
   <Font ss:FontName="Tahoma" ss:Size="10"/>
  </Style>
  <Style ss:ID="Header">
   <Alignment ss:Horizontal="Right" ss:Vertical="Center" ss:ReadingOrder="RightToLeft" ss:WrapText="1"/>
   <Font ss:FontName="Tahoma" ss:Size="10" ss:Bold="1" ss:Color="#FFFFFF"/>
   <Interior ss:Color="#0F2A4A" ss:Pattern="Solid"/>
  </Style>
 </Styles>
 <Worksheet ss:Name="{sheet_name}">
  <WorksheetOptions xmlns="urn:schemas-microsoft-com:office:excel">
   <DisplayRightToLeft/>
  </WorksheetOptions>
  <Table>
   {''.join(rows_xml)}
  </Table>
 </Worksheet>
</Workbook>"""
