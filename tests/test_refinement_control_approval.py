"""Exercise real Copilot reruns with a solver spy, never a cloud model."""

import pytest
from streamlit.testing.v1 import AppTest

from rail_vehicle.demo_data import DEMO_BATCH_IDS
from rail_vehicle.pages import suspension_control as ui


def _page():
    from rail_vehicle.pages.copilot import render

    render(False)


@pytest.fixture
def chat(monkeypatch):
    from rail_vehicle.pages import engineering_trials, research_agent

    monkeypatch.setattr(research_agent, "list_tasks", lambda: [])
    monkeypatch.setattr(engineering_trials, "history", lambda: [])
    app = AppTest.from_function(_page, default_timeout=20).run()
    assert not app.exception
    return app


def _approve_buttons(app):
    assert not app.exception
    return [b for b in app.button if b.label == "批准并执行控制试验"]


def _propose(app):
    app.chat_input(key="cp_input").set_value("一系悬挂控制 PID 18 m/s").run()
    assert len(_approve_buttons(app)) == 1
    return _approve_buttons(app)[0]


@pytest.mark.parametrize("change", ["source", "batch", "comparison", "threshold", "project"])
def test_changed_context_cannot_execute_a_stale_click(chat, monkeypatch, change):
    calls = []

    def observe(case, control):
        calls.append((case.speed_m_s, control.method))
        raise ValueError("solver spy")

    monkeypatch.setattr(ui, "_calculate", observe)
    chat.selectbox(key="cp_source").select("内置虚构批次").run()
    stale = _propose(chat)
    if change == "source":
        chat.selectbox(key="cp_source").select("合成频谱双批次")
    elif change in ("batch", "comparison"):
        label = "分析批次" if change == "batch" else "对照批次"
        next(box for box in chat.selectbox if box.label == label).select(DEMO_BATCH_IDS[1])
    elif change == "threshold":
        chat.number_input(key="cp_threshold_input").set_value(1.5)
    else:
        chat.session_state["x_project"] = "other"
    stale.click().run()
    assert not chat.exception
    assert calls == []
    assert not _approve_buttons(chat)
    assert "cp_control_plan" not in chat.session_state


def test_new_chat_discards_pending_control_and_does_not_revive_it(chat):
    _propose(chat)
    original = chat.session_state["cp_active"]
    chat.button(key="cp_new").click().run()
    assert chat.session_state["cp_active"] != original
    assert not _approve_buttons(chat)
    chat.button(key="cp_open_" + original).click().run()
    assert not _approve_buttons(chat)


def test_rejected_replacement_cannot_leave_previous_plan_approvable(chat):
    _propose(chat)
    chat.chat_input(key="cp_input").set_value("半主动悬挂控制 -20m/s").run()
    assert chat.warning
    assert not _approve_buttons(chat)
    assert "cp_control_plan" not in chat.session_state
    chat.run()
    assert not _approve_buttons(chat)


@pytest.fixture
def report(monkeypatch):
    monkeypatch.setattr(ui, "control_pdf", lambda _: b"test")
    metrics = dict.fromkeys(ui.SAFETY_KEYS, 0)
    return {"evidence_id": "test-approval", "baseline": metrics, "candidate": metrics}


def test_lab_review_is_read_only_and_supersedes_pending_plan(chat, report):
    _propose(chat)
    chat.session_state["cp_control_review"] = report
    chat.run()
    assert not _approve_buttons(chat)
    assert "cp_control_review" not in chat.session_state
    assert chat.session_state["cp_control_result"] == report
    assert any(text.value == report["evidence_id"] for text in chat.text)


def test_unchanged_context_accepts_only_reviewed_plan_and_isolates_results(chat, monkeypatch, report):
    calls = []

    def observe(case, control):
        calls.append((case.speed_m_s, control.method))
        return {}, {}, report

    monkeypatch.setattr(ui, "_calculate", observe)
    original = _propose(chat)
    replacement = _propose(chat)
    assert original.key != replacement.key
    chat.run()
    assert not calls
    _approve_buttons(chat)[0].click().run()
    assert calls == [(18.0, "pid")]
    assert not _approve_buttons(chat)
    assert chat.session_state["cp_control_result"] == report
    chat.button(key="cp_new").click().run()
    assert not chat.exception
    assert "cp_control_result" not in chat.session_state
    assert chat.session_state["xvi_result"][2] == report
