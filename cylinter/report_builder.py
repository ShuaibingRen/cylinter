"""HTML 审查报告生成工具。

提供统一的 HTML 模板、base64 图像嵌入和报告组装功能。
每个模块负责生成自己的 matplotlib 图表，ReportBuilder 负责将图表
嵌入到标准化的 HTML 模板中。
"""

import base64
import io
import logging
import os
import re
from datetime import datetime
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)


class ReportBuilder:
    """HTML 审查报告生成工具。

    提供统一的 HTML 模板、base64 图像嵌入和报告组装功能。
    每个模块负责生成自己的 matplotlib 图表，ReportBuilder 负责将图表
    嵌入到标准化的 HTML 模板中。
    """

    def __init__(self, report_dir: str, module_name: str):
        """初始化报告构建器。

        Args:
            report_dir: 报告输出目录
            module_name: 模块名称（用于文件命名和标题）
        """
        self.report_dir = report_dir
        self.module_name = module_name
        self._sections: List[dict] = []

    def add_section(
        self, title: str, content: str = "", figures: Optional[list] = None
    ):
        """添加报告章节。

        Args:
            title: 章节标题
            content: HTML 文本内容
            figures: matplotlib Figure 对象列表
        """
        encoded_figures: List[str] = []
        if figures:
            for fig in figures:
                encoded_figures.append(self.figure_to_base64(fig))

        self._sections.append(
            {
                "title": title,
                "content": content,
                "figures": encoded_figures,
            }
        )

    def add_parameter_table(self, params: Dict[str, Any]):
        """添加参数摘要表格。

        将参数字典渲染为 HTML 表格并作为一个章节添加到报告中。

        Args:
            params: 参数字典，键为参数名，值为参数值
        """
        if not params:
            return

        rows = ""
        for key, value in params.items():
            escaped_key = _escape_html(str(key))
            escaped_value = _escape_html(str(value))
            rows += (
                f"<tr><td>{escaped_key}</td>"
                f"<td>{escaped_value}</td></tr>\n"
            )

        table_html = (
            '<table class="param-table">\n'
            "<thead><tr><th>参数</th><th>值</th></tr></thead>\n"
            f"<tbody>\n{rows}</tbody>\n"
            "</table>"
        )

        self._sections.append(
            {
                "title": "参数摘要",
                "content": table_html,
                "figures": [],
            }
        )

    def figure_to_base64(self, fig) -> str:
        """将 matplotlib Figure 转换为 base64 编码的 PNG 字符串。

        转换完成后关闭 Figure 以防止内存泄漏。

        Args:
            fig: matplotlib Figure 对象

        Returns:
            base64 编码的 PNG 图像字符串（不含 data URI 前缀）
        """
        import matplotlib.pyplot as plt

        buf = io.BytesIO()
        fig.savefig(buf, format="png", bbox_inches="tight", dpi=150)
        buf.seek(0)
        encoded = base64.b64encode(buf.read()).decode("utf-8")
        buf.close()
        plt.close(fig)
        return encoded

    def build(self) -> str:
        """组装并写入最终 HTML 文件，返回文件路径。

        如果 report_dir 不存在则自动创建。

        Returns:
            生成的 HTML 文件的绝对路径
        """
        os.makedirs(self.report_dir, exist_ok=True)

        safe_name = _sanitize_filename(self.module_name)
        filename = f"{safe_name}_report.html"
        filepath = os.path.join(self.report_dir, filename)

        html = self._render_html()

        with open(filepath, "w", encoding="utf-8") as f:
            f.write(html)

        logger.info("Report generated: %s", filepath)
        return filepath

    def _render_html(self) -> str:
        """渲染完整的 HTML 文档。

        Returns:
            完整的 HTML 字符串
        """
        timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        escaped_module = _escape_html(self.module_name)

        sections_html = ""
        for section in self._sections:
            sections_html += self._render_section(section)

        return _HTML_TEMPLATE.format(
            module_name=escaped_module,
            timestamp=timestamp,
            sections=sections_html,
        )

    def _render_section(self, section: dict) -> str:
        """渲染单个章节的 HTML。

        Args:
            section: 章节数据字典

        Returns:
            章节 HTML 字符串
        """
        escaped_title = _escape_html(section["title"])

        figures_html = ""
        for encoded in section["figures"]:
            figures_html += (
                '<div class="figure">'
                f'<img src="data:image/png;base64,{encoded}" '
                f'alt="{escaped_title}" />'
                "</div>\n"
            )

        return (
            '<div class="section">\n'
            f"<h2>{escaped_title}</h2>\n"
            f'{section["content"]}\n'
            f"{figures_html}"
            "</div>\n"
        )


def _sanitize_filename(name: str) -> str:
    """将字符串转换为安全的文件名。

    移除或替换文件系统不允许的字符。

    Args:
        name: 原始名称

    Returns:
        安全的文件名字符串
    """
    # 替换不安全字符为下划线
    safe = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name)
    # 去除首尾空白和点
    safe = safe.strip(" .")
    return safe if safe else "unnamed"


def _escape_html(text: str) -> str:
    """对文本进行 HTML 转义。

    Args:
        text: 原始文本

    Returns:
        转义后的文本
    """
    return (
        text.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
        .replace("'", "&#x27;")
    )


_HTML_TEMPLATE = """<!DOCTYPE html>
<html lang="zh">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>CyLinter Report - {module_name}</title>
<style>
  * {{
    margin: 0;
    padding: 0;
    box-sizing: border-box;
  }}
  body {{
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto,
                 "Helvetica Neue", Arial, sans-serif;
    line-height: 1.6;
    color: #333;
    background-color: #f8f9fa;
    padding: 20px;
  }}
  .container {{
    max-width: 1200px;
    margin: 0 auto;
    background-color: #fff;
    border-radius: 8px;
    box-shadow: 0 2px 4px rgba(0, 0, 0, 0.1);
    padding: 30px;
  }}
  h1 {{
    color: #2c3e50;
    border-bottom: 3px solid #3498db;
    padding-bottom: 10px;
    margin-bottom: 5px;
    font-size: 1.8em;
  }}
  .timestamp {{
    color: #7f8c8d;
    font-size: 0.9em;
    margin-bottom: 25px;
  }}
  .section {{
    margin-bottom: 30px;
    padding: 20px;
    background-color: #fdfdfd;
    border: 1px solid #e9ecef;
    border-radius: 6px;
  }}
  h2 {{
    color: #2980b9;
    margin-bottom: 15px;
    font-size: 1.4em;
    border-bottom: 1px solid #eee;
    padding-bottom: 8px;
  }}
  .figure {{
    text-align: center;
    margin: 15px 0;
  }}
  .figure img {{
    max-width: 100%;
    height: auto;
    border: 1px solid #ddd;
    border-radius: 4px;
  }}
  .param-table {{
    width: 100%;
    border-collapse: collapse;
    margin: 10px 0;
  }}
  .param-table th,
  .param-table td {{
    padding: 10px 15px;
    text-align: left;
    border: 1px solid #dee2e6;
  }}
  .param-table th {{
    background-color: #f1f3f5;
    font-weight: 600;
    color: #495057;
  }}
  .param-table tr:nth-child(even) {{
    background-color: #f8f9fa;
  }}
  .param-table tr:hover {{
    background-color: #e9ecef;
  }}
  .footer {{
    text-align: center;
    color: #adb5bd;
    font-size: 0.85em;
    margin-top: 30px;
    padding-top: 15px;
    border-top: 1px solid #e9ecef;
  }}
</style>
</head>
<body>
<div class="container">
  <h1>CyLinter Report: {module_name}</h1>
  <div class="timestamp">生成时间: {timestamp}</div>
  {sections}
  <div class="footer">
    Generated by CyLinter ReportBuilder
  </div>
</div>
</body>
</html>
"""
