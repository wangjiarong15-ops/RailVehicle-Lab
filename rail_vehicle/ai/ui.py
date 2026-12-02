"""Small, testable helpers for opt-in Streamlit AI interpretation sections."""

from __future__ import annotations

import hashlib
import json
import re
from typing import Any, Callable

from rail_vehicle.ai.config import AIConfig
from rail_vehicle.ai.evidence_view import (AXIS_NAMES, CATEGORY_NAMES, batch_ref_name, display_evidence_rows,
                                           evidence_detail_catalog, review_claim_sentences)
from rail_vehicle.deployment import public_demo_enabled
from rail_vehicle.ai.provider import (
    AIAnalysisService,
    AIProviderUnavailable,
    Provider,
    input_fingerprint,
)
from rail_vehicle.ai.schemas import (
    AI_OUTPUT_ERROR_CODES,
    AIContractError,
    has_unverified_claim_scopes,
    validate_output,
)


def selection_fingerprint(selection: Any) -> str:
    """Hash local UI selections; this hash is never included in the AI request."""
    encoded = json.dumps(selection, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def invalidate_stale_result(
    session_state: Any,
    state_key: str,
    payload: dict[str, Any],
    selection: Any,
) -> bool:
    """Drop cached output unless both sanitized context and UI selections match."""
    saved = session_state.get(state_key)
    if saved is None:
        return False
    still_matches = (
        saved.get("input_fingerprint") == input_fingerprint(payload)
        and saved.get("selection_fingerprint") == selection_fingerprint(selection)
    )
    if not still_matches:
        session_state.pop(state_key, None)
    return not still_matches


def clear_result(session_state: Any, state_key: str) -> None:
    session_state.pop(state_key, None)


def ai_configuration_message(config: AIConfig) -> str | None:
    if config.configuration_error == "config_invalid":
        return "本机 AI 配置文件格式无效，请检查 secrets.toml 的 TOML 格式。"
    if config.configuration_error:
        return "本机 AI 配置文件暂时无法读取，请检查文件和目录权限。"
    if not config.enabled:
        return "AI 辅助解读当前未启用，请配置 AI_ENABLED 和 API Key。"
    if config.provider not in {"openai", "deepseek"}:
        return "当前 AI_PROVIDER 不受支持。"
    if not config.api_key:
        if config.provider == "deepseek":
            return "DeepSeek 服务未配置 DEEPSEEK_API_KEY。"
        return "OpenAI 服务未配置 OPENAI_API_KEY。"
    if not config.model:
        return "AI 服务未配置 AI_MODEL。"
    return None


def request_ai_analysis(
    payload: dict[str, Any],
    config: AIConfig,
    *,
    has_data: bool,
    provider_factory: Callable[[AIConfig], Provider],
) -> dict[str, Any]:
    """Call the abstraction only after explicit UI activation and readiness checks."""
    if public_demo_enabled():
        return {"status": "unavailable", "code": "public_demo", "message": "公开演示模式不调用 AI 服务。"}
    if not has_data:
        return {"status": "unavailable", "code": "no_data", "message": "当前分析没有数据，无法生成 AI 解读。"}
    message = ai_configuration_message(config)
    if message:
        code = (config.configuration_error if config.configuration_error in {"config_invalid", "config_unreadable"}
                else "not_configured" if config.configuration_error
                else "disabled" if not config.enabled else "missing_api_key" if not config.api_key else "not_configured")
        return {"status": "unavailable", "code": code, "message": message}
    try:
        result = AIAnalysisService(provider_factory(config)).analyze(payload)
        if result.get("code") in AI_OUTPUT_ERROR_CODES or result.get("code") == "invalid_model_output":
            result["status"] = "validation_failed"
        return result
    except AIProviderUnavailable as exc:
        return {"status": "unavailable", "code": exc.code, "message": exc.user_message}
    except Exception:
        return {"status": "unavailable", "code": "service_error", "message": "AI 服务暂时不可用，请稍后重试。"}


_STRUCTURE_SECTIONS = {
    "root": "整体", "summary": "摘要", "observations": "观察",
    "possible_causes": "可能原因", "further_checks": "检查建议", "limitations": "局限说明",
}
_STRUCTURE_REASONS = {
    "type": "字段类型不正确", "required": "缺少必填字段",
    "additionalProperties": "包含未约定的字段", "minItems": "没有引用证据",
    "minLength": "必填文字或引用为空", "enum": "字段取值无效", "const": "字段取值无效",
}


def status_message(result: dict[str, Any]) -> str:
    code = result.get("code")
    if code in ("output_schema_invalid", "claim_scope_schema_invalid"):
        message = (
            "AI 返回内容不符合输出结构要求，未展示结果。" if code == "output_schema_invalid"
            else "AI 输出的证据范围格式无效，未展示结果。"
        )
        diagnostics = result.get("diagnostics")
        if isinstance(diagnostics, dict):
            section, rule = diagnostics.get("section"), diagnostics.get("rule")
            if isinstance(section, str) and section in _STRUCTURE_SECTIONS:
                reason = _STRUCTURE_REASONS.get(rule, "格式无效") if isinstance(rule, str) else "格式无效"
                message += f" {_STRUCTURE_SECTIONS[section]}：{reason}。"
            message += " 可在「核查证据」中查看本地计算结果。"
        return message
    if code == "evidence_scope_axis_mismatch":
        message = "AI 输出的证据轴向与引用不匹配，未展示结果。"
        diagnostics = result.get("diagnostics")
        if isinstance(diagnostics, dict):
            declared = diagnostics.get("declared_axis")
            expected = diagnostics.get("expected_axis")
            if (
                isinstance(declared, str) and declared in AXIS_NAMES
                and isinstance(expected, str) and expected in AXIS_NAMES
            ):
                message += f" AI 填写：{AXIS_NAMES[declared]}；引用证据：{AXIS_NAMES[expected]}。"
        return message + " 可在「核查证据」中查看本地计算结果，无需再次请求 AI。"
    if result.get("status") == "validation_failed":
        code_messages = {
            "output_json_invalid": "AI 返回文本不是有效 JSON，未展示结果。",
            "evidence_id_unknown": "AI 输出引用了未知证据，未展示结果。",
            "evidence_scope_category_mismatch": "AI 输出的证据类别与引用不匹配，未展示结果。",
            "evidence_scope_batch_mismatch": "AI 输出的批次范围与引用不匹配，未展示结果。",
            "output_non_finite_number": "AI 返回内容包含无效数值，未展示结果。",
            "unsafe_claim_text": "AI 返回内容包含不允许的结论措辞，未展示结果。",
            "output_contract_invalid": "AI 返回内容未通过校验，已阻止展示。",
            "invalid_model_output": "AI 返回内容未通过结构与证据校验，已阻止展示。",
        }
        return code_messages.get(result.get("code"), "AI 返回内容未通过结构与证据校验，已阻止展示。")
    messages = {
        "config_invalid": "本机 AI 配置文件格式无效，请检查 secrets.toml 的 TOML 格式。",
        "config_unreadable": "本机 AI 配置文件暂时无法读取，请检查文件和目录权限。",
        "public_demo": "公开演示模式不调用 AI 服务。",
        "disabled": "AI 辅助解读当前未启用，请配置 AI_ENABLED 和 API Key。",
        "missing_api_key": "AI 服务未配置 API Key。",
        "not_configured": "AI 服务配置不完整，请检查 AI_PROVIDER 和 AI_MODEL。",
        "timeout": "AI 请求超时，请稍后重试。",
        "network": "AI 服务暂时不可用，请检查网络后重试。",
        "authentication": "AI 认证失败，请检查 API Key 配置。",
        "rate_limit": "AI 服务当前限流，请稍后重试。",
        "invalid_model_output": "AI 返回内容未通过结构与证据校验，已阻止展示。",
        "invalid_response": "AI 服务响应中没有可用的解读文本，未展示结果。",
        "response_parse_error": "AI 返回文本不是有效 JSON，未展示结果。",
        "output_json_invalid": "AI 返回文本不是有效 JSON，未展示结果。",
        "evidence_id_unknown": "AI 输出引用了未知证据，未展示结果。",
        "evidence_scope_category_mismatch": "AI 输出的证据类别与引用不匹配，未展示结果。",
        "evidence_scope_batch_mismatch": "AI 输出的批次范围与引用不匹配，未展示结果。",
        "output_non_finite_number": "AI 返回内容包含无效数值，未展示结果。",
        "unsafe_claim_text": "AI 返回内容包含不允许的结论措辞，未展示结果。",
        "output_contract_invalid": "AI 返回内容未通过校验，已阻止展示。",
        "incomplete_response": "AI 响应未完整生成，未展示结果，请稍后重试。",
        "response_in_progress": "AI 服务返回的仍是生成中状态，未展示结果，请稍后重试。",
        "response_failed": "AI 服务未能生成分析结果，请稍后重试。",
        "request_rejected": "AI 服务拒绝了请求，请检查模型配置。",
        "provider": "当前 AI_PROVIDER 不受支持。",
        "missing_model": "AI 服务未配置 AI_MODEL。",
        "service_error": "AI 服务暂时不可用，请稍后重试。",
        "no_data": "当前分析没有数据，无法生成 AI 解读。",
    }
    message = messages.get(result.get("code", ""), "AI 服务暂时不可用，请稍后重试。")
    diagnostics = result.get("diagnostics")
    if result.get("code") in {"incomplete_response", "response_in_progress", "response_failed", "invalid_response"} and isinstance(diagnostics, dict):
        allowed_statuses = {"completed", "incomplete", "in_progress", "failed", "unknown", "other"}
        allowed_reasons = {"max_output_tokens", "content_filter", "other"}
        status = diagnostics.get("status")
        reason = diagnostics.get("incomplete_reason")
        length = diagnostics.get("output_text_length")
        token_limit = diagnostics.get("max_output_tokens_limit")
        used_tokens = diagnostics.get("usage_output_tokens")
        reasoning_tokens = diagnostics.get("reasoning_tokens")
        if not isinstance(status, str) or status not in allowed_statuses:
            status = "other"
        if reason is not None and (
            not isinstance(reason, str) or reason not in allowed_reasons
        ):
            reason = "none" if reason is None else "other"
        if not isinstance(length, int) or isinstance(length, bool) or length < 0:
            length = 0
        if not isinstance(token_limit, int) or isinstance(token_limit, bool) or token_limit < 0:
            token_limit = 0
        if not isinstance(used_tokens, int) or isinstance(used_tokens, bool) or used_tokens < 0:
            used_tokens = "unknown"
        if not isinstance(reasoning_tokens, int) or isinstance(reasoning_tokens, bool) or reasoning_tokens < 0:
            reasoning_tokens = "unknown"

        message += (
            "\n安全诊断（不含请求或响应正文）："
            f"status={status}; incomplete_details.reason={reason}; "
            f"message_present={'yes' if diagnostics.get('has_message') is True else 'no'}; "
            f"output_text_present={'yes' if diagnostics.get('has_output_text') is True else 'no'}; "
            f"output_text_length={length}; "
            f"max_output_tokens_limit={token_limit}; usage_output_tokens={used_tokens}; "
            f"reasoning_tokens={reasoning_tokens}; "
            f"refusal_present={'yes' if diagnostics.get('has_refusal') is True else 'no'}"
        )
    return message


def render_validated_result(result: dict[str, Any], payload: dict[str, Any], st_module: Any, *,
                            review_numbers: bool = False, batch_labels=None) -> bool:
    """Render only after rechecking the output against this exact input context."""
    try:
        if result.get("input_fingerprint") != input_fingerprint(payload):
            raise AIContractError("AI 结果不属于当前分析输入。")
        scope_validation = result.get("scope_validation")
        if scope_validation not in (None, "verified", "legacy_unverified"):
            raise AIContractError("AI 结果范围验证状态无效。")
        allow_legacy = scope_validation in (None, "legacy_unverified")
        analysis = validate_output(result["analysis"], payload, allow_legacy_scope=allow_legacy)
        details = evidence_detail_catalog(payload)
    except (AttributeError, KeyError, TypeError, AIContractError):
        st_module.error("AI 结果校验失败，已阻止显示。")
        return False

    if has_unverified_claim_scopes(analysis):
        st_module.warning("旧格式兼容：证据范围未验证（类别、轴向和批次范围未核对）。")

    def render_text(claim, field="text", prefix="", suffix=""):
        value = claim[field]
        reviewed = list(review_claim_sentences(value, claim, details)) if review_numbers else []
        if not any(issues for _, issues in reviewed):
            st_module.text(f"{prefix}{value}{suffix}")
            return
        for index, (sentence, issues) in enumerate(reviewed):
            line = (prefix if index == 0 else "") + sentence + (suffix if index == len(reviewed) - 1 else "")
            if issues:
                escaped = re.sub(r"([\\`*_{}\[\]()<>!|])", r"\\\1", line)
                st_module.warning(f"{escaped}\n\n" + " · ".join(issues))
            else:
                st_module.text(line)

    def render_evidence(claim, label):
        _render_evidence(st_module, claim, details, label, batch_labels)

    st_module.markdown("**核心结论**")
    render_text(analysis["summary"])
    render_evidence(analysis["summary"], "核心结论")

    st_module.markdown("**主要观察**")
    if analysis["observations"]:
        for index, observation in enumerate(analysis["observations"], start=1):
            render_text(observation, prefix=f"{index}. ")
            render_evidence(observation, f"主要观察 {index}")
    else:
        st_module.caption("暂无主要观察。")

    st_module.markdown("**可能原因**")
    if analysis["possible_causes"]:
        for index, cause in enumerate(analysis["possible_causes"], start=1):
            render_text(cause, suffix=f"（待核实的假设：{cause['qualification']}）")
            render_evidence(cause, f"可能原因 {index}")
    else:
        st_module.caption("暂无可能原因假设。")

    st_module.markdown("**建议进一步检查**")
    if analysis["further_checks"]:
        for index, check in enumerate(analysis["further_checks"], start=1):
            render_text(check, "action", prefix="建议：")
            render_text(check, "reason", prefix="依据：")
            render_evidence(check, f"建议检查 {index}")
    else:
        st_module.caption("暂无进一步检查建议。")

    st_module.markdown("**局限性**")
    if analysis["limitations"]:
        for index, limitation in enumerate(analysis["limitations"], start=1):
            render_text(limitation)
            render_evidence(limitation, f"局限性 {index}")
    else:
        st_module.caption("暂无补充局限性说明。")
    return True


def _render_evidence(st_module: Any, claim: dict, details: dict, label: str, batch_labels=None) -> None:
    evidence_ids = claim["evidence_ids"]
    st_module.caption("证据：" + " · ".join(evidence_ids))
    with st_module.expander(f"核查证据 · {label}", expanded=False):
        scope = claim.get("claim_scope")
        if scope:
            st_module.caption(f"声明范围已核对：{CATEGORY_NAMES[scope['category']]} / {AXIS_NAMES[scope['axis']]} / "
                              + ("、".join(batch_ref_name(ref, batch_labels) for ref in scope["batch_refs"]) or "不归属单一批次"))
        else:
            st_module.warning("旧格式：本条结论的类别、轴向和批次范围未验证。")
        st_module.dataframe(display_evidence_rows([row for eid in evidence_ids for row in details[eid]], batch_labels),
                            hide_index=True, width="stretch")
        st_module.caption("以上为当前输入的 Python 聚合事实；范围匹配不证明结论的语义或因果关系正确。")
