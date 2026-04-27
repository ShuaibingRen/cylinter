import os
import sys
import yaml
import logging

import pandas as pd
import numpy as np

from natsort import natsorted

import matplotlib.pyplot as plt
from matplotlib.lines import Line2D
from scipy.stats import norm

from ..utils import (
    ModuleResult, input_check, read_markers, reorganize_dfcolumns,
    sort_qc_report, compute_gmm
)
from ..report_builder import ReportBuilder

logger = logging.getLogger(__name__)


def compute(data, self, config):
    """对每个样本使用 GMM 计算 DNA 强度的上下阈值。

    若 QC Report 中已存在该样本阈值则优先使用。

    Args:
        data: pd.DataFrame，包含所有样本和通道的数据
        self: QC 实例，包含 counterstainChannel、numBinsIntensity 等配置
        config: Config 实例

    Returns:
        ModuleResult，其中：
            params: {sample_name: [lower_cutoff, upper_cutoff], ...}
            review_data: {sample_name: {log_values, bins, n, gmm_model, lower, upper, range}, ...}
    """
    # 读取 QC report
    report_path = os.path.join(self.outDir, 'cylinter_report.yml')
    try:
        qc_report = yaml.safe_load(open(report_path))
        if qc_report is None:
            qc_report = {}
        if ('intensityFilter' not in qc_report
                or qc_report['intensityFilter'] is None):
            qc_report['intensityFilter'] = {}
    except Exception:
        qc_report = {'intensityFilter': {}}

    samples = natsorted(data['Sample'].unique())

    if len(samples) == 0:
        logger.info(
            'Aborting; Single-cell data have not been selected for analysis. '
            'Re-run selectROIs module to select data points.'
        )
        sys.exit()

    params = {}
    review_data = {}

    for sample in samples:
        group = data[data['Sample'] == sample].copy()

        # 避免 log(0) 错误
        log_values = np.log(group[self.counterstainChannel] + 0.001)

        # 计算直方图
        n, bins = np.histogram(
            log_values, bins=self.numBinsIntensity, density=False
        )

        # 数据范围
        rnge = [bins.min(), bins.max()]

        # 将数据转换为 2D 数组以传递给 GMM
        gmm_data = log_values.values.reshape(-1, 1)

        # 使用 GMM 计算阈值
        try:
            comp_lower, comp_upper, gmm_model = compute_gmm(
                data=gmm_data, x_min=rnge[0], x_max=rnge[1]
            )
        except Exception as e:
            logger.warning(
                f'GMM fitting failed for sample {sample}: {e}. '
                'Using 0.5/99.5 percentile fallback.'
            )
            comp_lower = np.percentile(log_values, 0.5)
            comp_upper = np.percentile(log_values, 99.5)
            gmm_model = None

        # 检查 QC Report 中是否已存在该样本的阈值（需求 3.5）
        try:
            existing = qc_report['intensityFilter'][sample]
            lower_cutoff, upper_cutoff = existing[0], existing[1]
            if lower_cutoff is None or upper_cutoff is None:
                lower_cutoff, upper_cutoff = comp_lower, comp_upper
        except (TypeError, KeyError, ValueError, IndexError):
            lower_cutoff, upper_cutoff = comp_lower, comp_upper

        # Override 支持：CLI/YAML 覆盖值优先于 QC Report 和自动计算
        if hasattr(config, 'overrides') and config.overrides is not None:
            ov = config.overrides.get_module_overrides('intensityFilter').get(sample)
            if ov is not None and len(ov) == 2:
                lower_cutoff, upper_cutoff = float(ov[0]), float(ov[1])
                logger.info('intensityFilter: using override for %s: %s', sample, ov)

        params[sample] = [float(lower_cutoff), float(upper_cutoff)]

        # 保存审查数据用于报告生成
        review_data[sample] = {
            'log_values': log_values.values,
            'bins': bins,
            'n': n,
            'gmm_model': gmm_model,
            'lower': float(lower_cutoff),
            'upper': float(upper_cutoff),
            'range': rnge,
        }

    return ModuleResult(
        params=params,
        review_data=review_data,
        metadata={}
    )


def apply(data, params, self, config):
    """使用阈值过滤每个样本数据，移除 DNA 强度超出范围的细胞。

    Args:
        data: pd.DataFrame，输入数据
        params: dict，{sample_name: [lower_cutoff, upper_cutoff], ...}
        self: QC 实例
        config: Config 实例

    Returns:
        pd.DataFrame，过滤后的数据
    """
    # 读取 QC report 并更新
    report_path = os.path.join(self.outDir, 'cylinter_report.yml')
    try:
        qc_report = yaml.safe_load(open(report_path))
        if qc_report is None:
            qc_report = {}
    except Exception:
        qc_report = {}

    if 'intensityFilter' not in qc_report:
        qc_report['intensityFilter'] = {}

    # 将参数写入 QC Report
    for sample, cutoffs in params.items():
        qc_report['intensityFilter'][sample] = [
            float(cutoffs[0]), float(cutoffs[1])
        ]

    # 排序并写入 QC report
    qc_report_sorted = sort_qc_report(
        qc_report, module='intensityFilter', order=None
    )
    with open(report_path, 'w') as f:
        yaml.dump(qc_report_sorted, f, sort_keys=False, allow_unicode=False)

    # 创建 intensity 输出目录
    intensity_dir = os.path.join(self.outDir, 'intensity')
    if not os.path.exists(intensity_dir):
        os.makedirs(intensity_dir)

    # 过滤数据
    idxs_to_drop = {}
    samples = natsorted(data['Sample'].unique())

    for sample in samples:
        if sample not in params:
            continue

        group = data[data['Sample'] == sample]
        lower_cutoff, upper_cutoff = params[sample]

        # 如果上下阈值相同，选择所有数据点
        if lower_cutoff == upper_cutoff:
            logger.info(f'All data points selected for sample {sample}.')
            lower_cutoff = np.log(group[self.counterstainChannel] + 0.001).min()
            upper_cutoff = np.log(group[self.counterstainChannel] + 0.001).max()
        else:
            logger.info(
                f'Applying cutoffs ({lower_cutoff:.3f}, '
                f'{upper_cutoff:.3f}) to sample {sample}'
            )

        log_intensity = np.log(group[self.counterstainChannel] + 0.001)

        # 找出超出范围的细胞
        data_to_drop = group[
            (log_intensity < lower_cutoff) | (log_intensity > upper_cutoff)
        ]

        if not data_to_drop.empty:
            data_to_drop = data_to_drop.copy()
            data_to_drop['handle'] = (
                data_to_drop['CellID'].map(str) + '_' + data_to_drop['Sample']
            )
            idxs_to_drop[sample] = data_to_drop['handle']
        else:
            idxs_to_drop[sample] = pd.Series(dtype=str)

    # 创建唯一 ID 列
    data = data.copy()
    data['handle'] = data['CellID'].map(str) + '_' + data['Sample']

    # 汇总所有需要删除的索引
    total_indices_to_drop = []
    for k, v in idxs_to_drop.items():
        total_indices_to_drop.extend(v)

    # 过滤数据
    data = data[~data['handle'].isin(total_indices_to_drop)].copy()

    # 删除临时列
    data.drop(columns='handle', inplace=True)

    return data


def generate_report(review_data, params, report_dir, report_builder=None):
    """生成包含每个样本直方图、GMM 拟合曲线和阈值线的 HTML 报告。

    Args:
        review_data: compute 返回的 review_data
        params: dict，{sample_name: [lower_cutoff, upper_cutoff], ...}
        report_dir: 报告输出目录
        report_builder: ReportBuilder 实例（可选）

    Returns:
        str，生成的 HTML 报告文件路径
    """
    if report_builder is None:
        report_builder = ReportBuilder(
            report_dir=report_dir, module_name='intensityFilter'
        )

    # 添加参数摘要表格
    param_table = {}
    for sample, cutoffs in params.items():
        param_table[sample] = f'[{cutoffs[0]:.4f}, {cutoffs[1]:.4f}]'
    report_builder.add_parameter_table(param_table)

    # 为每个样本生成直方图
    for sample in natsorted(review_data.keys()):
        rd = review_data[sample]
        log_values = rd['log_values']
        bins = rd['bins']
        gmm_model = rd['gmm_model']
        lower = rd['lower']
        upper = rd['upper']
        rnge = rd['range']

        fig, ax = plt.subplots(figsize=(8, 5))
        ax2 = ax.twinx()

        # 绘制直方图
        ax.hist(
            log_values, bins=bins, density=False,
            color='grey', ec='none', alpha=0.75,
            histtype='stepfilled', label='data'
        )

        # 绘制 GMM 拟合曲线
        if gmm_model is not None:
            x = np.linspace(rnge[0], rnge[1], 200)
            for i in range(gmm_model.n_components):
                pdf = (
                    gmm_model.weights_[i]
                    * norm.pdf(
                        x,
                        gmm_model.means_[i, 0],
                        np.sqrt(gmm_model.covariances_[i, 0, 0])
                    )
                )
                ax2.plot(x, pdf, linewidth=1.5, linestyle='--')

        # 绘制阈值线
        ax.axvline(x=lower, c='b', linewidth=2.5, label='lower cutoff')
        ax.axvline(x=upper, c='r', linewidth=2.5, label='upper cutoff')

        ax.set_xlabel('log(DNA Intensity)')
        ax.set_ylabel('Count')
        ax2.set_ylabel('GMM density')
        ax.set_title(f'Sample = {sample}', size=10)

        # 图例
        legend_elements = [
            Line2D([0], [0], color='b', linewidth=2.5,
                   label=f'lower = {lower:.4f}'),
            Line2D([0], [0], color='r', linewidth=2.5,
                   label=f'upper = {upper:.4f}'),
        ]
        ax.legend(handles=legend_elements, prop={'size': 9}, loc='best')

        fig.tight_layout()

        report_builder.add_section(
            title=f'Sample: {sample}',
            content=f'Lower cutoff: {lower:.4f}, Upper cutoff: {upper:.4f}',
            figures=[fig]
        )

    return report_builder.build()


# 顶层入口函数
def intensityFilter(data, self, args):
    """intensityFilter 模块入口函数。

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

    # 1. compute：计算 GMM 阈值
    result = compute(data, self, args)

    # 2. apply：使用阈值过滤数据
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

    data = reorganize_dfcolumns(data, markers, self.dimensionEmbedding)

    print()
    print()
    return data
