"""Report data assembly and PDF rendering for a single run analysis."""

from datetime import datetime, timezone
from io import BytesIO
import os
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.cidfonts import UnicodeCIDFont
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (
    KeepTogether,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

from rail_vehicle.presentation import SYNTHETIC_BADGE, is_synthetic
from rail_vehicle.timestamp_utils import format_evidence_timestamp, parse_iso_timestamp
from reportlab.graphics.shapes import Drawing, String
from reportlab.graphics.charts.lineplots import LinePlot
from reportlab.lib.colors import HexColor

from rail_vehicle.ai.provider import input_fingerprint
from rail_vehicle.ai.schemas import AIContractError, has_unverified_claim_scopes, validate_output
from rail_vehicle.anomaly import EVENT_DURATION_NOTE, EVENT_MERGE_NOTE
from rail_vehicle.calibration_check import REFERENCE_STATUS, UNCERTAINTY_STATUS
from rail_vehicle.data_quality import analyze_sampling_times, review_sampling_timestamps
from rail_vehicle.engineering_intake import CONFIG_LABELS
from rail_vehicle.review_labels import threshold_event_label


REPORT_TITLE = "轨道车辆运行与动力学分析报告"
MAX_CHART_POINTS = 1200
AI_SAFETY_NOTE = (
    "AI 生成内容仅基于当前统计分析结果，用于辅助解释，不构成故障、事故、安全或法规结论。"
)


def _validated_ai_section(
    ai_context: dict[str, Any] | None,
    ai_result: dict[str, Any] | None,
    expected_type: str,
    expected_selection_fingerprint: str | None,
) -> dict[str, Any] | None:
    """Return a PDF-safe allowlist only when context, result, and selection match."""
    if not isinstance(ai_context, dict) or not isinstance(ai_result, dict):
        return None
    if ai_context.get("analysis_type") != expected_type:
        return None
    if ai_result.get("status") != "available" or ai_result.get("numerical_validation") == "unverified":
        return None
    scope_validation = ai_result.get("scope_validation")
    if scope_validation not in (None, "verified", "legacy_unverified"):
        return None
    if expected_selection_fingerprint is not None and ai_result.get("selection_fingerprint") != expected_selection_fingerprint:
        return None
    try:
        current_fingerprint = input_fingerprint(ai_context)
        if ai_result.get("input_fingerprint") != current_fingerprint:
            return None
        output = validate_output(
            ai_result.get("analysis"),
            ai_context,
            allow_legacy_scope=scope_validation in (None, "legacy_unverified"),
        )
    except (AIContractError, TypeError, ValueError):
        return None

    # Allowlist display metadata. In particular, never forward arbitrary
    # provider fields such as api_key into the report payload or PDF.
    metadata = ai_result.get("ai_metadata")
    metadata = metadata if isinstance(metadata, dict) else {}
    return {
        "analysis_type": expected_type,
        "input_fingerprint": current_fingerprint,
        "analysis": output,
        "provider": str(metadata.get("provider") or "未记录"),
        "model": str(metadata.get("model") or "未记录"),
        "generated_at": str(metadata.get("generated_at") or "未记录"),
        "status": "success",
        "scope_validation": (
            "unverified" if has_unverified_claim_scopes(output) else "verified"
        ),
    }


def _append_ai_section(
    story: list[Any],
    ai_section: dict[str, Any] | None,
    heading_style: ParagraphStyle,
    body_style: ParagraphStyle,
    small_style: ParagraphStyle,
    header_style: ParagraphStyle,
    content_width: float,
    section_number: str,
) -> None:
    story.append(_paragraph(f"{section_number}、AI 辅助解读", heading_style))
    if ai_section is None:
        story.append(_paragraph("AI 辅助解读未生成，本报告仍包含完整的统计分析与阈值超限复核结果。", body_style))
        return

    story.append(_paragraph(AI_SAFETY_NOTE, small_style))
    if ai_section.get("scope_validation") == "unverified":
        story.append(_paragraph(
            "旧格式兼容：证据范围未验证（类别、轴向和批次范围未核对）。",
            body_style,
        ))
    story.append(
        _table(
            [
                ["AI Provider", "AI Model", "AI 生成时间", "AI 分析状态"],
                [ai_section["provider"], ai_section["model"], format_evidence_timestamp(ai_section["generated_at"]), ai_section["status"]],
            ],
            [content_width * 0.18, content_width * 0.22, content_width * 0.40, content_width * 0.20],
            small_style,
            header_style,
        )
    )
    analysis = ai_section["analysis"]

    def append_claim(label: str, text: str, evidence_ids: list[str], qualifier: str | None = None) -> None:
        story.append(_paragraph(label, body_style))
        if qualifier:
            text = f"{text}（{qualifier}）"
        story.append(KeepTogether([
            _paragraph(text, body_style),
            _paragraph("证据：" + " · ".join(evidence_ids), small_style),
        ]))

    append_claim("核心结论", analysis["summary"]["text"], analysis["summary"]["evidence_ids"])
    story.append(_paragraph("主要观察", body_style))
    if analysis["observations"]:
        for observation in analysis["observations"]:
            append_claim("•", observation["text"], observation["evidence_ids"])
    else:
        story.append(_paragraph("暂无主要观察。", small_style))

    story.append(_paragraph("可能原因", body_style))
    if analysis["possible_causes"]:
        for cause in analysis["possible_causes"]:
            append_claim("•", cause["text"], cause["evidence_ids"], "待核实的假设")
    else:
        story.append(_paragraph("暂无可能原因假设。", small_style))

    story.append(_paragraph("建议进一步检查", body_style))
    if analysis["further_checks"]:
        for check in analysis["further_checks"]:
            append_claim(
                "•",
                f"建议：{check['action']}；依据：{check['reason']}",
                check["evidence_ids"],
            )
    else:
        story.append(_paragraph("暂无进一步检查建议。", small_style))

    story.append(_paragraph("局限性", body_style))
    if analysis["limitations"]:
        for limitation in analysis["limitations"]:
            append_claim("•", limitation["text"], limitation["evidence_ids"])
    else:
        story.append(_paragraph("暂无补充局限性说明。", small_style))


def _comparison_chart_drawing(
    batches: list[dict[str, Any]], field: str, y_label: str, font_name: str
) -> Drawing:
    palette = [HexColor("#1779A8"), HexColor("#D45B38"), HexColor("#438A5E"), HexColor("#8B64A5"), HexColor("#C48B20")]
    drawing = Drawing(170 * mm, 72 * mm)
    plot = LinePlot()
    plot.x = 39
    plot.y = 22
    plot.width = 425
    plot.height = 154
    maximum_time = max(
        (
            point["relative_time_seconds"]
            for batch in batches
            for point in batch["series"]
        ),
        default=0,
    )
    plot.data = [
        [
            (
                batch["series"][index]["relative_time_seconds"],
                float(batch["series"][index][field]),
            )
            for index in _sampled_indices(len(batch["series"]))
        ]
        for batch in batches
    ]
    plot.lines[0].strokeColor = palette[0]
    for index in range(1, len(batches)):
        plot.lines[index].strokeColor = palette[index % len(palette)]
    plot.xValueAxis.valueMin = 0
    plot.xValueAxis.valueMax = maximum_time or 1
    plot.xValueAxis.labelTextFormat = "%.1f"
    plot.yValueAxis.labelTextFormat = "%.4g"
    for axis in (plot.xValueAxis, plot.yValueAxis):
        axis.labels.fontName = font_name
        axis.labels.fontSize = 7
        axis.strokeColor = colors.HexColor("#718096")
        axis.gridStrokeColor = colors.HexColor("#DCE4EB")
        axis.gridStrokeWidth = 0.4
    drawing.add(plot)
    drawing.add(String(251, 1, "相对运行时间（秒）", textAnchor="middle", fontName=font_name, fontSize=8))
    drawing.add(String(5, 100, y_label, textAnchor="middle", angle=90, fontName=font_name, fontSize=8))
    for index, batch in enumerate(batches):
        drawing.add(String(480, 163 - index * 12, batch["batch_ref"], fontName=font_name, fontSize=7, fillColor=palette[index % len(palette)]))
    return drawing


def _timestamp_text(value: Any) -> str:
    if isinstance(value, datetime):
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        pattern = "%Y-%m-%d %H:%M:%S.%f UTC" if value.microsecond else "%Y-%m-%d %H:%M:%S UTC"
        return value.astimezone(timezone.utc).strftime(pattern)
    return str(value)


def build_analysis_report_data(
    vehicle: dict[str, Any],
    batch: dict[str, Any],
    analysis: dict[str, Any],
    anomalies: dict[str, Any],
    selected_start: datetime,
    selected_end: datetime,
    generated_at: datetime | None = None,
    ai_context: dict[str, Any] | None = None,
    ai_result: dict[str, Any] | None = None,
    ai_selection_fingerprint: str | None = None,
    sampling_expected_interval_seconds: float | None = None,
    sampling_gap_multiplier: float = 3.0,
    replay_rows: tuple[int, int] | list[int] | None = None,
    report_comparison: dict[str, Any] | None = None,
    calibration_reference: dict[str, Any] | None = None,
    provenance: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Assemble a stable report payload from the current filtered analysis."""
    samples = analysis["samples"]
    if not samples:
        raise ValueError("没有筛选后的运行数据，无法生成分析报告。")
    if replay_rows is not None:
        from rail_vehicle.replay_evidence import valid_row_span

        if not valid_row_span(replay_rows, len(samples)):
            raise ValueError("回放窗口的样本行与报告统计数量不一致。")
    if generated_at is None:
        generated_at = datetime.now().astimezone()

    return {
        "title": REPORT_TITLE,
        "generated_at": _timestamp_text(generated_at),
        "vehicle": {
            "vehicle_code": vehicle["vehicle_code"],
            "vehicle_type": vehicle["vehicle_type"],
            "vehicle_length_m": vehicle.get("vehicle_length_m"),
            "mass_kg": vehicle.get("mass_kg"),
            "axle_count": vehicle.get("axle_count"),
            "bogie_count": vehicle.get("bogie_count"),
            "max_speed_kmh": vehicle.get("max_speed_kmh"),
        },
        "batch": {
            "id": batch["id"],
            "file_name": batch["file_name"],
            "imported_at": batch.get("imported_at", ""),
        },
        "filter_range": {
            "start": _timestamp_text(selected_start),
            "end": _timestamp_text(selected_end),
        },
        "data_range": {
            "start": str(samples[0]["timestamp"]),
            "end": str(samples[-1]["timestamp"]),
        },
        "sample_count": analysis["sample_count"],
        **({"replay_rows": tuple(replay_rows)} if replay_rows is not None else {}),
        **({"report_comparison": report_comparison} if report_comparison is not None else {}),
        **({"calibration_reference": calibration_reference} if calibration_reference is not None else {}),
        **({"provenance": provenance} if provenance is not None else {}),
        "speed": dict(analysis["speed"]),
        "lateral_accel": dict(analysis["lateral_accel"]),
        "vertical_accel": dict(analysis["vertical_accel"]),
        "threshold": dict(analysis["threshold"]),
        "sampling_summary": analyze_sampling_times(samples),
        "sampling_quality": review_sampling_timestamps(
            (sample["timestamp"] for sample in samples),
            expected_interval_seconds=sampling_expected_interval_seconds,
            gap_multiplier=sampling_gap_multiplier,
        ),
        "anomaly_events": [dict(event) for event in anomalies["events"]],
        "samples": [dict(sample) for sample in samples],
        "ai_section": _validated_ai_section(
            ai_context, ai_result, "single_batch", ai_selection_fingerprint
        ),
    }


def build_batch_comparison_report_data(
    comparisons: list[dict[str, Any]],
    ai_context: dict[str, Any] | None = None,
    ai_result: dict[str, Any] | None = None,
    ai_selection_fingerprint: str | None = None,
    generated_at: datetime | None = None,
) -> dict[str, Any]:
    """Assemble a separate comparison report without changing the single-run PDF."""
    if len(comparisons) < 2:
        raise ValueError("批次对比报告至少需要两个批次。")
    if generated_at is None:
        generated_at = datetime.now().astimezone()
    metric_keys = (
        "sample_count", "mean_speed_kmh", "maximum_speed_kmh",
        "lateral_accel_rms", "vertical_accel_rms",
        "lateral_accel_peak_absolute", "vertical_accel_peak_absolute",
    )
    batches = []
    for index, comparison in enumerate(comparisons, start=1):
        batches.append({
            "batch_ref": f"B{index}",
            "label": str(comparison.get("label") or f"批次 {index}"),
            **{key: comparison[key] for key in metric_keys},
            "sampling_summary": dict(comparison.get("sampling_summary") or {}),
            "series": [dict(point) for point in comparison["series"]],
        })
    return {
        "title": "轨道车辆运行与动力学批次对比报告",
        "generated_at": _timestamp_text(generated_at),
        "batches": batches,
        "ai_section": _validated_ai_section(
            ai_context, ai_result, "batch_comparison", ai_selection_fingerprint
        ),
    }


def _font_names() -> tuple[str, str]:
    """Register an installed Chinese font, embedding it in generated PDFs."""
    regular_name = "RailVehicleChinese"
    bold_name = "RailVehicleChineseBold"
    registered = set(pdfmetrics.getRegisteredFontNames())
    if regular_name in registered:
        return regular_name, bold_name if bold_name in registered else regular_name

    windows_fonts = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
    regular_candidates = (
        (windows_fonts / "simhei.ttf", 0),
        (windows_fonts / "msyh.ttc", 0),
        (windows_fonts / "simsun.ttc", 0),
    )
    bold_candidates = (
        (windows_fonts / "msyhbd.ttc", 0),
        (windows_fonts / "simsunb.ttc", 0),
    )

    def register_first(name: str, candidates: tuple[tuple[Path, int], ...]) -> bool:
        for path, subfont_index in candidates:
            if not path.is_file():
                continue
            try:
                pdfmetrics.registerFont(
                    TTFont(name, str(path), subfontIndex=subfont_index)
                )
                return True
            except Exception:
                continue
        return False

    if not register_first(regular_name, regular_candidates):
        # ReportLab ships this CJK CID font; readers provide the matching glyphs.
        pdfmetrics.registerFont(UnicodeCIDFont("STSong-Light"))
        regular_name = "STSong-Light"
    if not register_first(bold_name, bold_candidates):
        bold_name = regular_name
    return regular_name, bold_name


def _paragraph(text: Any, style: ParagraphStyle) -> Paragraph:
    return Paragraph(escape(str(text)).replace("\n", "<br/>"), style)


def _table(
    rows: list[list[Any]], widths: list[float], body_style: ParagraphStyle,
    header_style: ParagraphStyle,
) -> Table:
    cells = [
        [_paragraph(cell, header_style if row_index == 0 else body_style) for cell in row]
        for row_index, row in enumerate(rows)
    ]
    table = Table(cells, colWidths=widths, repeatRows=1, hAlign="LEFT")
    table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#17324D")),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#F2F6FA")]),
                ("GRID", (0, 0), (-1, -1), 0.35, colors.HexColor("#B9C7D3")),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("LEFTPADDING", (0, 0), (-1, -1), 5),
                ("RIGHTPADDING", (0, 0), (-1, -1), 5),
                ("TOPPADDING", (0, 0), (-1, -1), 5),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
            ]
        )
    )
    return table


def _sample_time_seconds(samples: list[dict[str, Any]]) -> list[float]:
    def parse(value: str) -> datetime:
        parsed = parse_iso_timestamp(value)
        if parsed.tzinfo is None:
            return parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc)

    first = parse(samples[0]["timestamp"])
    return [(parse(sample["timestamp"]) - first).total_seconds() for sample in samples]


def _chart_drawing(
    samples: list[dict[str, Any]],
    field: str,
    y_label: str,
    color_list: list[Any],
    font_name: str,
) -> Drawing:
    indices = _sampled_indices(len(samples))
    relative_seconds = _sample_time_seconds(samples)
    chart_points = [
        (relative_seconds[index], float(samples[index][field])) for index in indices
    ]

    drawing = Drawing(170 * mm, 72 * mm)
    plot = LinePlot()
    plot.x = 39
    plot.y = 22
    plot.width = 425
    plot.height = 154
    plot.data = [chart_points]
    plot.lines[0].strokeColor = color_list[0]
    plot.lines[0].strokeWidth = 1.5
    plot.xValueAxis.valueMin = 0
    plot.xValueAxis.valueMax = max(relative_seconds) or 1
    plot.xValueAxis.labelTextFormat = "%.1f"
    plot.yValueAxis.labelTextFormat = "%.4g"
    for axis in (plot.xValueAxis, plot.yValueAxis):
        axis.labels.fontName = font_name
        axis.labels.fontSize = 7
        axis.strokeColor = colors.HexColor("#718096")
        axis.gridStrokeColor = colors.HexColor("#DCE4EB")
        axis.gridStrokeWidth = 0.4
    drawing.add(plot)
    drawing.add(
        String(
            251,
            1,
            "相对运行时间（秒）",
            textAnchor="middle",
            fontName=font_name,
            fontSize=8,
        )
    )
    drawing.add(
        String(
            5,
            100,
            y_label,
            textAnchor="middle",
            angle=90,
            fontName=font_name,
            fontSize=8,
        )
    )
    return drawing


def _sampled_indices(point_count: int) -> list[int]:
    """Return evenly spaced chart indices while preserving both endpoints."""
    if point_count <= MAX_CHART_POINTS:
        return list(range(point_count))
    return [
        round(index * (point_count - 1) / (MAX_CHART_POINTS - 1))
        for index in range(MAX_CHART_POINTS)
    ]


def generate_analysis_report_pdf(report: dict[str, Any]) -> bytes:
    """Render a complete single-batch report PDF into memory."""
    try:
        regular_font, bold_font = _font_names()
        stream = BytesIO()
        page_width, _ = A4
        document = SimpleDocTemplate(
            stream,
            pagesize=A4,
            leftMargin=18 * mm,
            rightMargin=18 * mm,
            topMargin=19 * mm,
            bottomMargin=19 * mm,
            title=report.get("title", REPORT_TITLE),
            author="RailVehicle-Lab",
        )
        stylesheet = getSampleStyleSheet()
        title_style = ParagraphStyle(
            "RailTitle", parent=stylesheet["Title"], fontName=bold_font,
            fontSize=20, leading=28, textColor=colors.HexColor("#17324D"),
            alignment=TA_CENTER, spaceAfter=8 * mm,
        )
        heading_style = ParagraphStyle(
            "RailHeading", parent=stylesheet["Heading2"], fontName=bold_font,
            fontSize=13, leading=18, textColor=colors.HexColor("#1F5A82"),
            spaceBefore=4 * mm, spaceAfter=2.5 * mm, keepWithNext=True,
        )
        body_style = ParagraphStyle(
            "RailBody", parent=stylesheet["BodyText"], fontName=regular_font,
            fontSize=8.5, leading=12, textColor=colors.HexColor("#273746"),
        )
        small_style = ParagraphStyle(
            "RailSmall", parent=body_style, fontSize=7.2, leading=9,
        )
        header_style = ParagraphStyle(
            "RailTableHeader", parent=body_style, fontName=bold_font,
            fontSize=7.7, leading=10, textColor=colors.white,
        )
        label_style = ParagraphStyle(
            "RailLabel", parent=body_style, fontName=bold_font,
        )
        content_width = page_width - document.leftMargin - document.rightMargin
        story: list[Any] = [
            _paragraph(report.get("title", REPORT_TITLE), title_style),
            _paragraph(f"报告生成时间：{format_evidence_timestamp(report['generated_at'])}", body_style),
            Spacer(1, 4 * mm),
        ]

        provenance_source = (report.get("provenance") or {}).get("source")
        if is_synthetic(provenance_source) or (report.get("report_comparison") or {}).get("fictional"):
            story.insert(1, _paragraph(SYNTHETIC_BADGE, label_style))
        vehicle = {key: "待完善" if value is None else value
                   for key, value in report["vehicle"].items()}
        batch = report["batch"]
        story.append(_paragraph("一、车辆与分析信息", heading_style))
        story.append(
            _table(
                [
                    ["项目", "内容", "项目", "内容"],
                    ["车辆编号", vehicle["vehicle_code"], "车辆型号", vehicle["vehicle_type"]],
                    ["车辆长度（m）", vehicle.get("vehicle_length_m", "未记录"), "车辆质量（kg）", vehicle.get("mass_kg", "未记录")],
                    ["轴数", vehicle.get("axle_count", "未记录"), "转向架数量", vehicle.get("bogie_count", "未记录")],
                    ["最高运行速度（km/h）", vehicle.get("max_speed_kmh", "未记录"), "分析批次", f"{batch['file_name']}（#{batch['id']}）"],
                    ["筛选开始时间", format_evidence_timestamp(report["filter_range"]["start"], preserve_fraction=True),
                     "筛选结束时间", format_evidence_timestamp(report["filter_range"]["end"], preserve_fraction=True)],
                    ["实际数据开始时间", format_evidence_timestamp(report["data_range"]["start"], preserve_fraction=True),
                     "实际数据结束时间", format_evidence_timestamp(report["data_range"]["end"], preserve_fraction=True)],
                    ["数据量（行）", report["sample_count"], "批次导入时间", format_evidence_timestamp(batch.get("imported_at"))],
                ],
                [content_width * 0.18, content_width * 0.32, content_width * 0.18, content_width * 0.32],
                small_style, header_style,
            )
        )

        if provenance := report.get("provenance"):
            story.append(_paragraph(f"数据来源 {provenance['source']}。独立实测验收待完成。", body_style))
            if provenance["source_record"]:
                story.append(_paragraph(f"采集记录 {provenance['source_record']}。", small_style))
            story.append(_paragraph(f"源 CSV SHA-256　{provenance['source_sha256'] or '缺少摘要'}", small_style))
            if intake := provenance["intake"]:
                declared, quality = intake["manifest"], intake["quality"]
                story.append(_paragraph(f"接入声明 {declared['sample_rate_hz']:g} Hz · 时基 {declared['time_basis']}。"
                                        f"全文件筛查记录 {quality['duplicate_timestamp_rows']} 行重复时刻、"
                                        f"{quality['short_interval_count']} 处短间隔及 {quality['long_gap_count']} 处长间隔。"
                                        "时钟漂移证据不足。", small_style))
            evidence_labels = {**CONFIG_LABELS, "verified": "轴向已登记核验", "unverified": "待核验", "unknown": "核验未知"}
            configurations = [
                f"{row['channel']} · {'v'+str(row['version']) if row['version'] else '无版本'} · {evidence_labels[row['status']]}"
                for row in provenance["configurations"]
            ]
            story.append(_paragraph("测点配置证据 · " + " / ".join(configurations), small_style))
            story.append(_paragraph("本报告覆盖数据质量与软件分析。工程精度、运行安全和标准符合性须独立验收。", small_style))

        if replay_rows := report.get("replay_rows"):
            first, last = replay_rows
            story.append(_paragraph(f"三维回放窗口：按批次时间排序的第 {first:,}–{last:,} 行观测。", body_style))

        story.append(_paragraph("二、运行速度统计", heading_style))
        speed = report["speed"]
        story.append(
            _table(
                [
                    ["指标", "结果"],
                    ["平均速度（km/h）", f"{speed['mean']:.4f}"],
                    ["最大速度（km/h）", f"{speed['maximum']:.4f}"],
                ],
                [content_width * 0.5, content_width * 0.5],
                body_style, header_style,
            )
        )

        story.append(_paragraph("三、加速度统计", heading_style))
        acceleration_rows = [["统计指标", "横向加速度（m/s^2）", "垂向加速度（m/s^2）"]]
        for key, label in (
            ("minimum", "最小值"),
            ("maximum", "最大值"),
            ("mean", "平均值"),
            ("rms", "RMS"),
            ("peak_absolute", "绝对峰值"),
        ):
            acceleration_rows.append(
                [
                    label,
                    f"{report['lateral_accel'][key]:.6f}",
                    f"{report['vertical_accel'][key]:.6f}",
                ]
            )
        story.append(
            _table(
                acceleration_rows,
                [content_width * 0.30, content_width * 0.35, content_width * 0.35],
                body_style, header_style,
            )
        )

        threshold = report["threshold"]
        story.append(_paragraph("四、阈值超限复核与超阈区段", heading_style))
        story.append(
            _paragraph(
                f"加速度绝对值阈值：|a| > {threshold['value']:.4f} m/s^2。",
                body_style,
            )
        )
        story.append(
            _table(
                [
                    ["统计范围", "超阈值样本数（行）", "样本占比"],
                    ["横向加速度", threshold["lateral"]["count"], f"{threshold['lateral']['percentage']:.2f}%"],
                    ["垂向加速度", threshold["vertical"]["count"], f"{threshold['vertical']['percentage']:.2f}%"],
                    ["任一方向（去重）", threshold["either"]["count"], f"{threshold['either']['percentage']:.2f}%"],
                ],
                [content_width * 0.48, content_width * 0.27, content_width * 0.25],
                body_style, header_style,
            )
        )
        events = report["anomaly_events"]
        story.append(Spacer(1, 2 * mm))
        channel_count = threshold["lateral"]["count"] + threshold["vertical"]["count"]
        story.append(_paragraph(f"超阈区段 {len(events)} 段（按方向） · 通道超阈 {channel_count} 次 · "
                                f"超阈值观测 {threshold['either']['count']} 行（按行去重）。", body_style))
        event_rows = [["区段类型", "开始时间", "结束时间", "首末间隔（秒）", "绝对峰值\n（m/s²）", "样本数（行）"]]
        for event in events:
            event_rows.append(
                [
                    threshold_event_label(event), format_evidence_timestamp(event["start_timestamp"], preserve_fraction=True),
                    format_evidence_timestamp(event["end_timestamp"], preserve_fraction=True),
                    f"{event['duration_seconds']:.3f}",
                    f"{event['maximum_absolute_value']:.4f}", event["sample_count"],
                ]
            )
        if not events:
            event_rows.append(["无超阈区段", "-", "-", "-", "-", "0"])
        story.append(
            _table(
                event_rows,
                [content_width * ratio for ratio in (0.16, 0.245, 0.245, 0.13, 0.135, 0.085)],
                small_style, header_style,
            )
        )
        story.append(_paragraph(EVENT_MERGE_NOTE, small_style))
        story.append(_paragraph(EVENT_DURATION_NOTE, small_style))
        story.append(
            Spacer(1, 2 * mm)
        )
        story.append(
            _paragraph(
                "本报告为运行数据的基础动力学统计分析及阈值超限复核结果，不构成法规合规、安全结论或车辆故障诊断。",
                small_style,
            )
        )

        comparison = report.get("report_comparison")
        if comparison is not None:
            anomaly, reference = comparison["current"], comparison["reference"]
            story.append(_paragraph("三维对照复核（观测记录）", heading_style))
            limit = comparison["speed_tolerance"]
            speed_filter = "不限速度差" if limit is None else f"速度差上限 {limit:g} km/h"
            source = "内置虚构演示（非实际测量）" if comparison["fictional"] else "历史运行批次"
            story.append(_paragraph(
                f"{source} · 加速度绝对值阈值 {comparison['threshold']:g} m/s^2 · {speed_filter} · "
                f"两行记录的速度差 {abs(anomaly['speed_kmh'] - reference['speed_kmh']):.3f} km/h。", body_style,
            ))
            rows = [["角色", "批次行", "观测时间", "速度 km/h", "横向 m/s²", "垂向 m/s²"]]
            for label, sample in (("超阈观测", anomaly), ("未超阈值参照", reference)):
                rows.append([label, sample["row"], format_evidence_timestamp(sample["timestamp"]), f"{sample['speed_kmh']:.3f}",
                             f"{sample['lateral_accel']:.4f}", f"{sample['vertical_accel']:.4f}"])
            story.append(_table(rows, [content_width * ratio for ratio in (.18, .08, .26, .16, .16, .16)],
                                small_style, header_style))
            story.append(_paragraph(
                "只附已核对的两行观测。三维姿态是示意；参照未超阈值或速度相近，不能证明车辆安全或运行工况相同。",
                small_style,
            ))

        calibration = report.get("calibration_reference")
        if calibration:
            binding = calibration["configuration"]
            metadata = binding["metadata"]
            metrics, limits = calibration["metrics"], calibration["limits"]
            uncertainty = calibration.get("reference_uncertainty")
            uncertainty_lines = []
            if uncertainty:
                clauses = []
                for axis, label, unit, field in (
                    ("acceleration", "加速度", "m/s^2", "acceleration_expanded_m_s2"),
                    ("time", "时间", "ms", "time_expanded_ms"),
                ):
                    u = uncertainty[field]
                    value = f" U={u:g} {unit}" if u is not None else ""
                    clauses.append(f"{label}{value} · {UNCERTAINTY_STATUS[uncertainty[axis+'_status']]}")
                uncertainty_lines.extend([
                    _paragraph("参考侧不确定度筛查 · " + " / ".join(clauses), small_style),
                    _paragraph(f"依据 {uncertainty['record'] or '未登记'}。筛查限由试验方案给定，"
                               "此处仅计参考侧扩展不确定度。", small_style),
                ])
            source = "虚构教学示意" if metadata["origin"] == "illustration" else "现场登记配置"
            story.append(KeepTogether([
                _paragraph("独立参考标定复核", heading_style),
                _paragraph(f"{source} · {calibration['channel']} · {binding['serial']} v{binding['version']} · "
                           f"{REFERENCE_STATUS[calibration['status']]}。", body_style),
                _paragraph(f"参考记录 {calibration['reference_record']} · {metrics['pair_count']} 个配对点 · "
                           f"模型测量轴 {calibration['registration']['direction']} · "
                           f"增益 {metadata['gain']:g} · 偏置 {metadata['bias']:g} m/s^2 · "
                           f"时基 {metadata['time_basis']} · 时差补偿 {metadata.get('clock_offset_s', 0):g} s。", small_style),
                _paragraph(f"最大加速度偏差 {metrics['max_acceleration_error_m_s2']:.6g} m/s^2，"
                           f"设定限值 {limits['max_acceleration_error_m_s2']:g} m/s^2。"
                           f"最大时间偏差 {metrics['max_time_error_ms']:.6g} ms，"
                           f"设定限值 {limits['max_time_error_ms']:g} ms。", small_style),
                _paragraph(f"源 CSV SHA-256　{calibration['source_sha256']}", small_style),
                _paragraph(f"参考 CSV SHA-256　{calibration['reference_sha256']}", small_style),
                *uncertainty_lines,
                _paragraph("运行统计与超阈定位沿用源 CSV 读数和原时间。复核使用登记的轴向、增益、偏置与时基，"
                           "结论仅覆盖配对点及设定阈值。逐点原始行号、读数和时差见复核 JSON。", small_style),
            ]))

        sampling = report["sampling_summary"]
        def interval_text(key: str) -> str:
            value = sampling[key]
            return f"{value:.3f}" if value is not None else "—"

        story.append(_paragraph("五、采样时间概览与数据质量检查", heading_style))
        story.append(
            _table(
                [
                    ["采样时间指标", "结果"],
                    ["重复时间戳记录", sampling["duplicate_timestamp_rows"]],
                    ["最小间隔（秒）", interval_text("interval_min_seconds")],
                    ["中位间隔（秒）", interval_text("interval_median_seconds")],
                    ["最大间隔（秒）", interval_text("interval_max_seconds")],
                ],
                [content_width * 0.5, content_width * 0.5],
                body_style, header_style,
            )
        )
        story.append(
            _paragraph(
                "重复数表示共享同一 UTC 时刻的额外记录；间隔按筛选范围内排序并去重后的相邻时刻计算。"
                "本概览仅描述采样分布，不判断数据合格与否。",
                small_style,
            )
        )

        quality = report.get("sampling_quality")
        if quality is not None:
            baseline = quality["baseline_seconds"]
            cutoff = quality["gap_cutoff_seconds"]
            source = "手动指定" if quality["baseline_source"] == "specified" else "当前范围去重间隔中位数自动估计"
            quality_rows = [
                ["质量检查项目", "结果 / 规则"],
                ["基准来源", source],
                ["采样间隔基准（秒）", f"{baseline:.6g}" if baseline is not None else "独立时刻不足，无法估计"],
                ["长间隔判定倍数", f"{quality['gap_multiplier']:.6g}"],
                ["判定界限（秒，严格大于）", f"{cutoff:.6g}" if cutoff is not None else "无法计算"],
                ["重复时刻额外记录", quality["duplicate_timestamp_rows"]],
                ["当前输入时间倒序", quality["out_of_order_pairs"]],
                ["长采样间隔总数", quality["long_gap_count"]],
            ]
            story.append(_table(quality_rows, [content_width * .48, content_width * .52], body_style, header_style))
            status_text = {
                "needs_review": "发现采样时间问题，请回查采集记录。",
                "insufficient": "不足两个独立时刻，无法评估采样间隔。",
                "no_flags": "按当前规则未发现重复时刻、倒序或长间隔；这不代表数据完整或质量合格。",
            }[quality["status"]]
            story.append(_paragraph(status_text, body_style))
            story.append(_paragraph(
                "检查仅覆盖当前车辆、批次及筛选范围。重复记录仍参与按行统计，不自动删除或补点。"
                "历史数据已按 UTC 排序，当前输入倒序数不能代表原 CSV 行序；原始倒序须在导入预览核查。"
                "自动估计可能漏掉持续低采样率或规则性缺测，请优先填写已知采集间隔。"
                "长间隔只表示相邻样本之间的时间差，不证明期间连续观测或确定丢失样本数。",
                small_style,
            ))
            if quality["long_gaps"]:
                gaps = quality["long_gaps"][:20]
                story.append(_paragraph("长采样间隔明细", heading_style))
                rows = [["开始时刻", "结束时刻", "间隔（秒）"]]
                rows.extend([
                    [format_evidence_timestamp(gap["start_timestamp"], preserve_fraction=True),
                     format_evidence_timestamp(gap["end_timestamp"], preserve_fraction=True),
                     f"{gap['interval_seconds']:.6g}"] for gap in gaps
                ])
                story.append(_table(rows, [content_width * .41, content_width * .41, content_width * .18], small_style, header_style))
                story.append(_paragraph(
                    f"本报告展示 {len(gaps)} / {quality['long_gap_count']} 处长间隔（最多 20 处）；总数覆盖全部筛选样本。",
                    small_style,
                ))

        chart_intro = [_paragraph("六、运行曲线", heading_style)]
        samples = report["samples"]
        if len(samples) > MAX_CHART_POINTS:
            chart_intro.append(
                _paragraph(
                    f"每张曲线最多等距显示 {MAX_CHART_POINTS} 个点以保持 PDF 清晰度；统计结果仍使用全部 {len(samples)} 行筛选后数据。",
                    small_style,
                )
            )
        chart_specs = (
            ("speed_kmh", "速度 - 时间曲线", "速度（km/h）"),
            ("lateral_accel", "横向加速度 - 时间曲线", "横向加速度（m/s^2）"),
            ("vertical_accel", "垂向加速度 - 时间曲线", "垂向加速度（m/s^2）"),
        )
        for index, (field, title, y_label) in enumerate(chart_specs):
            chart = _chart_drawing(
                samples, field, y_label, [colors.HexColor("#1779A8")], regular_font
            )
            chart_items = (chart_intro if index == 0 else []) + [_paragraph(title, label_style), chart]
            if index == len(chart_specs) - 1 and report.get("ai_section") is None:
                _append_ai_section(chart_items, None, heading_style, body_style,
                                   small_style, header_style, content_width, "七")
            story.append(KeepTogether(chart_items))
            story.append(Spacer(1, 2 * mm))

        if report.get("ai_section") is not None:
            _append_ai_section(story, report["ai_section"], heading_style, body_style,
                               small_style, header_style, content_width, "七")

        if report.get("copilot_notes"):
            story.append(_paragraph("八、本次会话的工具计算与资料", heading_style))
            for label, lines in report["copilot_notes"]:
                story.append(_paragraph(label, label_style))
                story.extend(_paragraph(line, body_style) for line in lines)

        def footer(canvas: Any, doc: Any) -> None:
            canvas.saveState()
            canvas.setStrokeColor(colors.HexColor("#B9C7D3"))
            canvas.setLineWidth(0.5)
            canvas.line(doc.leftMargin, 13 * mm, page_width - doc.rightMargin, 13 * mm)
            canvas.setFont(regular_font, 8)
            canvas.setFillColor(colors.HexColor("#607080"))
            canvas.drawString(doc.leftMargin, 8 * mm, "RailVehicle-Lab | 分析报告")
            canvas.drawRightString(page_width - doc.rightMargin, 8 * mm, f"第 {doc.page} 页")
            canvas.restoreState()

        document.build(story, onFirstPage=footer, onLaterPages=footer)
        result = stream.getvalue()
        if not result.startswith(b"%PDF-"):
            raise ValueError("PDF 文件头校验失败。")
        return result
    except Exception as exc:
        raise RuntimeError(f"分析报告 PDF 生成失败：{exc}") from exc


def generate_batch_comparison_report_pdf(report: dict[str, Any], *, synthetic=False) -> bytes:
    """Render a separate multi-batch report with existing comparison results."""
    try:
        regular_font, bold_font = _font_names()
        stream = BytesIO()
        page_width, _ = A4
        document = SimpleDocTemplate(
            stream,
            pagesize=A4,
            leftMargin=18 * mm,
            rightMargin=18 * mm,
            topMargin=19 * mm,
            bottomMargin=19 * mm,
            title=report["title"],
            author="RailVehicle-Lab",
        )
        stylesheet = getSampleStyleSheet()
        title_style = ParagraphStyle(
            "RailComparisonTitle", parent=stylesheet["Title"], fontName=bold_font,
            fontSize=19, leading=25, textColor=colors.HexColor("#17324D"),
            alignment=TA_CENTER, spaceAfter=7 * mm,
        )
        heading_style = ParagraphStyle(
            "RailComparisonHeading", parent=stylesheet["Heading2"], fontName=bold_font,
            fontSize=13, leading=18, textColor=colors.HexColor("#1F5A82"),
            spaceBefore=4 * mm, spaceAfter=2.5 * mm, keepWithNext=True,
        )
        body_style = ParagraphStyle(
            "RailComparisonBody", parent=stylesheet["BodyText"], fontName=regular_font,
            fontSize=8.5, leading=12, textColor=colors.HexColor("#273746"),
        )
        small_style = ParagraphStyle(
            "RailComparisonSmall", parent=body_style, fontSize=7.2, leading=9,
        )
        header_style = ParagraphStyle(
            "RailComparisonHeader", parent=body_style, fontName=bold_font,
            fontSize=7.4, leading=9, textColor=colors.white,
        )
        label_style = ParagraphStyle(
            "RailComparisonLabel", parent=body_style, fontName=bold_font,
        )
        content_width = page_width - document.leftMargin - document.rightMargin
        story: list[Any] = [
            _paragraph(report["title"], title_style),
            _paragraph(f"报告生成时间：{format_evidence_timestamp(report['generated_at'])}", body_style),
            _paragraph(AI_SAFETY_NOTE, small_style),
            Spacer(1, 3 * mm),
        ]
        if synthetic:
            story.insert(1, _paragraph(SYNTHETIC_BADGE, label_style))
        metric_labels = (
            ("sample_count", "数据量（行）"),
            ("mean_speed_kmh", "平均速度（km/h）"),
            ("maximum_speed_kmh", "最大速度（km/h）"),
            ("lateral_accel_rms", "横向加速度 RMS（m/s^2）"),
            ("vertical_accel_rms", "垂向加速度 RMS（m/s^2）"),
            ("lateral_accel_peak_absolute", "横向加速度绝对峰值（m/s^2）"),
            ("vertical_accel_peak_absolute", "垂向加速度绝对峰值（m/s^2）"),
        )
        story.append(_paragraph("一、批次对比指标", heading_style))
        metric_rows = [["指标", *[batch["batch_ref"] for batch in report["batches"]]]]
        for key, label in metric_labels:
            row: list[Any] = [label]
            for batch in report["batches"]:
                value = batch[key]
                row.append(f"{value:,}" if key == "sample_count" else f"{value:.4f}")
            metric_rows.append(row)
        widths = [content_width * 0.34] + [content_width * 0.66 / len(report["batches"])] * len(report["batches"])
        story.append(_table(metric_rows, widths, small_style, header_style))

        story.append(_paragraph("二、批次采样时间概览", heading_style))
        sampling_rows = [["采样时间指标", *[batch["batch_ref"] for batch in report["batches"]]]]
        for key, label in (
            ("duplicate_timestamp_rows", "重复时间戳记录"),
            ("interval_min_seconds", "最小间隔（秒）"),
            ("interval_median_seconds", "中位间隔（秒）"),
            ("interval_max_seconds", "最大间隔（秒）"),
        ):
            row: list[Any] = [label]
            for batch in report["batches"]:
                value = batch["sampling_summary"].get(key)
                if value is None:
                    row.append("未提供")
                elif key == "duplicate_timestamp_rows":
                    row.append(f"{value:,}")
                else:
                    row.append(f"{value:.3f}")
            sampling_rows.append(row)
        story.append(_table(sampling_rows, widths, small_style, header_style))
        story.append(
            _paragraph(
                "重复数表示共享同一 UTC 时刻的额外记录；间隔按各批次内部排序并去重后的相邻时刻计算。"
                "本概览仅描述采样分布，不判断数据合格与否。",
                small_style,
            )
        )

        story.append(_paragraph("三、批次对比曲线", heading_style))
        if any(len(batch["series"]) > MAX_CHART_POINTS for batch in report["batches"]):
            story.append(
                _paragraph(
                    f"为保持 PDF 曲线清晰度，每个批次最多等距显示 {MAX_CHART_POINTS:,} 个点；对比表格指标仍使用完整批次数据计算。",
                    small_style,
                )
            )
        for field, title, y_label in (
            ("speed_kmh", "速度对比曲线", "速度（km/h）"),
            ("lateral_accel", "横向加速度对比曲线", "横向加速度（m/s^2）"),
            ("vertical_accel", "垂向加速度对比曲线", "垂向加速度（m/s^2）"),
        ):
            chart = _comparison_chart_drawing(report["batches"], field, y_label, regular_font)
            story.append(KeepTogether([_paragraph(title, label_style), chart]))
            story.append(Spacer(1, 2 * mm))

        _append_ai_section(
            story,
            report.get("ai_section"),
            heading_style,
            body_style,
            small_style,
            header_style,
            content_width,
            "四",
        )

        def footer(canvas: Any, doc: Any) -> None:
            canvas.saveState()
            canvas.setStrokeColor(colors.HexColor("#B9C7D3"))
            canvas.setLineWidth(0.5)
            canvas.line(doc.leftMargin, 13 * mm, page_width - doc.rightMargin, 13 * mm)
            canvas.setFont(regular_font, 8)
            canvas.setFillColor(colors.HexColor("#607080"))
            canvas.drawString(doc.leftMargin, 8 * mm, "RailVehicle-Lab · 批次对比报告")
            canvas.drawRightString(page_width - doc.rightMargin, 8 * mm, f"第 {doc.page} 页")
            canvas.restoreState()

        document.build(story, onFirstPage=footer, onLaterPages=footer)
        result = stream.getvalue()
        if not result.startswith(b"%PDF-"):
            raise ValueError("PDF 文件头校验失败。")
        return result
    except Exception as exc:
        raise RuntimeError(f"批次对比 PDF 生成失败：{exc}") from exc
