# RailVehicle-Lab 第三方组件及资料声明

Windows 候选包以 `BUILD-METADATA.json` 记录实际文件。以下列出主要组件的上游许可。随依赖带入的原始许可证、版权通知和原生库授权继续适用。

| 组件 | 许可或使用说明 |
|---|---|
| Streamlit、OpenAI Python SDK、Apache Arrow | Apache-2.0 |
| Plotly.py、jsonschema | MIT |
| SciPy、pandas、scikit-learn、pypdf、websockets | BSD-3-Clause |
| NumPy | BSD-3-Clause，轮子同时包含分别声明的第三方许可 |
| ReportLab | BSD 型许可，详见包内许可通知 |
| Pillow | MIT-CMU，原生库各自保留原许可 |
| certifi | MPL-2.0 |
| PyInstaller | GPL-2.0-or-later，具有上游打包运行时例外 |
| Three.js r180 | MIT，`rail_vehicle/assets/bogie_viewer/vendor/LICENSE` 和 `NOTICE.md` 随资源保留 |
| Python 运行时 | Python Software Foundation 许可和上游依赖通知 |

`bogie.glb` 与 `carbody.glb` 由本仓库 Blender Python 脚本生成。几何采用通用示意尺寸，未导入特定车型 CAD、外部贴图或商标。Blender 是建模工具，便携包不分发 Blender。

CONTACT 模块仅随附可追溯的参考数值摘录，包含来源提交与提取校验值。没有捆绑 CONTACT 求解器、许可证密钥或上游完整试验库。[本项目参考说明](evolution-viii-calibration.md) · [固定版本上游声明](https://github.com/eve70a/CONTACT/blob/5644061ade1b0214e7ce70d780066f630d05f782/LICENSE.md)

竞赛网页的 Three.js 通知保存在 `qoder-sites-demo/vendor/`，线上演示及其素材走独立版本。候选包的上述第三方声明不授予 RailVehicle-Lab 自有源码或模型的许可证。仓库当前没有统一的项目授权文件，正式公开分发前应由项目维护者确认自有内容、素材和依赖的授权范围。
