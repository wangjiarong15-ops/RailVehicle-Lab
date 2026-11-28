"""Display precision, table labels and provenance labels shared by the UI and exports."""

from decimal import Decimal
import math
from numbers import Integral, Real

from pandas import NA, NaT


SYNTHETIC_BADGE = "虚构演示数据 · 非实际测量"
SYNTHETIC_SOURCES = frozenset({
    "demo", "demonstration", "synthetic", "simulated", "虚构试验", "内置虚构演示",
    "内置虚构数据", "内置虚构批次", "合成频谱双批次", "合成数据", "虚构工程演练",
    "虚构演示", "合成验证记录",
})


def is_synthetic(source):
    return isinstance(source, str) and source in SYNTHETIC_SOURCES


def is_synthetic_batch(batch):
    from rail_vehicle.analysis_history import source_kind

    return is_synthetic(source_kind(batch.get("source_kind"), batch.get("engineering_json")))


def format_number(value):
    """Render display values at four significant digits without changing the input."""
    if value is None or value is NA or value is NaT:
        return "—"
    if isinstance(value, bool) or not isinstance(value, (Real, Decimal)):
        return str(value)
    if not isinstance(value, Integral) and not math.isfinite(value):
        return "—"
    magnitude = abs(value)
    if magnitude < 1e-9:
        return "0"
    if magnitude < 1e-3 or magnitude > 1e6:
        return f"{value:.3e}"
    # Rendering the rounded significant digits as fixed point keeps 1,000,000
    # and other in-range magnitudes out of scientific notation.
    return format(Decimal(f"{value:.4g}"), "f")


# Keys belong to calculation outputs and must remain stable in CSV/JSON.
TABLE_HEADERS = {
    "samples": ("样本数", "参与该行指标计算的有效样本数量。"),
    "rmse": ("均方根误差(RMSE)", "残差平方的平均值再开平方，与原通道单位相同。"),
    "mae": ("平均绝对误差(MAE)", "各样本残差绝对值的平均值，与原通道单位相同。"),
    "peak_abs": ("峰值(绝对值)", "绝对残差的最大值，与原通道单位相同。"),
    "correlation": ("相关系数", "观测与计算序列的 Pearson 线性相关系数。序列无变化时可能为空。"),
    "pairs": ("配对样本数", "成功配对并用于比较的样本数。"),
    "rmse_m_s2": ("均方根误差(RMSE)（m/s²）", "加速度残差平方的平均值再开平方。"),
    "mae_m_s2": ("平均绝对误差(MAE)（m/s²）", "加速度残差绝对值的平均值。"),
    "peak_abs_error_m_s2": ("峰值(绝对值)（m/s²）", "加速度绝对残差的最大值。"),
    "pearson_r": ("相关系数", "参考与观测序列的 Pearson 线性相关系数。"),
    "start_s": ("开始时间（s）", "窗口首个样本在公共相对时间轴上的位置。"),
    "end_s": ("结束时间（s）", "窗口末个样本在公共相对时间轴上的位置。"),
    "rms": ("均方根", "数值平方的平均值再开平方，单位与对应通道相同。"),
    "flagged": ("超阈值样本数", "绝对残差超过当前复核阈值的样本数。"),
    "evidence_id": ("证据编号", "用于回查当前计算或记录的稳定编号。"),
    "body_y_peak_mm": ("车体横移峰值（mm）", "车体横向位移绝对峰值。"),
    "roll_peak_mrad": ("侧滚峰值（mrad）", "车体侧滚角响应的绝对峰值。"),
    "body_y_rms_m_s2": ("车体横向加速度均方根（m/s²）", "车体横向加速度的均方根。"),
    "body_z_rms_m_s2": ("车体垂向加速度均方根（m/s²）", "车体垂向加速度的均方根。"),
    "body_rms_m_s2": ("车体垂向加速度均方根（m/s²）", "车体垂向加速度的均方根。"),
    "body_peak_m_s2": ("车体垂向加速度峰值（m/s²）", "车体垂向加速度的绝对峰值。"),
    "primary_peak_mm": ("一系行程峰值（mm）", "一系悬挂相对位移的绝对峰值。"),
    "secondary_peak_mm": ("二系行程峰值（mm）", "二系悬挂相对位移的绝对峰值。"),
    "primary_travel_peak_mm": ("一系行程峰值（mm）", "相对起始位置的一系悬挂最大行程。"),
    "secondary_travel_peak_mm": ("二系行程峰值（mm）", "相对起始位置的二系悬挂最大行程。"),
    "secondary_y_peak_mm": ("二系横向行程峰值（mm）", "二系悬挂横向相对位移的绝对峰值。"),
    "wheel_unloading": ("相对静载减载率", "相对于静态轮重的最大减载比例。"),
    "wheel_normal_min_kn": ("最小法向轮重（kN）", "所有轮位和输出时刻中的最小法向轮重。"),
    "wheel_normal_max_kn": ("最大法向轮重（kN）", "所有轮位和输出时刻中的最大法向轮重。"),
    "tread_y_over_q": ("踏面横向力与法向力比值", "有载踏面处横向力绝对值与法向力比值的最大值。"),
    "tread_lateral_peak_kn": ("踏面横向力峰值（kN）", "有载踏面横向力的绝对峰值。"),
    "flange_proxy_peak_kn": ("轮缘约束力峰值（kN）", "简化轮缘约束作用力绝对峰值。"),
    "separated_samples": ("接触脱离采样点数", "至少一个轮位失去轮轨法向接触的输出点数。"),
    "saturation_demand_samples": ("超摩擦容量采样点数", "未限幅切向力超过摩擦容量的输出点数。"),
    "linear_limit_samples": ("小蠕滑筛查超限点数", "超过当前模型小蠕滑使用条件的输出点数。"),
    "uncompensated_body_peak_m_s2": ("未平衡横向加速度峰值（m/s²）", "车体位置按线路曲率和超高计算的未平衡横向加速度绝对峰值。"),
    "id": ("编号", "记录的内部编号。"),
    "tool": ("工具", "执行计算或检索所调用的工具。"),
    "depends_on": ("依赖步骤", "当前工具运行前所需完成的步骤。"),
    "device_id": ("设备编号", "接入协议登记的设备标识。"),
    "serial": ("序列号", "设备或传感器的登记序列号。"),
    "status": ("状态", "记录的当前状态。"),
    "source": ("来源", "数据或计算结果声明的来源。"),
    "unit": ("单位", "该字段按源记录声明的计量单位。"),
    "channel": ("通道", "记录或统计对应的测量通道。"),
    "device": ("设备编号", "接入协议登记的设备标识。"),
    "sign": ("轴向符号", "将设备轴方向转换到登记测量轴的符号。"),
    "gain": ("标定增益", "登记的比例校正系数。"),
    "bias": ("标定偏置", "登记的零点校正偏置。"),
    "clock_offset_us": ("时钟偏差（μs）", "相对于登记时基的时间偏差。"),
    "calibration": ("标定记录", "采集设备声明的标定依据。"),
    "timing": ("时间同步依据", "采集设备登记的时间同步记录。"),
    "parameter": ("参数", "当前结果对应的模型参数。"),
    "body_rms_per_fraction_m_s2": ("车体加速度均方根斜率（m/s²）", "参数单位相对变化引起的车体加速度均方根变化。"),
    "primary_peak_per_fraction_mm": ("一系峰值斜率（mm）", "参数单位相对变化引起的一系行程峰值变化。"),
    "secondary_peak_per_fraction_mm": ("二系峰值斜率（mm）", "参数单位相对变化引起的二系行程峰值变化。"),
    "index": ("序号", "计算或抽样记录的序号。"),
    "speed_multiplier": ("速度倍数", "相对于基准速度的倍数。"),
    "secondary_damping_multiplier": ("二系阻尼倍数", "相对于基准二系阻尼的倍数。"),
    "baseline": ("基准结果", "按基准方案计算的指标。"),
    "candidate": ("候选结果", "按候选方案计算的指标。"),
    "模型离群分数_非概率": ("模型离群分数（非概率）", "模型给出的离群分数。"),
    "时间_UTC": ("时间（UTC）", "原始观测换算到协调世界时的时间。"),
    "速度_kmh": ("速度（km/h）", "当前样本的速度。"),
    "平均速度_kmh": ("平均速度（km/h）", "所选样本的平均速度。"),
    "最大速度_kmh": ("最大速度（km/h）", "所选样本的最高速度。"),
    "横向加速度_ms2": ("横向加速度（m/s²）", "观测样本中的横向加速度。"),
    "垂向加速度_ms2": ("垂向加速度（m/s²）", "观测样本中的垂向加速度。"),
    "横向RMS_ms2": ("横向加速度均方根（m/s²）", "横向加速度的均方根。"),
    "垂向RMS_ms2": ("垂向加速度均方根（m/s²）", "垂向加速度的均方根。"),
    "横向绝对峰值_ms2": ("横向加速度绝对峰值（m/s²）", "横向加速度绝对值的最大值。"),
    "垂向绝对峰值_ms2": ("垂向加速度绝对峰值（m/s²）", "垂向加速度绝对值的最大值。"),
    "登记质量_kg": ("登记质量（kg）", "车辆档案登记的质量。"),
    "首末保留样本跨度_s": ("保留样本跨度（s）", "首个与末个保留样本的时间差。"),
    "间隔中位数_s": ("采样间隔中位数（s）", "相邻采样时刻间隔的中位数。"),
    "最大间隔_s": ("最大采样间隔（s）", "相邻采样时刻间隔的最大值。"),
    "均值_ms2": ("均值（m/s²）", "原始加速度的算术平均值。"),
    "原始RMS_ms2": ("原始加速度均方根（m/s²）", "保留原始均值计算的均方根。"),
    "动态RMS_ms2": ("去均值加速度均方根（m/s²）", "先扣除平均值，再计算均方根。"),
    "去均值RMS_ms2": ("去均值加速度均方根（m/s²）", "先扣除平均值，再计算均方根。"),
    "去均值绝对峰值_ms2": ("去均值绝对峰值（m/s²）", "去均值后信号的绝对峰值。"),
    "频带_Hz": ("频带（Hz）", "频带积分的下限和上限。"),
    "频带RMS_ms2": ("频带加速度均方根（m/s²）", "所选频带内的加速度均方根。"),
    "未加权频带RMS_ms2": ("未加权频带加速度均方根（m/s²）", "对所选频带使用未加权功率谱计算。"),
    "Pearson峭度": ("皮尔逊峭度", "四阶中心矩除以方差平方，正态总体的参照值为 3。"),
    "采样率_Hz": ("采样率（Hz）", "从相邻样本时间间隔估计的每秒采样数。"),
    "baseline_rms_n": ("基准轮重均方根（N）", "基准工况轮重波动的均方根。"),
    "candidate_rms_n": ("候选轮重均方根（N）", "候选工况轮重波动的均方根。"),
    "baseline_min_ratio": ("基准最小轮重比例", "基准工况最低轮重相对于静载的比例。"),
    "candidate_min_ratio": ("候选最小轮重比例", "候选工况最低轮重相对于静载的比例。"),
    "reduction_n": ("轮重波动降幅（N）", "基准轮重波动均方根减去候选值。"),
    "timestamp": ("采样时间", "CSV 中登记的采样时间。"),
    "vehicle_id": ("车辆编号", "CSV 中登记的车辆编号。"),
    "speed_kmh": ("速度（km/h）", "CSV 中登记的速度值。"),
    "lateral_accel": ("横向加速度（m/s²）", "CSV 中登记的横向加速度值。"),
    "vertical_accel": ("垂向加速度（m/s²）", "CSV 中登记的垂向加速度值。"),
}
