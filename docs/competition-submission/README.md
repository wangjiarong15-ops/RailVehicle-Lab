# Qoder 高校创造力大赛提交包

参赛对象为 Qoder Sites 的静态网页，源码目录为 `qoder-sites-demo/`。公网部署为 RC1 基线 `95ccd2a0` 加 P1 冷启动守卫与工程成果展示版（首屏交互工作台、一键 60 秒工程演示、31 自由度离线求解成果页），发布代码基线 `9410f6fe`。完整 Python 版与 Windows RC3 用于独立工程交付。

- [可直接编辑的作品帖](entry-post.md)
- [三分钟解说词与录屏安排](three-minute-script.md)
- [Qoder 过程证据、评委问答与提交清单](reviewer-kit.md)
- [架构图](architecture.svg) · [最终工程验收](../project-final-release.md)
- 真实 Edge 截图 · [公网首页](screenshots/public-home.png) · [公网回放与行号](screenshots/public-replay.png) · [公网测点与三维](screenshots/public-sensors.png) · [本地异常回放](screenshots/rc1-local-replay.png)

作品入口为 [RailVehicle-Lab 在线版](https://railvehicle-bogie-d1j7uxpvtu6.qoder.zone/)。登录天池后核对 [赛事与投稿入口](https://tianchi.aliyun.com/competition/entrance/532536/introduction) 的最新公告。公开赛事介绍列出的投稿截止为 **2026 年 11 月 30 日 18:00（北京时间）**。

投稿前由队员补全作品帖的自我介绍，确认报名、实名认证、学生认证和既有项目衍生版资格。在天池赛题页论坛发布作品帖，按实际页面要求附截图、Qoder 过程证明和录屏链接，并保存帖子地址。团队信息与原始 Qoder 会话截图由本人提供并按需脱敏。

公网冷启动缺陷已修复并部署：模型加载完成前切换构件、测点或工况页不再抛出空对象异常，[部署与验证记录](public-deploy-p1.json) 给出发布标识、逐资源对照与浏览器结果。原 RC1 公网文件已完整备份，可逐字节回滚。剩余的非阻塞项为测试运行页 `tests/index.html` 未声明图标造成的 `/favicon.ico` 404，只影响该页图标，不影响任何功能页，交付冻结期内仅记录不改动。
