import os
import yaml
import logging

import numpy as np
import pandas as pd

from ..utils import (
    ModuleResult, input_check, read_markers, reorganize_dfcolumns,
    sort_qc_report
)
from ..report_builder import ReportBuilder

logger = logging.getLogger(__name__)


def compute(data, self, config):
    """对每个抗体通道使用第 1/99 百分位计算对比度范围。

    Args:
        data: pd.DataFrame，包含所有样本和通道的数据
        self: QC 实例，包含 counterstainChannel、markersToExclude 等配置
        config: Config 实例

    Returns:
        ModuleResult，其中 params 为 {channel_name: [contrast_min, contrast_max], ...}
    """
    check, markers_filepath = input_check(self)

    # 读取 marker 元数据
    markers, abx_channels = read_markers(
        markers_filepath=markers_filepath,
        counterstain_channel=self.counterstainChannel,
        markers_to_exclude=self.markersToExclude,
        data=data
    )

    all_channels = [self.counterstainChannel] + abx_channels
    contrast_params = {}

    for channel in all_channels:
        if channel not in data.columns:
            logger.warning(
                f'Channel {channel} not found in data columns, skipping.'
            )
            continue

        channel_data = data[channel].dropna()
        if len(channel_data) == 0:
            logger.warning(
                f'Channel {channel} has no valid data, using defaults [0, 1].'
            )
            contrast_params[channel] = [0, 1]
            continue

        contrast_min = int(np.percentile(channel_data, 1))
        contrast_max = int(np.percentile(channel_data, 99))

        # 确保 min < max
        if contrast_min >= contrast_max:
            contrast_max = contrast_min + 1

        contrast_params[channel] = [contrast_min, contrast_max]

    return ModuleResult(
        params=contrast_params,
        review_data={'channels': all_channels, 'params': contrast_params},
        metadata={'markers': markers, 'abx_channels': abx_channels}
    )


def apply(data, params, self, config):
    """将对比度参数写入 QC Report，数据本身不变（直通返回）。

    Args:
        data: pd.DataFrame，输入数据
        params: dict，{channel_name: [contrast_min, contrast_max], ...}
        self: QC 实例
        config: Config 实例

    Returns:
        pd.DataFrame，与输入完全相同的数据
    """
    # 读取 QC report
    report_path = os.path.join(self.outDir, 'cylinter_report.yml')
    try:
        qc_report = yaml.safe_load(open(report_path))
        if qc_report is None:
            qc_report = {}
    except Exception:
        qc_report = {}

    # 写入 setContrast 参数
    qc_report['setContrast'] = {}
    for channel, limits in params.items():
        qc_report['setContrast'][channel] = [int(limits[0]), int(limits[1])]

    # 确定通道排序
    check, markers_filepath = input_check(self)
    markers, abx_channels = read_markers(
        markers_filepath=markers_filepath,
        counterstain_channel=self.counterstainChannel,
        markers_to_exclude=self.markersToExclude,
        data=data
    )
    channel_order = [self.counterstainChannel] + abx_channels

    # 排序并写入 QC report
    qc_report_sorted = sort_qc_report(
        qc_report, module='setContrast', order=channel_order
    )
    with open(report_path, 'w') as f:
        yaml.dump(qc_report_sorted, f, sort_keys=False, allow_unicode=False)

    # 数据直通返回
    return data


def generate_report(review_data, params, report_dir, report_builder=None):
    """生成包含参数摘要表格的 HTML 报告。

    Args:
        review_data: compute 返回的 review_data
        params: dict，{channel_name: [contrast_min, contrast_max], ...}
        report_dir: 报告输出目录
        report_builder: ReportBuilder 实例（可选，若为 None 则创建新实例）

    Returns:
        str，生成的 HTML 报告文件路径
    """
    if report_builder is None:
        report_builder = ReportBuilder(
            report_dir=report_dir, module_name='setContrast'
        )

    # 构建参数摘要表格
    param_table = {}
    for channel, limits in params.items():
        param_table[channel] = f'[{limits[0]}, {limits[1]}]'

    report_builder.add_parameter_table(param_table)

    return report_builder.build()


# 顶层入口函数
def setContrast(data, self, args):
    """setContrast 模块入口函数。

    内部调用 compute → apply → generate_report。

    Args:
        data: pd.DataFrame，输入数据
        self: QC 实例
        args: Config 实例

    Returns:
        pd.DataFrame，处理后的数据
    """
    print()

    check, markers_filepath = input_check(self)

    # 读取 marker 元数据
    markers, abx_channels = read_markers(
        markers_filepath=markers_filepath,
        counterstain_channel=self.counterstainChannel,
        markers_to_exclude=self.markersToExclude,
        data=None
    )

    # 1. compute：计算对比度参数
    result = compute(data, self, args)

    # 2. apply：写入 QC Report，数据直通
    data = apply(data, result.params, self, args)

    # 3. generate_report：生成 HTML 审查报告
    report_dir = os.path.join(self.outDir, 'reports')
    try:
        report_path = generate_report(
            review_data=result.review_data,
            params=result.params,
            report_dir=report_dir
        )
        logger.info(f'Report generated: {report_path}')
    except Exception as e:
        logger.warning(f'Failed to generate report: {e}')

    # 打印对比度设置
    logger.info('Current channel contrast settings are as follows:')
    for k, v in result.params.items():
        logger.info(f'{k}: {v}')

    data = reorganize_dfcolumns(data, markers, self.dimensionEmbedding)

    print()
    print()
    return data
