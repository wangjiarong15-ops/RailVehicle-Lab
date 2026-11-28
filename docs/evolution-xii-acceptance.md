# Evolution XII 发布验收

2026-11-29，本机交付 **V1.0 RC3 Windows x64**。独立无 Python Windows 设备、真实台架与实车数据、真实云模型及正式分发授权仍待验收。工程边界见[功能矩阵](evolution-xii-finalization.md)。

## 源码与发布边界

| 项目 | 实际核对结果 |
|---|---|
| 开发基线 | `codex/evolution-xi-advanced-simulation`，本地与远程均为 `374cca7e839954eb7bf89d76f89ce9f50415cd43` |
| Windows RC2 冻结源码 | `40e73ba6b1ce3dded5a843df1589cd33c626ca64` |
| XII 便携包冻结源码 | `ec7e9d8e32df6a3fe5845d41513dd2e4d143eb5d`，构建前后追踪文件干净 |
| 主分支整合 | 远程 `main` 为 `2baa10a62fba7ec9c3c8d6baddde1d6dd2bea921`，是冻结源码祖先。候选源码增加 169 个提交。建议在收尾分支通过 PR 审查后整合 |
| 竞赛基线 | `qoder-sites-demo/` 与 `docs/qoder-competition/` 对照本机 `rc1` 标签无差异。公网部署保持原状 |
| 历史产物 | 本机已复核独立 RC1、RC2 ZIP 与各自 SHA-256 一致。用户数据库及历史产物保持原位 |

## 实际验证

- **全量 pytest**通过 827 项及 325 个子测试，失败 0。Python 编译、60 个非 vendored JavaScript 源文件语法、Git 差异检查、五组 Python/JavaScript 固定 CSV 契约和 54 部件 GLB 验证通过。
- **真实 Edge**使用隔离虚构数据通过 9 组源码流程。包括 1366×768 和 1920×1080 深浅主题各 18 条导航，以及两主题 390 px 宽各 9 条基础移动路由。覆盖导入和非法文件、传感器版本和证据、分析窗口重启恢复、联动工具栏和 PDF、19/31 自由度场景、整车静态和动态装配、项目/采集恢复。模拟云端以回环提供器验证按轮授权、限流、重试、流式证据和取消。
- **数值复算**在持续轮轨接触和接触脱离恢复两组虚构自由释振工况核对能量与 DOP853/RK45 一致性。两种积分器的最大车体垂移差均小于 1×10⁻⁸ m。CONTACT 已知偏差保留，整车名义参数未调整。[垂向复算数据](engineering-validation/evolution-xii/vertical-energy.json) · [CONTACT 边界](evolution-xi-simulation.md)
- **解压 EXE**通过 `--check`、两个独立进程的本机健康检查和正常退出。备份恢复到另一隔离目录后，1 辆虚构车、2 个批次、240 行采样的逐行摘要一致，SQLite 完整性和外键通过。Edge 重新读取已归档任务、加载整车 GLB、验证程序化回退、运行同配置 DOP853 和独立 RK45、导出 PDF。本次进程 PATH 仅保留 System32，未继承外部 Python 路径、云授权或原用户配置。[解压验收明细](engineering-validation/evolution-xii/extracted-exe.json)
- **历史数据库**另用 RC2 冻结数据层生成新的虚构旧库，备份后由 RC3 EXE 初始化和重启两次。车辆、批次、运行记录的逐行摘要保持一致，原库副本保持原样。[RC2 迁移实测](engineering-validation/evolution-xii/rc2-migration.json)
- **PDF**在从 EXE 导出的 1 页中文报告上核对布局、证据行和两种积分方法。DOP853 与 RK45 横向 RMS 差为 1.9803×10⁻⁷ m/s²。真实云端调用数为 0。
- **渲染与资源**在 Radeon 610M 的 Edge WebGL 下，以真实播放按钮重复回放，单、双视窗各运行 180 秒，捕获 26,659 / 23,347 帧，p95 帧间隔 11.2 / 11.3 ms，p99 为 16.7 / 22.3 ms。卸载并请求回收后分别留 3 个文档，JS 堆约 29.86 / 29.49 MB。该结果是虚构工况的本机抽样，独立显存和长时生产负载仍待验证。[单、双视窗观测明细](engineering-validation/evolution-xii/render-soak.json)
- **安全与来源**`pip check` 通过。PyPI 通告查询超时后用 OSV 完成 68 个环境包版本查询，0 个已知通告，本地可编辑项目跳过。扫描 164 个包内应用文本资源及受限文件名，发现 0 项匹配，ZIP 内有 51 个许可或声明文件。通告覆盖不含原生二进制的独立漏洞分析。[第三方说明](THIRD_PARTY_NOTICES.md) · [文件和资产校验摘要](engineering-validation/evolution-xii/portable-manifest.json)

## 便携交付物

| 字段 | 值 |
|---|---|
| 本机目录 | `dist/Evolution-XII/verified/` |
| ZIP | `RailVehicle-Lab-V1.0-RC3-Windows-x64.zip` |
| 大小 | 172,505,965 字节（164.51 MiB） |
| SHA-256 | `27a14e3de2952046d51df4ae1c0b907ed8f9804bc4fc1ccd1dacad9a2c9811de` |
| 清单与验证 | 包内 `BUILD-METADATA.json` 含 8,190 项记录；解压后逐项校验通过 |
| 自身签名 | 未签名候选，SHA-256 用于一致性核查 |

本机重建使用冻结提交、Windows x64 Python 3.13.15 与 PyInstaller 6.22.3，在空路径运行 `packaging/build_portable.ps1 -Rc3 -OutputRoot <新目录>`，再用 `packaging/package_portable.py` 生成 ZIP。包内说明、版本元数据和 SHA-256 供独立公测核对。[构建环境版本清单](engineering-validation/evolution-xii/build-environment.json) · [Windows 快速入门](windows-rc3.md)

## 实际运行截图

[EXE 工作台](images/evolution-xii/workbench-1366.png) · [联动分析](images/evolution-xii/linked-1920.png) · [整车装配调试](images/evolution-xii/assembly-1920.png) · [解压 EXE 的轮轨复算](images/evolution-xii/wheelrail-exe.png)

## 待正式 V1.0 复核

独立设备验收需要无 Python 的 Windows 10/11 x64 电脑及普通用户，至少覆盖下载校验、中文路径、断网、抢占端口、重复启动、退出、持久化和报告。真实模型验收需合法配置、明确的费用授权与脱敏数据。工程物理验证需台架和实车记录。应用公开分发前还应确认项目内容授权并制定 Windows 签名策略。本机一次验收在页面快速切换时记录过 Streamlit 已卸载 fragment 日志，测试流与数据恢复均通过，仍可随独立设备反馈复查。
