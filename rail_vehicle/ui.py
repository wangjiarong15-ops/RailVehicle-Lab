"""Native UI design system; presentation only, independent of analysis services."""

from datetime import datetime, timezone
import hashlib
import json
from html import escape
from urllib.parse import urlencode

import plotly.graph_objects as go
import plotly.io as pio
import pandas as pd
import streamlit as st

from rail_vehicle.presentation import SYNTHETIC_BADGE, TABLE_HEADERS, format_number
from rail_vehicle.threshold_review_state import REVIEW_WIDGET_KEYS

COLORS = ["#176BCE", "#0D9488", "#8258B5", "#E39A24", "#D34444", "#526E8B"]
THEME_TOKENS = {
    "dark": {"surface": "#1C293C", "accent": "#7CB4FF", "muted": "#CDDCEF", "line": "#304158",
             "neutral-emphasis": "#A6D5FF"},
    "light": {"surface": "#FFFFFF", "accent": "#176BCE", "muted": "#344B67", "line": "#D7E2EF",
              "neutral-emphasis": "#245584"},
}
pio.templates["rail"] = go.layout.Template(layout=dict(
    font=dict(family="Microsoft YaHei, sans-serif", size=12), hovermode="closest",
    paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)",
    colorway=["#3B93EE", "#139F93", "#A280DB", "#D99431", "#E35F72"],
))


def plot_chart(figure, *, config=None, synthetic=False, **kwargs):
    if synthetic:
        # The annotation is part of the figure, so browser PNG exports include it.
        figure = go.Figure(figure)
        figure.add_annotation(xref="paper", yref="paper", x=1, y=1, xanchor="right", yanchor="top",
                              text=SYNTHETIC_BADGE, showarrow=False, bgcolor="#FDBA74",
                              font={"color": "#431407", "size": 11}, borderpad=4)
    figure.update_layout(template="rail")
    chart_config = {"displaylogo": False, **(config or {})}
    return st.plotly_chart(figure, theme="streamlit", config=chart_config, **kwargs)


def light_theme_active():
    modes = st.query_params.get_all("embed_options")
    return "light_theme" in modes or ("dark_theme" not in modes and st.context.theme.type == "light")


def apply_design():
    if (not {"light_theme", "dark_theme"}.intersection(st.query_params.get_all("embed_options"))
            and st.query_params.get(RESUME_PARAM) != "1"):
        # The browser decides the native palette once per bare URL. Prevent a
        # first click from being lost if that decision requires a document reload.
        st.html("""<style>
        html:not([data-rail-theme]):not(:has([data-testid="stException"])) :is([data-testid="stSidebarUserContent"],[data-testid="stMainBlockContainer"])
          {visibility:hidden}
        html:not([data-rail-theme]):not(:has([data-testid="stException"])) [data-testid="stMain"]::before
          {content:"正在载入工作台…";position:absolute;top:4rem;left:2rem}
        </style>""")
    # Scope styling to our keyed components and a few stable native test IDs.
    st.html("""<style>
    /* Streamlit fades the border of stale disclosures immediately before unmount.
       React Aria can retain each disconnected details tree in its transition map.
       Disclosures still expand via their native height animation. */
    [data-testid="stExpander"] > details {transition-property:none !important}
    [data-testid="stMainBlockContainer"] {padding:2.9rem clamp(1rem,2.1vw,2.6rem) 2.25rem;max-width:1840px}
    [data-testid="stSidebarUserContent"] {padding-top:0}
    [data-testid="stHeading"] :is(h1,h2,h3) {letter-spacing:-.025em;line-height:1.28}
    [data-testid="stHeading"] h3 {font-size:1.12rem}
    [data-testid="stCaptionContainer"],[data-testid="stCaptionContainer"] p,.rv-legend {
      color:var(--rv-muted,inherit);opacity:1}
    .st-key-rv-review-source [data-testid="stCaptionContainer"] strong {color:var(--rv-neutral-emphasis,inherit)}
    .st-key-threshold-review-results [data-testid="stMetric"] [data-testid="stTooltipIcon"] {
      color:var(--rv-muted,inherit);position:relative}
    .st-key-threshold-review-results [data-testid="stMetric"] [data-testid="stTooltipIcon"] svg {opacity:0}
    .st-key-threshold-review-results [data-testid="stMetric"] [data-testid="stTooltipIcon"]::after {
      content:"ⓘ";position:absolute;inset:0;display:grid;place-items:center;font-size:.88rem;
      line-height:1;pointer-events:none}
    .rv-legend,.rv-themes {display:flex;align-items:center;gap:.9rem;flex-wrap:wrap;font-size:.83rem}
    .rv-legend b {color:#ce5c64}
    .rv-themes a,.rv-status {border:1px solid var(--rv-line);padding:.3rem .7rem;border-radius:5px;color:inherit}
    .rv-brand {display:flex;align-items:center;gap:.72rem;padding:.2rem .45rem .85rem;border-bottom:1px solid var(--rv-line)}
    .rv-brand-icon {display:flex;align-items:center;justify-content:center;gap:3px;background:#194678;
      width:34px;height:36px;border-radius:7px;color:#f0f6ff}
    .rv-brand-icon i {width:3px;height:12px;border-radius:1px;background:currentColor;transform:skew(-13deg)}
    .rv-brand-icon i:nth-child(2){height:22px}.rv-brand-icon i:last-child{height:16px}
    .rv-brand-name {font-size:1.07rem;font-weight:730}.rv-brand-subtitle,.rv-nav-label {font-size:.75rem;color:var(--rv-muted)}
    .rv-nav-label {font-weight:650;padding:.48rem .6rem 0;letter-spacing:.04em}
    [data-testid="stSidebarCollapseButton"]{visibility:visible}
    [class*="st-key-nav_"] button {border-radius:5px;min-height:1.92rem;justify-content:flex-start;padding:.1rem .65rem}
    [data-testid="stSidebarUserContent"] [data-testid="stButton"] button > div{width:100%;justify-content:flex-start}
    [class*="st-key-nav_"] button[data-testid="stBaseButton-primary"]{background:var(--rv-surface);
      border:1px solid var(--rv-line);border-left:3px solid var(--rv-accent);color:inherit}
    [class*="st-key-nav_"] button:focus-visible,.rv-themes a:focus-visible{outline:2px solid var(--rv-accent)}
    [class*="st-key-rv-kpi-"] {padding:.3rem .8rem}
    [data-testid="stMetricValue"] {font-variant-numeric:tabular-nums;letter-spacing:-.035em}
    [class*="st-key-rv-panel-"] {border-top:1px solid var(--rv-line);padding-top:.65rem}
    .st-key-rv-panel-actions {border:0;padding:.15rem 0}
    .st-key-cp_composer {padding:1.15rem clamp(.8rem,2vw,2rem);background:var(--rv-surface);
      border-left:3px solid var(--rv-accent);border-radius:6px}
    .st-key-cp_composer [data-testid="stChatInput"] {border:1px solid var(--rv-muted);
      border-radius:6px;padding:.15rem .35rem}
    .st-key-cp_composer [data-testid="stChatInput"]:focus-within {outline:2px solid var(--rv-accent);
      outline-offset:1px}
    [data-testid="stChatInput"] textarea {font-size:1.05rem}
    @media(max-height:800px){.rv-nav-label{padding-top:.22rem}[class*="st-key-nav_"] button{min-height:1.7rem}}
    .st-key-rv-navigation details {border:0;background:transparent}
    .st-key-rv-navigation summary {min-height:2.6rem;padding-inline:.62rem;border-radius:6px}
    .st-key-rv-navigation summary p {font-weight:580}
    .st-key-rv-navigation details[open] summary {color:var(--rv-accent)}
    .st-key-rv-navigation details [data-testid="stExpanderDetails"] {padding:.12rem 0 .35rem .9rem}
    .st-key-rv-navigation details [class*="st-key-nav_"] button {min-height:2.12rem}
    .st-key-rv-navigation details [class*="st-key-nav_"] button p {font-size:.94rem}
    .st-key-rv-navigation :is(button,summary):hover {background-color:var(--rv-surface)}
    .st-key-rv-navigation [data-testid="stBaseButton-primary"] {color:var(--rv-accent)!important}
    .st-key-x_project_bar {border-top:1px solid var(--rv-line);padding-top:.75rem}
    [data-testid="stMainBlockContainer"] :is(h1,h2) {padding-block:.25rem .5rem;font-weight:650}
    .st-key-rv-home-kpis {border-block:1px solid var(--rv-line);padding:.4rem 0}
    .st-key-rv-home-kpis [data-testid="stMetricValue"] {font-size:1.7rem}
    .st-key-rv-home-kpis [data-testid="stColumn"] + [data-testid="stColumn"] {border-left:1px solid var(--rv-line)}
    @media(prefers-reduced-motion:no-preference){
      [data-testid="stButton"] button, .st-key-rv-navigation summary {transition:background-color .14s ease,color .14s ease}
    }
    @media(max-width:640px){
      [data-testid="stMainBlockContainer"] {padding-inline:1rem}
      [data-testid="stHeading"] h1 {font-size:1.6rem}
      [data-testid="stHeading"] h2 {font-size:1.4rem}
      .st-key-rv-home-kpis [data-testid="stHorizontalBlock"] {
        display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:.55rem;
      }
      .st-key-rv-home-kpis [data-testid="stColumn"] {width:auto;min-width:0}
      .st-key-rv-home-kpis [class*="st-key-rv-kpi-"] {padding-inline:.55rem}
      .st-key-rv-home-kpis [data-testid="stMetricValue"] {font-size:1.4rem}
      [class*="st-key-nav_"] button {min-height:2.45rem}
    }
    </style>""")


def initialize_theme():
    """Run after page rendering, avoiding navigation during lazy library imports."""
    # Use documented embed_options theme URLs, not Streamlit's private storage.
    # Only our presentation preference is read/written; no application data.
    st.html(r"""<script>(()=>{
    const u=new URL(window.location.href);
    const modes=u.searchParams.getAll('embed_options');
    const explicit=modes.includes('light_theme')?'light':modes.includes('dark_theme')?'dark':null;
    let saved=null;try{saved=localStorage.getItem('rail_vehicle_theme');}catch(e){}
    const theme=explicit||(saved==='light'?'light':'dark');
    const tokens=__THEME_TOKENS__;
    for(const [name,value] of Object.entries(tokens[theme])){
      document.documentElement.style.setProperty('--rv-'+name,value);
    }
    try{localStorage.setItem('rail_vehicle_theme',theme);}catch(e){}
    if(!explicit){
      u.searchParams.append('embed_options',theme+'_theme');
      // Streamlit already paints the configured palette on a fresh installation.
      // Keep the current document and its live widgets when the palette matches.
      const app=document.querySelector('[data-testid="stApp"]');
      const rgb=app && getComputedStyle(app).backgroundColor.match(/^rgb\((\d+),\s*(\d+),\s*(\d+)\)$/);
      const current=rgb ? (.2126*rgb[1]+.7152*rgb[2]+.0722*rgb[3] > 127?'light':'dark') : null;
      if(current!==theme){window.location.replace(u.href);return;}
    }
    document.documentElement.dataset.railTheme=theme;
    })();</script>""".replace("__THEME_TOKENS__", json.dumps(THEME_TOKENS)), unsafe_allow_javascript=True)


RESUME_PARAM = "rail_resume"


def theme_url(mode, page):
    if mode not in {"light", "dark"}:
        raise ValueError("Invalid presentation theme")
    return "?" + urlencode({"embed_options": mode+"_theme", "rail_page": page, RESUME_PARAM: "1"})


def page_title(title, subtitle="", *, primary=False):
    with st.container(gap=None):
        (st.title if primary else st.header)(title)
        if subtitle:
            st.caption(subtitle)


def source_caption(*, fictional=False, emphasize_monitoring=False):
    """Label data provenance without implying live monitoring or safety status."""
    if fictional:
        st.caption("数据来源：内置虚构演示 · 不代表实际车辆")
    elif emphasize_monitoring:
        with st.container(key="rv-review-source", gap=None):
            st.caption("数据来源：本地导入的历史数据 · **非实时监测**")
    else:
        st.caption("数据来源：本地导入的历史数据 · 非实时监测")


def render_synthetic_badge():
    st.badge(SYNTHETIC_BADGE, color="orange")


def workflow_caption(text):
    """Provide consistent, compact workflow guidance across pages."""
    st.caption(text)


def kpi(column, label, value, detail):
    with column.container(border=False, key="rv-kpi-"+label, gap=None):
        st.metric(label, value)
        st.caption(detail)


def status_label(text):
    st.html(f'<span class="rv-status">{escape(text)}</span>')


def empty_state(text):
    st.info(text)


def chart_container(key=None):
    return st.container(border=False, key=key)


def data_table(rows, **kwargs):
    kwargs.setdefault("hide_index", True)
    kwargs.setdefault("width", "stretch")
    frame = rows if isinstance(rows, pd.DataFrame) else pd.DataFrame(rows)
    columns = {key: st.column_config.Column(label, help=help_text)
               for key, (label, help_text) in TABLE_HEADERS.items() if key in frame.columns}
    columns.update(kwargs.pop("column_config", {}) or {})
    # ColumnConfig supports a single format per column. A Styler gives Streamlit
    # per-cell display values while it sends the original numeric data for sorting.
    return st.dataframe(frame.style.format(format_number), column_config=columns, **kwargs)


def action_button(label, **kwargs):
    return st.button(label, **kwargs)


def navigate(page, **settings):
    current = st.session_state.get("navigation_page")
    if current != page:
        if page == COPILOT:
            from rail_vehicle.recording_review import bind_review
            bind_review(st.session_state, current, settings)
        if current in BATCH_VIEWS:
            st.session_state["rail_analysis_inputs"] = analysis_inputs()
        if page in BATCH_VIEWS:
            st.session_state.update(st.session_state.get("rail_analysis_inputs", {}))
        if current == COMPARISON:
            st.session_state["rail_comparison_inputs"] = {
                key: value for key, value in st.session_state.items()
                if key == "comparison_vehicle_id" or key.startswith("comparison_batch_ids_")
            }
        if page == COMPARISON:
            st.session_state.update(st.session_state.get("rail_comparison_inputs", {}))
        from rail_vehicle.analysis_context import queue_navigation
        queue_navigation(st.session_state, page, explicit=bool(
            set(settings) - {ANALYSIS_MODE, "workbench_analysis_source"}))
    st.session_state.update(settings)
    st.session_state["navigation_page"] = page


def analysis_inputs():
    prefixes = ("dynamics_", "demo_dynamics_", "analysis_start_", "analysis_end_",
                "history_sampling_", "demo_sampling_")
    fields = {"workbench_analysis_source", "analysis_threshold", "demo_analysis_threshold", "analysis_replay_scope",
              "anomaly_review_event", "anomaly_review_fingerprint", *REVIEW_WIDGET_KEYS}
    return {key: value for key, value in st.session_state.items()
            if key in fields or key.startswith(prefixes)}


def record_analysis(kind, selection, count, *, fictional=False, metadata=None):
    """Session-only real execution record. Never write analysis history to SQLite."""
    fingerprint_fields = [kind, selection] if metadata is None else [kind, selection, metadata]
    identity = hashlib.sha256(json.dumps(fingerprint_fields, sort_keys=True, default=str).encode()).hexdigest()
    records = st.session_state.get("recent_analysis_records", [])
    if any(row["fingerprint"] == identity for row in records):
        return
    row = dict(fingerprint=identity, 分析类型=kind, 数据点数=count,
               来源="虚构演示" if fictional else "历史数据",
               完成时间=datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC"))
    if metadata is not None:
        row["metadata"] = metadata
    st.session_state["recent_analysis_records"] = [row, *records][:8]


HOME = "平台首页"
ANALYSIS = "运行分析"
ANOMALIES = "异常检测"
COMPARISON = "批次对比"
REPORT = "分析报告"
DATA_PAGES = ("车辆参数", "CSV 数据导入")
DEMO_DATA = "统计与异常演示"
BATCH_VIEWS = (ANALYSIS, ANOMALIES, REPORT, DEMO_DATA)
BOGIE = "三维转向架仿真"
AI = "AI 智能分析中心"
COPILOT = "RailVehicle Copilot"
AI_ASSISTANT_LABEL = "AI 助手"
ADVANCED_PAGES = ("演示中心", "动态运行驾驶舱", "多车辆运行对比", "机器学习异常检测")
ANALYSIS_MODE = "workbench_analysis_mode"


SIMULATION = "动力学仿真"
TWIN = "数字孪生工作台"
VALIDATION = "工程验证中心"
MEASUREMENTS = "实测数据实验室"
CONDITION = "车辆状态监测"
PROGNOSTICS = "悬挂健康研究"
FAULT_DIAGNOSTICS = "车辆—轨道故障诊断"
VIRTUAL_SENSORS = "虚拟传感器与实时孪生"
SUSPENSION_CONTROL = "悬挂控制实验室"
LINKED = "联动分析"
_WORKSPACE = ((HOME, "工作台首页", "space_dashboard"),
              (DATA_PAGES[0], "车辆管理", "train"), (DATA_PAGES[1], "数据导入", "upload_file"))
_ENGINEERING = ((BOGIE, "三维转向架", "view_in_ar"), (SIMULATION, SIMULATION, "experiment"),
                (TWIN, "数字孪生", "hub"), (COPILOT, AI_ASSISTANT_LABEL, "forum"), (REPORT, REPORT, "description"))
_REVIEW = ((ANOMALIES, "阈值超限复核", "warning"), (LINKED, LINKED, "timeline"),
           (COMPARISON, COMPARISON, "compare_arrows"), ("振动与平稳性分析", "振动与频谱", "waves"),
           (AI, "AI 证据解读", "fact_check"))
_SPECIALTY = ((DEMO_DATA, "虚构数据分析", "science"), *zip(ADVANCED_PAGES, ADVANCED_PAGES,
              ("school", "speed", "compare", "model_training")))


def render_navigation(public, on_select=navigate):
    analysis = (DEMO_DATA, "虚构数据分析", "monitoring") if public else (ANALYSIS, ANALYSIS, "monitoring")
    validation = () if public else ((MEASUREMENTS, MEASUREMENTS, "sensors"), (CONDITION, CONDITION, "monitor_heart"),
                                    (PROGNOSTICS, PROGNOSTICS, "science"),
                                    (FAULT_DIAGNOSTICS, FAULT_DIAGNOSTICS, "troubleshoot"),
                                    (VIRTUAL_SENSORS, VIRTUAL_SENSORS, "sensors"),
                                    (SUSPENSION_CONTROL, SUSPENSION_CONTROL, "experiment"),
                                    (VALIDATION, VALIDATION, "verified"))
    catalog = (*_WORKSPACE, analysis, *_ENGINEERING, *validation, *_REVIEW)
    items = {row[0]: row for row in catalog}
    if public:
        for private in (*DATA_PAGES, COMPARISON):
            items.pop(private, None)
    groups = (
        ("数据中心", "database", (*DATA_PAGES, MEASUREMENTS)),
        ("运行与复核", "monitoring", (analysis[0], ANOMALIES, COMPARISON, "振动与平稳性分析", LINKED)),
        ("三维实验室", "view_in_ar", (BOGIE, SIMULATION, SUSPENSION_CONTROL)),
        ("智能运维", "monitor_heart", (CONDITION, TWIN, VIRTUAL_SENSORS, PROGNOSTICS, FAULT_DIAGNOSTICS)),
        ("成果中心", "folder_open", (REPORT, AI, VALIDATION)),
    )
    specialty = _SPECIALTY[1:] if public else _SPECIALTY
    allowed = set(items) | {row[0] for row in specialty}
    aliases = {label: route for route, label, _ in items.values()}
    aliases.update({"分析工作台": DEMO_DATA if public else ANALYSIS, "高级工具": HOME,
                    "车辆与数据": DEMO_DATA if public else DATA_PAGES[0],
                    "综合工作台": HOME, "三维诊断工作台": BOGIE, "AI 分析中心": AI,
                    "同车多批次对比": COMPARISON, "工作台": HOME, "数据管理": DATA_PAGES[1],
                    "三维可视化": BOGIE, "工程 Copilot": COPILOT, "AI Copilot": COPILOT, "AI 智能分析": AI})
    requested = st.session_state.get("navigation_page")
    if requested is None:
        requested = st.query_params.get("rail_page")
    selected = aliases.get(requested, requested)
    if selected not in allowed:
        selected = DEMO_DATA if public else HOME
    if not public and selected == ANALYSIS and st.session_state.get(ANALYSIS_MODE) == "comparison":
        selected = COMPARISON
    st.session_state["navigation_page"] = selected

    def render_rows(rows):
        for route, label, icon in rows:
            st.button(label, icon=f":material/{icon}:", key=f"nav_{route}", width="stretch",
                      type="primary" if route == selected else "tertiary", on_click=on_select, args=(route,))

    with st.sidebar:
        st.html('<div class="rv-brand"><div class="rv-brand-icon" aria-hidden="true"><i></i><i></i><i></i></div>'
                '<div><div class="rv-brand-name">RailVehicle-Lab</div>'
                '<div class="rv-brand-subtitle">车辆工程虚拟实验与智能分析</div></div></div>')
        with st.container(gap="xxsmall", key="rv-navigation"):
            render_rows((items[HOME], items[COPILOT]))
            for label, icon, routes in groups:
                rows = [items[route] for route in routes if route in items]
                if rows:
                    with st.expander(label, icon=f":material/{icon}:", expanded=selected in routes):
                        with st.container(gap="xxsmall"):
                            render_rows(rows)
            with st.expander("专项工具", icon=":material/tune:", expanded=selected in {r[0] for r in specialty}):
                with st.container(gap="xxsmall"):
                    render_rows(specialty)
            with st.container(horizontal=True, gap="xsmall"):
                with st.popover("系统设置", icon=":material/settings:"):
                    st.markdown("**系统设置 · 工作空间外观**")
                    st.html('<div class="rv-themes">' + ''.join(
                        f'<a target="_self" href="{escape(theme_url(mode, selected), quote=True)}">{label}</a>'
                        for mode, label in (("dark", "◐ 深色"), ("light", "◑ 浅色"))) + '</div>')
                    st.caption("切换外观会重载页面。本标签页可恢复单批次筛选；未保存的 AI 解读和未下载的报告需要重新生成。")
                with st.popover("关于", icon=":material/info:"):
                    st.markdown("**RailVehicle-Lab** · 车辆工程虚拟实验与智能分析")
                    st.caption("规则异常、三维结构示意和 AI 辅助解释不能作为故障确诊或运营安全结论。")
            st.caption("● 公开虚构数据演示" if public else "● 本地工作空间")
    return selected
