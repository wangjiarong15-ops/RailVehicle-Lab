"""Build the two-page Windows quick guide using the same CJK fonts as in-app reports."""
import csv
from io import StringIO
from pathlib import Path

from reportlab.lib.colors import HexColor
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen.canvas import Canvas

from rail_vehicle.analysis_report import _font_names
from rail_vehicle.demo_data import demo_csv_content


def build(path):
    regular, bold = _font_names()
    page = Canvas(str(path), pagesize=A4, invariant=1)
    page.setTitle("RailVehicle-Lab V1.0 Final | 快速使用手册")
    page.setAuthor("RailVehicle-Lab")
    width, height = A4
    ink, blue, gray, teal = "#112741", "#145CA9", "#41556F", "#00695F"

    def text(x, y, words, size=11, color=ink, font=regular):
        if page.stringWidth(words, font, size) > width - x - 32:
            raise ValueError(words)
        page.setFont(font, size)
        page.setFillColor(HexColor(color))
        page.drawString(x, height-y, words)

    def header(title, subtitle, number):
        page.setStrokeColor(HexColor("#B7C8D6"))
        page.line(40, height-63, width-40, height-63)
        text(40, 48, "RailVehicle-Lab     /     V1.0 Final", 13, blue, bold)
        text(429, 48, "WINDOWS  x64     /     0" + str(number), 10, gray, "Helvetica-Bold")
        text(40, 108, title, 25, ink, bold)
        text(41, 134, subtitle, 11, gray)
        page.line(40, 60, width-40, 60)
        text(40, 806, "科研教学使用     ·     通用工程示意模型     ·     未经独立台架或实车验证", 10, gray)

    def block(y, n, title, *lines):
        text(40, y, n, 14, blue, "Helvetica-Bold")
        text(73, y, title, 14, ink, bold)
        for i, line in enumerate(lines):
            text(73, y+24+19*i, line, 10.8, gray)

    header("从一次运行记录开始", "先用内置虚构数据走通流程。全部计算在本机运行，无需安装 Python 或 Node.js。", 1)
    block(178, "01", "核验与启动", "对照同名 .sha256 文件核对 ZIP。完整解压到新目录，双击 RailVehicle-Lab.exe。",
          "保留启动窗口。若浏览器没有打开，复制窗口内的本机地址。重复启动会被拦截。")
    block(268, "02", "在数据中心登记一辆演示车", "进入「车辆管理」，新增车辆，编号填 DEMO-001，车型填“虚构教学车”。",
          "在「数据导入」下载虚构演示 CSV，再选择该文件。检查预览、单位和来源后确认导入。",
          "需要自己的运行记录时，请按模板填写时间、车辆编号、速度和横向、垂向加速度。")
    block(379, "03", "定位一次超阈观测", "进入「运行与复核」，选择相同车辆和批次。核对时间窗口，再打开「阈值超限复核」。",
          "记录超阈方向、峰值和 CSV 行号。按区段定位到三维回放，用暂停、逐帧复核原样本。")
    rows = list(csv.DictReader(StringIO(demo_csv_content(0))))
    values = [float(row["lateral_accel"]) for row in rows]
    peak = max(range(len(values)), key=lambda i: abs(values[i]))
    text(73, 465, "虚构演示数据 · 非实际测量", 10, "#984700", bold)
    text(319, 465, "横向加速度（m/s^2）   /   按采样次序", 10, gray)
    page.setStrokeColor(HexColor("#B7C8D6"))
    page.line(73, height-528, 550, height-528)
    page.setStrokeColor(HexColor(teal))
    path_line = page.beginPath()
    for i, value in enumerate(values):
        x, y = 73+477*i/(len(values)-1), height-528+46*value/max(map(abs, values))
        (path_line.lineTo if i else path_line.moveTo)(x, y)
        if i == peak:
            page.setFillColor(HexColor("#B44512"))
            page.circle(x, y, 3.3, fill=1, stroke=0)
    page.drawPath(path_line)
    text(73, 601, f"示例共 {len(values)} 行。橙点为绝对峰值，对应 CSV 第 {peak+2} 行，带符号读数 {values[peak]:g} m/s^2。", 10, teal)
    block(650, "04", "导出与退出", "在「成果中心 → 分析报告」核对批次、阈值和范围，再下载 PDF。",
          "阈值只用于探索。三维示意姿态不能用作部件故障证据。",
          "保存后回启动窗口按 Ctrl+C。只关闭网页，服务会继续运行。")
    page.showPage()

    header("对照阻尼变化与车体振动", "用本地工程工具执行可复算的实验。这里比较教学仿真，不需要上传运行记录。", 2)
    block(176, "01", "输入研究目标", "打开「AI 助手」，输入“研究减振器阻尼下降对车辆振动的影响”。",
          "核对悬挂级别、方向、速度和参数。编辑后先更新计划，再批准本地计算。")
    block(264, "02", "比较三种工况", "查看基线、中间和衰退工况的加速度 RMS、峰值行程与轮重减载。检查工具记录。",
          "确认另一积分器的复算结果。中断、超出模型范围或复算超差时应暂停解释。")
    block(352, "03", "同步回放", "点击「同步回放基线与衰退工况」，选择车体垂向加速度。拖动时间轴或定位峰值。",
          "在虚拟测点查看二系行程与差值曲线。减慢至 0.25× 可以检查局部变化。",
          "播放速度控制时间，姿态倍率仅用于显示。图表、读数和导出使用求解值。")
    block(459, "04", "区分三种信息", "观测与回放中的蓝点保留原时刻和 CSV 行号。没有对应传感器时只显示计算值。",
          "虚拟传感器实验请分别核对仿真真值、估计值与名义参考。缺测不等于零。",
          "回到助手导出研究证据与 PDF。保留工况和模型版本，方便日后复算。")
    text(40, 588, "排查启动与数据问题", 15, ink, bold)
    hints = [
        ("启动失败", r"在解压目录的 PowerShell 运行 .\RailVehicle-Lab.exe --check。"),
        ("找回记录", r"打开 %LOCALAPPDATA%\RailVehicle-Lab。退出后备份整个文件夹。"),
        ("离线使用", "本地研究不需要密钥。在线服务由本人配置，可能产生费用。"),
        ("图形异常", "检查完整解压及浏览器 WebGL。在转向架页可选兼容渲染。"),
        ("升级迁移", "保留旧包。解压到新目录并先用备份副本核对车辆与历史记录。"),
    ]
    for i, (title, line) in enumerate(hints):
        text(40, 620+i*28, title, 10.6, teal, bold)
        text(114, 620+i*28, line, 10.5, gray)
    page.showPage()
    page.save()


if __name__ == "__main__":
    build(Path(__file__).resolve().parents[1] / "docs" / "final" / "USER_GUIDE.pdf")
