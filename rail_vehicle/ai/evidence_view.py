"""Local, allowlisted evidence details; no calculations or model requests."""

from math import isclose, isfinite
import re

from rail_vehicle.ai.schemas import collect_evidence_metadata
from rail_vehicle.timestamp_utils import format_evidence_timestamp


CATEGORY_NAMES = {"event": "异常区段", "metric": "统计指标", "threshold_statistic": "超阈统计",
                  "batch_metric": "批次指标", "mixed": "多类证据"}
AXIS_NAMES = {"lateral": "横向", "vertical": "垂向", "longitudinal": "纵向",
              "not_applicable": "不适用", "mixed": "多轴向"}


def batch_ref_name(ref, labels=None):
    return (labels or {}).get(ref) or (f"批次 {ref[1:]}" if re.fullmatch(r"B[0-9]+", ref) else ref)


def event_option_label(event):
    start = format_evidence_timestamp(event["start_timestamp"]).split(" UTC", 1)[0]
    end = format_evidence_timestamp(event["end_timestamp"]).split(" UTC", 1)[0]
    if start[:10] == end[:10]:
        end = end[11:]
    axis = AXIS_NAMES[event["type"]]
    return f"{axis} · {start} 至 {end} UTC · 峰值 {event['maximum_absolute_value']:g} m/s²"


def evidence_detail_catalog(payload):
    """Project current sanitized facts using the validator's exact scope catalog."""
    metadata = collect_evidence_metadata(payload)
    facts = {item["evidence_id"]: item for group in ("metrics", "threshold_statistics", "anomaly_events")
             for item in payload.get(group, [])}
    for batch in payload.get("batches", []):
        facts.update({item["evidence_id"]: item for item in batch["metrics"]})
    catalog = {}
    for meta in metadata:
        fact = facts[meta["evidence_id"]]
        base = {"证据 ID": meta["evidence_id"], "类别": meta["category"],
                "轴向": meta["axis"], "批次范围": "、".join(meta["batch_refs"]) or "不归属单一批次"}
        if meta["category"] == "event":
            fields = (("开始时间 UTC", fact["start_timestamp"], "ISO 8601"),
                      ("结束时间 UTC", fact["end_timestamp"], "ISO 8601"),
                      ("首末异常样本跨度", fact["duration_seconds"], "s"),
                      ("异常样本数量", fact["sample_count"], "点"),
                      ("最大绝对值", fact["maximum_absolute_value"], "m/s^2"))
            method = "首末样本跨度不表示空档期间持续异常"
        elif meta["category"] == "threshold_statistic":
            fields = ((fact["name"] + "数量", fact["count"], "点"),
                      (fact["name"] + "比例", fact["percentage"], "%"))
            method = payload.get("threshold", {}).get("rule", "当前输入的超阈值样本统计")
        else:
            fields = ((fact["name"], fact["value"], fact["unit"]),)
            method = fact["method"]
        catalog[meta["evidence_id"]] = [dict(base, 指标=label, 值=str(value), 单位=unit, 口径=method)
                                         for label, value, unit in fields]
    return catalog


def display_evidence_rows(rows, labels=None):
    """Translate labels for the UI while retaining request IDs and raw facts."""
    displayed = []
    for row in rows:
        refs = row["批次范围"].split("、")
        item = dict(row, 类别=CATEGORY_NAMES[row["类别"]], 轴向=AXIS_NAMES[row["轴向"]],
                    批次范围="、".join(batch_ref_name(ref, labels) for ref in refs),
                    单位="m/s²" if row["单位"] == "m/s^2" else row["单位"])
        if row["单位"] == "ISO 8601":
            item.update(指标=row["指标"].removesuffix(" UTC"), 值=format_evidence_timestamp(row["值"]), 单位="")
        displayed.append(item)
    return displayed


_EVIDENCE_ID = re.compile(r"(?<![A-Za-z0-9_.])(?:event|metric|batch|comparison|experiment)(?:\.[A-Za-z0-9_-]+)+")
_TIME = re.compile(r"\d{4}-\d{2}-\d{2}(?:[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})?)?|\d{2}:\d{2}:\d{2}|UTC\+8")
_QUANTITY = re.compile(r"(?<!m/s\^)(?<![A-Za-z0-9_.])[+−-]?(?:\d{1,3}(?:,\d{3})+|\d+|(?=\.\d))"
                       r"(?:\.\d+)?(?:[eE][+-]?\d+)?"
                       r"(?P<unit>\s*(?:m/s(?:²|\^2|2)?|km/h|mph\b|Hz|dB|[%％]|毫秒|秒|点|行|条|个|次|(?:ms|s|km|m|mm|kg|g)\b))?",
                       re.IGNORECASE)


def _unit(value):
    value = value.strip().lower()
    if value in ("点", "行", "条", "个", "次"):
        return "count"
    return {"m/s^2": "m/s²", "m/s2": "m/s²", "秒": "s", "毫秒": "ms", "％": "%"}.get(value, value)


def review_claim_sentences(text, claim, details):
    """Check explicit numeric tokens and inline IDs against this claim's facts."""
    ids = set(claim["evidence_ids"])
    facts = [(row["指标"], float(row["值"]), _unit(row["单位"])) for ref in ids for row in details[ref]
             if re.fullmatch(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?", row["值"])]
    for sentence in filter(None, map(str.strip, re.split(r"(?<=[。！？；!?])|(?<=\.)\s+|\n+", text))):
        issues = [f"引用 {ref} 未列入本句证据" for ref in _EVIDENCE_ID.findall(sentence) if ref not in ids]
        def blank(match):
            return " " * len(match.group())

        quantities = _QUANTITY.finditer(_TIME.sub(blank, _EVIDENCE_ID.sub(blank, sentence)))
        for token in quantities:
            unit = _unit(token.group("unit") or "")
            raw = token.group().removesuffix(token.group("unit") or "").replace(",", "").replace("−", "-")
            value = float(raw)
            before = re.sub(r"\s+", "", sentence[:token.start()].lower())
            positions = [(before.rfind(re.sub(r"\s+", "", fact[0].lower())), fact) for fact in facts]
            nearest = max((pos for pos, _ in positions), default=-1)
            named = [fact for pos, fact in positions if pos == nearest and pos >= 0]
            candidates = [fact for fact in (named or facts) if not unit or fact[2] == unit]
            if not isfinite(value) or not any(isclose(value, fact[1], rel_tol=1e-12, abs_tol=1e-12) for fact in candidates):
                issues.append(f"数值 {token.group().strip()} 与所引证据未核符")
        yield sentence, issues


def has_unverified_numbers(analysis, payload):
    details = evidence_detail_catalog(payload)
    claims = [analysis["summary"], *analysis["observations"], *analysis["possible_causes"],
              *analysis["further_checks"], *analysis["limitations"]]
    return any(issues for claim in claims for field in ("text", "action", "reason") if field in claim
               for _, issues in review_claim_sentences(claim[field], claim, details))
