# Evolution XI 实测接入与工程验证

## 基线和现有能力

开发从已记录的 `1d7b55cb` 开始，使用 `codex/evolution-xi-real-world-validation`。未纳入 Qoder 工作树和 QA 缓存。已有组件的复用和边界如下。

| 能力 | 软件依据 | 验证边界 |
| --- | --- | --- |
| 31 自由度轮轨模型 | `nonlinear_vehicle.py` 定义车体及前后构架各五自由度、四轮对各四自由度。常规 DOP853，独立积分器模式 RK45 | 积分器对照核对相同方程的数值结果。现有接触与悬挂假设需外部实测验证 |
| 数字孪生与辨识 | `twin_workflow.py`、`twin_data.py`、`twin_identification.py` 已处理采样与数值估计 | 无同车、同传感器位置和已知输入时，不拟合实车参数 |
| 三维与 Copilot | 已有 54 部件 GLB、数值回放和证据驱动分析 | 无可信坐标时保留位置声明，不把加速度映射为直接测得的位移、转角或车辆状态 |
| 公开基准 | `validation_center.py` 支持共同时间窗比较，`assets/contact_validation/contact-reference.json` 保留 CONTACT 参考，另有 Manchester 和 Huddersfield 目录 | CONTACT/Numerical 与整车实测验证分开，现有接触基准无法替代同工况车辆实测 |

## 公开数据清单

| 来源 | 发布信息与适用性 |
| --- | --- |
| [Rail-VIVID](https://huggingface.co/datasets/saluslab/Rail-VIVID) · [数据论文](https://doi.org/10.1038/s41597-026-07555-y) | CC BY 4.0。Class 230 全尺寸轻型列车，1.4 km 线路、20 次运行。带时钟同步的车载加速度、GNSS 与图像。仓库约 114 GB，单次加速度 CSV 约 121 MB，可按 AtoB_20_1 一类行程下载。原始频率、列单位和各测点应按论文和该行程的发布说明核对 |
| [DR-Train](https://zenodo.org/records/5816232) · [数据论文](https://doi.org/10.1038/s41597-019-0148-9) | 两台匹兹堡轻轨车辆的运营动态响应，包含车厢和中央转向架测点，与 GPS 对应。仓库 MAT 压缩包 138.8 GB，未下载全包。适合按车辆、测量轴和所选历次数据开展独立对照 |
| [OnboardEU 1.0.0](https://zenodo.org/records/16368240) · [IMU 元数据](https://zenodo.org/records/16368240/files/metadata_imu.toml?download=1) | DLR、AIT 与 i4M 的运营车载 IMU/GNSS 记录。CC BY 4.0。HDF5 主文件 13,459,744 字节，官方 MD5 `fde3cb0b0ce70c574eef0c225897eb88`。车辆坐标纵、横、垂向加速度使用 m/s²，时间单位 s。定位软件输出的速度和位置属于估计 |
| [印度尼西亚全尺寸客车 v3](https://data.mendeley.com/datasets/jc2rszd2vj/3) | CC BY 4.0。1,067 mm 轨距运营客车，最高约 100 km/h，包含车厢地板振动及同步工况下的结构应变与声学记录。分立采集设备可能各有时钟，车体建模验证前须读取数据字典、校准和时钟信息 |

## 实验入口与复现

从「实测数据实验室」上传 UTF-8 CSV 与 [来源清单](engineering-validation/measurement-manifest.example.json)。时间列用秒，通道列登记可追溯的测量，加速度输入支持 m/s² 与 g，转换采用 9.80665 m/s²/g。可留空加速度单元格。记录保持原行序。频域分析要求连续、无缺测、无倒序及无重复时刻，时距偏差须在 1% 内；已登记标称频率时，也核对估计频率的偏差。报告可按原文件行号回查，输入文件与分析参数分别保留 SHA-256。

1. **车载振动频谱**。选取固定长度的连续窗口，先看原始加速度、RMS 与峭度，再查看 Hann FFT、Welch PSD 与 STFT。对同一窗口选择多个已经登记的通道，按实际位置与方向讨论差异。若启用滤波，记录带通边界，区分处理前后的证据编号。时频图是 STFT 幅值。
2. **二系悬挂敏感性**。保留同一实测窗口作为量级背景，用现有 31 自由度模型以同一模型速度计算名义参数和二系刚度扰动，核对各自的参数、证据编号和响应曲线。讨论车体、构架或传感器上的测量是否相当，以及不同轨道输入会怎样改变响应。
3. **实测与模型对照边界**。检查同车质量/悬挂参数、载荷、运行路线、轨道激励、测点位置与姿态、时钟起点和频带。位置或激励无法核对时，只列可追溯的实测与教学仿真统计量；无共同输入及对齐时间时，点对点 RMSE、MAE、拟合精度和不确定性结论均待验证。

PDF 包含所选记录的真实计算曲线、频域可用时的 PSD、来源、许可、采样质量及证据编号。「在 AI 助手中核查实验摘要」可携带当前窗口的计算指标和证据编号，供本地查阅。摘要独立于云端对话请求。练习用于科研教学和辅助分析，不能直接用于铁路运营决策。

## OnboardEU 本次核验

原始文件匹配发布者的 MD5，SHA-256 为 `3ed11194813ed77e0ff1b3cab72dbbcc9a8d2cc35f1701f9d54b326ffde9216b`。发布记录包含 52 个单独行程。用 Python 环境的可选工具 h5py 3.16.0 运行以下命令。本项目可直接运行导出的 CSV 和 JSON，便携端无需 h5py。

从 [Zenodo 下载原始 HDF5](https://zenodo.org/records/16368240/files/onboardeu_001.h5?download=1)。转换脚本核对原文件大小、SHA-256、加速度单位及坐标系，再从所选行程导出三轴加速度和来源清单。行程零点对应原文件该行程第一条记录，导出 CSV 第 2 行对应 HDF5 组的索引 0。

```powershell
python scripts/prepare_onboardeu_measurement.py onboardeu_001.h5 output --journey 0
python scripts/prepare_onboardeu_measurement.py onboardeu_001.h5 output --journey 3
```

| 行程 | 核验值 |
| --- | --- |
| `journey_00/IMU` | 4,830 行，约 48.99 秒，中位时间间隔推算 98.5689 Hz，最大相对时距偏差约 0.00235%。设备标称频率未核实。横向原始 RMS 0.277823 m/s²，去均值 RMS 0.190218 m/s²，Welch 主峰 2.40647 Hz。直接周期图的主峰约 2.42851 Hz，两种估计的窗长和频率分辨率不同 |
| `journey_03/IMU` | 4,839 行，最大相对时距偏差约 85.98%。系统保留时域结果，停用整窗频域结果。横向原始 RMS 0.357793 m/s² |

独立的 Python 标量平方求和与两段记录三轴的 NumPy RMS 一致。对 8 Hz 合成解析基准，验证了 RMS、峰值、Pearson 峭度、FFT 幅值、Welch 谱积分和 STFT 峰。实测垂向信号的原始 RMS 含静态分量，分析振动幅值时应明示去均值或滤波设置。教学模型在 20 m/s下，基线和二系横向刚度 1.2 倍工况的横向 RMS 分别为 0.0695517 和 0.0732924 m/s²。这些样本来自既有求解器，不代表 OnboardEU 车辆。

## 软件验收和未覆盖范围

- Python 全量回归通过 864 项测试和 328 个子测试。JavaScript 和 Python 编译检查通过。
- Edge 158 实测流程覆盖两段记录的导入、横向 FFT、PSD、STFT、实测 PDF 下载、31 自由度二系刚度对照、AI 助手本地证据交接和不规则时距频域拦截。
- 原有 Edge 回归以隔离虚构数据核对 76 行范围和 1.2 m/s² 阈值，覆盖运行分析、仿真返回、三维异常定位、AI 助手、PDF 生成、SQLite 存储及刷新与重启恢复。测试选择器与页面的「行」单位文案同步，仍要求精确 76 行。
- Windows x64 便携包由干净源码 `a20756e9969de57976766486044a410dac19556c` 构建，沿用项目 Beta 渠道。ZIP 为 172,615,368 字节，SHA-256 为 `81e89c3b2d08dc4cab10651ff17bbb18deef253cbe96d5bdc515f841d7ce5318`。校验并解压到含中文及空格的目录后，通过 EXE 自检、实际启动、Edge 实测流程、退出和二次启动。测试从 EXE 环境移除 Python 路径；独立无 Python Windows 电脑仍待验收。
- 实验室本次分析及 AI 助手摘要保存在当前应用会话。跨会话复现使用 CSV、来源清单、分析行号和设置。实测摘要属于本地证据查看，现有模型规划及云端对话的工具目录未扩充。
- 同工况定量误差、物理参数辨识、三维真实测点映射、实测姿态恢复和双视窗同步验证，需要可核验测点坐标、车辆模型参数、轨道输入和可对齐时钟。OnboardEU 本次采用的记录支持振动统计及频谱分析。
