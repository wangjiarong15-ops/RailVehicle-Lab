# Project Final · 交付冻结与竞赛准备

核验日期为 2026-11-29（北京时间）。本轮停止功能开发，仅处理验收发现的缺陷和交付材料。

| 交付线 | 版本依据 | 适用范围 |
|---|---|---|
| Python 完整版 | `1.0.0rc3`，发布代码基线 `ec7e9d8e32df6a3fe5845d41513dd2e4d143eb5d` | 车辆、导入、运行与频谱分析、证据、三维、31 自由度动力学和工程研究 |
| Windows x64 候选包 | Windows RC1 冻结源码 `5a536bfb`，RC3 冻结源码 `ec7e9d8e` | RC1 保留历史用途，RC3 是本次验收与交付包 |
| Qoder Sites 竞赛作品 | RC1 基线 `95ccd2a02693550e8a9ad75b4ebe0f730410d675` 加 P1 冷启动守卫，发布代码基线 `8989d8d0` | 浏览器端规则分析、CSV、证据回查及教学三维。独立于 Python、私有服务器和个人 API Key |

开发开始于本地与 GitHub 同步的 `8e4b5edab7af47666bfdd8d87f96f1e6e242c2cf`。该点相对 `main` `2baa10a62fba7ec9c3c8d6baddde1d6dd2bea921` 为 `0 / 170`（`main` 独有 / 收尾分支独有）。本次更新继续在 `codex/evolution-xii-finalization`。进入主分支时应通过比较页审查完整增量、候选包证据和竞赛目录差异，并由维护者批准。参赛部署继续由其独立版本管理。

## 缺陷与门槛

| 优先级 | 状态 | 处理或条件 |
|---|---|---|
| P0 正式发布 | 仍保留 RC3 | 独立无 Python Windows 实机未验收。正式分发授权与签名待维护者确认 |
| P1 在线冷启动 | 已修复并发布到公网 | 模型加载完成前进入检查或教学页会调用空测点对象。局部增加初始化守卫和真实 Edge 回归。2026-11-29 已部署到原 Qoder Sites 站点，公网限速冷启动专项复测 6 次页面切换全部生效、页面异常 0；剩余非阻塞项为 `tests/index.html` 未声明图标导致的 `/favicon.ico` 404，仅记录 |
| P1 赛事资格 | 待用户与官方确认 | 报名、认证、已有工程衍生作品资格及提交规格。真实 Qoder 会话截图和参赛者信息由本人提供 |
| P2 工程外部验证 | 待外部条件 | 实车、台架、真实云端模型和独立显存测量仍有条件限制，CONTACT 已知数值偏差保留 |

## Windows 包和敏感信息

本次只修改静态竞赛版、专项验收脚本及文档，发布包运行时路径与 `v1.0.0-rc3` 一致。沿用 172,505,965 字节的 `dist/Evolution-XII/verified/RailVehicle-Lab-V1.0-RC3-Windows-x64.zip` 和同名校验文件。

`27a14e3de2952046d51df4ae1c0b907ed8f9804bc4fc1ccd1dacad9a2c9811de`

[Windows 快速入门](windows-rc3.md) · [已知局限与逐文件校验](evolution-xii-acceptance.md) · [第三方组件声明](THIRD_PARTY_NOTICES.md)

## 本轮最终验收

- 全量 pytest 在本机 Python 3.13.15 首轮取得 766 项通过、325 个子测试、0 项失败，另有 61 项因 Windows 共享临时目录 `pytest-of-18766` 权限不足在 setup 阶段报错。对这 15 个使用 `tmp_path` 的测试文件以独立 `--basetemp` 复跑，取得 127 项通过、0 错误，合并后 827 项全部通过且失败为 0。交叉语言 CSV 五组夹具、GLB 契约和 JavaScript 语法检查通过。
- Python 完整版在隔离虚构数据上通过 9 组 Edge 流程，覆盖 CSV 与非法数据、采样来源和阈值、频谱、转向架、联动与数字孪生、31 自由度、任务复算与恢复、模拟模型多轮以及 PDF。
- 从解压的 RC3 EXE 重新完成本机正常退出和备份后重启，核对 1 辆车、2 批次及 240 行采样内容，打开三维，实际执行 DOP853 与 RK45 独立复算，导出 PDF。真实云端调用为 0。
- 本地静态在线版经 Edge 通过 56/56 项浏览器单测，三个视口均完成 GLB 与回放检查，另通过慢加载时进入检查、测点和教学页的专项回归。
- 匿名公网在部署后复核（真实输入事件与真实像素）：主页 HTTP 200，站点地址与站点 ID 未变；27 个发布资源中 24 项逐字节一致，3 个 HTML 仅差托管方注入的水印脚本。58 项流程验收通过 55 项、页面 JS 异常 0，未通过的 2 项同源于测试运行页 `/favicon.ico` 404，1 项为脚本等待不足（专项复测加长等待后状态正确）。浏览器单元测试 56/56。限速冷启动下 6 次页面切换全部生效、页面异常 0，原公网可复现的空测点异常已消除。部署前 RC1 的对照记录与逐字节回滚备份保留。[部署与公网验证](competition-submission/public-deploy-p1.json) · [RC1 资源对照](competition-submission/public-assets.json) · [匿名评委路径](competition-submission/public-judge.json)

## 交付材料

[竞赛提交包](competition-submission/README.md)汇总投稿、过程追溯、技术架构、截图、解说词和评委问答。原 [12 项历史文档](qoder-competition/README.md) 作为冻结证据保留。作品帖须经本人核对，论坛投稿及账号认证由本人完成。
