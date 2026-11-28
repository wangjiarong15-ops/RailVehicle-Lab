# Evolution XI 工程验收

源码从 Evolution X 的 `95b46bdd` 分支。RC1 构建使用 `5a536bfb`。11 月 28 日核对现有包的 SHA-256 为 `7e747078dbda8eb5d3b1ff79663aba5f808f6e66b3ca000182248e2e61a3ee2f`。本轮在独立分支 `codex/evolution-xi-advanced-simulation` 开发。用户数据、竞赛公网版本及 RC1 包均保留。

## 结构与坐标

通用双轴动力转向架采用一系螺旋弹簧和二系空气弹簧。公开构型依据为 [RDSO 铝合金客车技术规范](https://rdso.indianrailways.gov.in/works/uploads/File/Al_coach_spec_RDSO_CG_B_01_rev01_changes_jan16_upload15days_PRINT.pdf)。本项目沿用教学参数、外形及装配尺寸。缺少制造图、橡胶材料特性和极限行程试验。

Blender 4.5.3 由 `scripts/build_bogie_blender.py` 生成闭端变节距螺簧、登记台阶、与弹簧轴线垂直的支承面，以及带活塞、卷边和夹持边的二系膜片外形。仍有 54 个可定位部件、58 个网格、47,948 个三角面。GLB 从 1,457,452 变为 1,457,688 字节。桌面新资产 SHA-256 为 `0424bf84bbb5cf816269eaa67d4d0d2e848ed1799ffd5e737d1b0d9ca9a9e5c9`。两个应用使用相同的装配与采样契约，各自按发行渠道核对网格摘要。

整车回放调用相同网格中的轮、轴、盘、钳和轴箱，四根轮轴共用缓冲区。通过绕 Z 轴旋转 π，把检查模型负 X、负 Y 的 A 轴和左侧映射到求解器正前、正左。轮对旋转仅施加在轮轴和制动盘上。接触横距按求解半轨距映射，轴箱支承中心维持装配坐标。车体采用收窄端部和拱顶横截面。整车悬挂和连杆仍是两端点驱动的几何示意。精细网格会改善结构辨识，对力学方程与名义车辆参数没有校准作用。

[RC1 工作台](images/evolution-xi/rc1-1366.png) · [XI 相同分辨率工作台](images/evolution-xi/workbench-1366.png) · [拆解](images/evolution-xi/exploded.png) · [剖切](images/evolution-xi/section.png) · [回放](images/evolution-xi/replay.png)。以上为 Edge 页面截图。下列为同一光照、相机和比例导入实际 GLB 得到的 Blender 离线渲染。[一系原模型](images/evolution-xi/primary-rc1.png) · [一系新模型](images/evolution-xi/primary.png) · [空气弹簧](images/evolution-xi/secondary.png) · [轮轨近景](images/evolution-xi/wheel.png)

## 实际研究和复算

工程 Copilot 的“工程研究”可先绑定内置合成数据，预览并批准计划。在得到同工况的两组悬挂结果后，输入“细化试验”，按前一轮响应、行程与减载约束对候选区间插值排序，再对选中的参数做完整求解。“复核候选”在可行前沿按横向 RMS 选择，再改变积分器；可行集为空时返回约束证据。此路径由本机规则与数值结果驱动。云端规划使用模型生成的结构化图，只有模拟协议测试记录。

|实际任务|输出与验收|
|---|---|
|横向异常与悬挂优化|异常区间 → DOP853 对照 → 细化工况 → RK45 复算。基准、候选与细化点的横向 RMS 分别为 0.054596、0.044834、0.047608 m/s²；独立积分器对候选的绝对差约 2.32×10⁻⁷ m/s²。|
|垂向频谱|两批均为 50 Hz 虚构信号，当前批次 Welch 谱峰 5 Hz。|
|多车辆运行质量|两辆独立标识的虚构车辆，各 640 点。按共同速度窗分别计算 RMS，保留每辆车的批次和样本摘要。支持选择历史车辆或同一 CSV 内的另一辆车。|
|轮轨接触误差|核对已登记的 CONTACT 输出及横移留出工况，以面积和压力检验单椭圆斑假设。|
|悬挂参数辨识|合成训练与独立合成验证使用不同响应。归一化 RMSE 分别为 0.01832 和 0.02624。|
|曲线工况多目标优化与三维复核|固定线路、速度、时间网格，变更二系参数。两组响应通过比较契约，可按二系观察位置打开双视窗。两组时间线均为 100 Hz、126 帧。|

六项合计 28 个原始步骤。逐轮暂停、恢复、保存工具结果，再从独立任务重新计算，28 个输出摘要全部相同。记录含计划、实参、积分器、样本来源、摘要、指标和耗时。[六条实际任务记录](engineering-validation/evolution-xi/research.json)

工具结果持久化增加有界解压和完整压缩帧检查。长任务每次续租会把已消耗的计算时间写回 SQLite，重启时保留此前的成本。版本化资料可按章节、行、公式与表格检索，引用按指定工程及归档版本解析，逐段对照原文件。历史缺乏来源或三维几何的资料不可用于确诊部件故障。

## 数值依据与限制

31 自由度方程及悬挂、轮轨力的定义见[既有模型推导](evolution-v-wheel-rail.md)。本轮把静平衡的广义残差按平动和转动分别展示。按相同平直进线状态重新代入方程，由各分量惯性乘加速度得到剩余力和力矩。默认教学工况的总重与八轮静态法向力均为 429.53127 kN，最大分量力残差为 1.60×10⁻¹¹ N，力矩残差为 2.55×10⁻¹⁰ N·m。

对半椭球 Hertz 压力场积分得到法向载荷 2Ap₀/3。使用公开 CONTACT 数值算例的网格接触面积、峰压和斑面法向力，居中左轮的平均压/峰压为 0.57224。椭球积分给出 11,646.54 N，参考值为 9,997 N，相差 +16.50%。网格面积和离散峰值均有误差。此对照可以检查压力场假设，尚不能确定切线刚度偏差的单一成因。固定指数关系给出的约 −11.05% 斜率差仍保留，整车继续使用原名义参数。[固定版本 CONTACT 原输出](https://github.com/eve70a/CONTACT/blob/5644061ade1b0214e7ce70d780066f630d05f782/testbank/contact_mbench.ref_out)

## 资源生命周期和性能

软件为 Streamlit 1.67.0，本机 Edge 无头实测，1366×768，单转向架保持播放、相同场景每种渲染器采样约 25 s，再切页卸载 30 次。帧时来自画布捕获的视频帧回调；显示器扫描输出、GPU 时间和专用显存需独立仪器或性能分析器测量。

|后端与版本|p50 / p95 / p99 帧时，ms|绘制调用|首次→第 30 次卸载后节点数|首次→第 30 次回收后堆，MB|
|---|---:|---:|---:|---:|
|Radeon 610M，RC1|5.6 / 16.6 / 22.3|157|2,971 → 22,134|31.20 → 39.95|
|Radeon 610M，XI|5.6 / 11.2 / 16.8|165|1,979 → 1,791|32.12 → 35.22|
|SwiftShader，RC1|33.4 / 50.2 / 55.7|32|2,588 → 22,975|31.13 → 39.56|
|SwiftShader，XI|33.4 / 50.2 / 61.1|32|2,268 → 1,883|31.06 → 34.82|

每帧 47,974 个三角面，含场景辅助几何。单次实验不足以从波动中推断普遍加速。软件渲染 p99 较本次 RC1 对照更高。两种后端在第 30 次卸载后都回到 3 个文档，JS 堆仍有约 3–4 MB 漂移。

仅给 Three.js 异步加载和销毁添加生命周期管理后，30 次切页仍有两万多个节点。隔离的五次切页实验定位到宿主 React Aria 的 CSS transition 登记 Map，仍从已移除的原生 details 节点强引用 19 个布局包装节点。安装的 Streamlit 会在控件变为 stale 时过渡折叠面板边框。仅对该边框去掉 CSS 过渡，保留原生开合、键盘和三维动画，再取样，这条强引用路径消失。相同五次试验末次延迟回收后，车辆管理与三维之间的节点数由 3,519 降至 1,021。

在边框修复前的 XI 几何候选上，另行完成 1,800.05 s 单视窗连续播放，Radeon 捕获 254,225 帧，p95 为 11.2 ms。30 个分钟观测点的 JS 堆在 52.7–82.9 MB 间。两个实验分别覆盖长时播放和卸载；仍需长时双视窗、独立显存和真实生产负载观测。[RC1 明细](engineering-validation/evolution-xi/baseline.json) · [最终 30 轮明细](engineering-validation/evolution-xi/final.json) · [连续播放](engineering-validation/evolution-xi/soak.json) · [修复前保留路径](engineering-validation/evolution-xi/retention-paths.json) · [修复后保留路径](engineering-validation/evolution-xi/retention-after.json)

## 软件回归与便携运行

构建冻结前通过 804 项 pytest 测试、325 个子测试，耗时 199.52 s。加入垂向能量基准后的全量回归为 805 项和 325 个子测试，耗时 225.52 s，失败 0。Python 编译、JavaScript 语法、五组跨语言 CSV 对照及两套 GLB 的装配清单均通过。Node 加载实际 GLB 核查四轴装配、左轮位置、夹钳和资源释放。独立 Edge 单转向架流程验证播放、暂停、拖动、选中、异常定位及模型缺失和损坏时的回退。双视窗通过数据协议检查，本轮双视窗实机专项未取得验收记录。

冻结提交 `40e73ba6` 构建出的 Windows x64 ZIP 为 172,386,790 字节（164.40 MiB），比 RC1 增加 31,247 字节。压缩文件的 SHA-256 为 `7e711320af2ef77f07a2bc6a2f5d0cf71515ffd44f41f4a3b22061355d544d72`，构建清单中的 8,184 个文件逐项校验通过。按压缩字节统计，主要来源为 EXE、PyArrow 和 SciPy。项目产物位于 `dist/Evolution-XI/verified/`。本轮未发布公网版本。

从带空格和中文的目录解压 ZIP 后，在隔离用户目录下实际启动 EXE。Edge 完成资料归档、重启恢复、模拟采集断线与刷新恢复，以及从动力学页面携带当前工况执行 DOP853 和 RK45。两次计算的横向 RMS 差为 1.98×10⁻⁷ m/s²，过程中云端请求为零。导出的 1 页中文 PDF 经文本提取与渲染核查，包含模型来源、两组求解器、工程单位、容差核对及证据编号。验收脚本现在会恢复进程级 PATH 和隔离参数，支持在同一 PowerShell 会话中连续运行。[构建及本机证据摘要](engineering-validation/evolution-xi/portable.json) · [EXE 工程研究页面](images/evolution-xi/exe-solver.png) · [报告样本](engineering-validation/evolution-xi/example-simulation.pdf) · [独立设备清单](windows-rc2.md)

在解压后的 EXE 中随同工况复算还验证了单视窗整车。将默认缓和曲线工况拖至输出帧 225，读取圆整前的三维状态，与独立排队执行的同配置 DOP853 结果逐值比对。两侧首轮法向力均一致，分别为 48,159.7243 N 和 60,005.2314 N。截图标注求解时刻 2.25 s、车体里程 35.20 m，曲线游标和视窗使用同一采样点。[整车曲线通过实拍](images/evolution-xi/vehicle-curve.png)

浅色工作台分别检查了视觉放大及桌面缩放后的有效布局宽度。在 1670×939 CSS 像素、1.15 像素比下实际重排，核对右侧研究栏完整落在可视范围内；项目选择的截图等待顶部上下文标题完成更新。[浅色桌面实拍](images/evolution-xi/exe-light.png)

用 RC1 冻结版数据层生成虚构车辆和两份 CSV 批次，再用 SQLite 一致性备份恢复到新文件。RC2 初始化两次后，1 辆车、2 个批次、240 行采样的逐行内容摘要全部一致，外键及完整性检查通过。原数据库摘要保持一致。[迁移与恢复实测](engineering-validation/evolution-xi/migration.json)

### 整车垂向能量核查

在双轨水平、平顺、左右对称的条件下，单独施加 8 mm 车体垂向初位移。第二个工况同时将首轮对提高到初始静压入量的两倍，使轮轨出现脱离和恢复。使用实际 31 自由度右端函数，分别用 DOP853、RK45 积分 1 s。单独计算动能、重力势能、含预载与限位的悬挂弹性能及单侧 Hertz 储能，并对全部垂向阻尼器的耗散功率积分。该核查针对没有横向运动或外部激励功的对称子空间。

|工况|DOP853 释放能量|耗散功与能量下降的绝对差|两积分器最大车体垂移差|
|---|---:|---:|---:|
|持续接触|37.30658 J|2.50×10⁻¹⁰ J|4.42×10⁻¹⁵ m|
|前轮初始脱离后恢复|50.49588 J|1.24×10⁻⁵ J|8.72×10⁻¹² m|

接触恢复工况中，2,001 点耗散积分的偏差为 2.01×10⁻⁴ J，达不到设定的相对容差。使用相同的微分方程与积分容差，以 8,001 点积分耗散功后达到目标。两种求解器都检出 130 个首轮对脱离采样并恢复接触。四次运行均未发现正向能量跳变。完整曲线工况的能量核算仍需加入线路激励、重力投影和规定前进速度所做的功。[可执行基准](../scripts/check_vertical_energy.py) · [两工况与四次求解记录](engineering-validation/evolution-xi/energy-release.json)

### 剩余验收

- 台架及实车采集、独立无 Python 的 Windows 设备和真实云端协议仍需外部条件。完整车体净空、制造尺寸及悬挂受载形变缺少测量依据。
- 安全回归覆盖 32 MiB 结果解压上限、原文引用内容、跨项目隔离、异常云协议、工作进程终止后预算恢复、ZIP 隐私文件拒绝和便携密钥配置隔离。便携服务绑定回环地址。源码环境的 `pip check` 通过，ZIP 包含 50 个名称含 license 或 copying 的文件。第三方依赖供应链、许可证逐条合规及面向公网的访问控制尚需专项评审。
- 下一轮优先复测硬件双视窗连续回放与显存，采集同一接触位置的多载荷参考，最后用独立 Windows 机器验证未签名 EXE 的启动、退出及历史项目恢复。

## 复跑

在项目根目录用项目虚拟环境运行：

```powershell
python -m pytest -q
python -m scripts.validate_bogie_glb
python -m scripts.build_phase8_contract
node scripts/check_phase8_contract.mjs
node scripts/check_wheelrail_assembly.mjs
python -m scripts.check_evolution_xi_research research-output.json
python -m scripts.check_vertical_energy energy-output.json
python -m scripts.run_browser_checks --suite model --output tmp/xi-check
python -m scripts.benchmark_viewer tmp/xi-check/render.json --cycles 30
```

Edge 脚本使用本机 Playwright 与 Edge，依赖位置见 [浏览器运行工具](../scripts/run_browser_checks.py)。CPU 装配检查使用 Node 24 的模块解析钩子。Blender 后台导出命令见[生成脚本](../scripts/build_bogie_blender.py)；使用 `scripts/render_bogie_review.py -- 输入.glb 新目录` 可在相同相机下生成四张离线对照图。
