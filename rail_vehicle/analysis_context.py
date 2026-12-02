"""Session-only selection shared by analysis views, without storing observations."""

from dataclasses import dataclass
from datetime import datetime, timezone

from rail_vehicle.replay_evidence import ReplayEvidenceScope


STATE_KEY = "shared_analysis_context"
PENDING_KEY = "shared_analysis_context_pending"
EXACT_RANGE_KEY = "shared_analysis_exact_range"
VIBRATION = "振动与平稳性分析"
RUN_VIEWS = ("运行分析", "异常检测", "分析报告", "统计与异常演示")


@dataclass(frozen=True)
class AnalysisContext:
    source: str
    vehicle_id: int
    batch_id: int
    start: datetime
    end: datetime
    row_scope: ReplayEvidenceScope | None = None

    @property
    def identity(self):
        return self.vehicle_id, self.batch_id


def publish(state, *, source, vehicle_id, batch_id, start, end, row_scope=None):
    """Keep the chosen UTC bounds, including sub-second precision and row scope."""
    def utc(instant):
        return (instant.replace(tzinfo=timezone.utc) if instant.tzinfo is None
                else instant.astimezone(timezone.utc))
    context = AnalysisContext(source, vehicle_id, batch_id, utc(start), utc(end), row_scope)
    state[STATE_KEY] = context
    return context


def queue_navigation(state, page, *, explicit=False):
    """Explicit deep links win; only compatible historical selections cross tools."""
    state.pop(PENDING_KEY, None)
    context = state.get(STATE_KEY)
    if explicit or not isinstance(context, AnalysisContext):
        return
    if page in RUN_VIEWS or page == VIBRATION:
        if context.source == "history" or (page in RUN_VIEWS and context.source == "running_demo"):
            state[PENDING_KEY] = (page, context)


def pending(state, page):
    value = state.get(PENDING_KEY)
    return value[1] if isinstance(value, tuple) and len(value) == 2 and value[0] == page else None


def consume(state, page):
    context = pending(state, page)
    if context is not None:
        state.pop(PENDING_KEY, None)
    return context


def time_keys(vehicle_id, batch_id):
    return tuple(f"{prefix}_{vehicle_id}_{batch_id}" for prefix in (
        "analysis_start_date", "analysis_start_time", "analysis_end_date", "analysis_end_time",
    ))


def restore_run_widgets(state, context):
    """Seed remounted controls once; keep exact bounds until the user edits them."""
    demo = context.source == "running_demo"
    prefix = "demo_" if demo else ""
    state[prefix + "dynamics_vehicle_id"] = context.vehicle_id
    state[prefix + "dynamics_batch_id"] = context.batch_id
    restore_time_filter(state, context.identity, context.start, context.end)
    state.pop("analysis_replay_scope", None)
    if context.row_scope is not None and not demo:
        state["analysis_replay_scope"] = (context.identity, context.row_scope)


def restore_time_filter(state, identity, start, end):
    values = (start.date(), start.time().replace(microsecond=0), end.date(), end.time().replace(microsecond=0))
    # Use these values as the controls' defaults on their next mount, rather
    # than assigning the widget state and a default at the same time.
    for key in time_keys(*identity):
        state.pop(key, None)
    state[EXACT_RANGE_KEY] = (identity, values, (start, end))


def exact_range(state, identity, values):
    saved = state.get(EXACT_RANGE_KEY)
    if saved and saved[0] == identity and saved[1] == tuple(values):
        return saved[2]
    state.pop(EXACT_RANGE_KEY, None)
    return None
