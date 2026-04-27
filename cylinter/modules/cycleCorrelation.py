import os
import re
import sys
import yaml
import logging

import numpy as np
import pandas as pd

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
    """对每个样本使用 GMM 计算 DNA 周期比率的上下阈值。

    计算 log10(counterstainChannel / dna_cycle_i) 比率，
    对最后一个周期比率使用 GMM 拟合并计算阈值。
    若 QC Report 中已存在该样本阈值则优先使用。

    Args:
        data: pd.DataFrame，包含所有样本和通道的数据
        self: QC 实例，包含 counterstainChannel、numBinsCorrelation 等配置
        config: Config 实例

    Returns:
        ModuleResult，其中：
            params: {sample_name: [lower_cutoff, upper_cutoff], ...}
            review_data: {sample_name: {ratio_values, bins, n, gmm_model,
                          lower, upper, range, cycle_ratio, last_dna}, ...}
            metadata: {ratios_melt: pd.DataFrame} - 用于 apply 中的过滤
    """
    # 读取 QC report
    report_path = os.path.join(self.outDir, 'cylinter_report.yml')
    try:
        qc_report = yaml.safe_load(open(report_path))
        if qc_report is None:
            qc_report = {}
        if ('cycleCorrelation' not in qc_report
                or qc_report['cycleCorrelation'] is None):
            qc_report['cycleCorrelation'] = {}
    except Exception:
        qc_report = {'cycleCorrelation': {}}

    samples = natsorted(data['Sample'].unique())

    if len(samples) == 0:
        logger.info(
            'Aborting; Single-cell data have not been selected for analysis. '
            'Re-run selectROIs module to select data points.'
        )
        sys.exit()

    # 获取 DNA 通道的基础名称
    dna_moniker = str(
        re.search(r'[^\W\d]+', self.counterstainChannel).group()
    )

    # 获取有序的 DNA 周期列表
    dna_cycles = natsorted(
        data.columns[data.columns.str.contains(dna_moniker)]
    )

    # 计算 DNA 比率
    ratios = pd.DataFrame(
        [np.log10(
            (data[self.counterstainChannel] + 0.001) / (data[i] + 0.001)
        ) for i in dna_cycles]
    ).T

    # 创建比率列头
    unnamed_headers = [
        i for i in ratios.columns if i.startswith('Unnamed')
    ]
    ratio_headers = [
        f'{self.counterstainChannel}/{i}' for i in dna_cycles[1:]
    ]
    ratio_columns = dict(zip(unnamed_headers, ratio_headers))
    ratio_columns[self.counterstainChannel] = (
        f'{self.counterstainChannel}/{self.counterstainChannel}'
    )
    ratios.rename(columns=ratio_columns, inplace=True)
    ratios['sample'] = data['Sample']

    # 融合比率 DataFrame
    ratios_melt = (
        ratios
        .reset_index()
        .melt(
            id_vars=['sample', 'index'],
            var_name='cycle',
            value_name='log10(ratio)'
        )
    )

    # 转换为有序分类并排序
    ratios_melt['sample'] = pd.Categorical(
        ratios_melt['sample'], ordered=True,
        categories=natsorted(ratios_melt['sample'].unique())
    )
    ratios_melt['cycle'] = pd.Categorical(
        ratios_melt['cycle'], ordered=True,
        categories=natsorted(ratios_melt['cycle'].unique())
    )
    ratios_melt = ratios_melt.sort_values(['sample', 'cycle', 'index'])

    # 转换回字符串
    ratios_melt['sample'] = ratios_melt['sample'].astype('str')
    ratios_melt['cycle'] = ratios_melt['cycle'].astype('str')

    params = {}
    review_data = {}

    for sample in samples:
        # 隔离样本数据
        group = ratios_melt[ratios_melt['sample'] == sample]

        # 仅使用最后一个周期比率
        cycle_ratio = group['cycle'].unique()[-1]
        cycle_data = group[group['cycle'] == cycle_ratio]
        last_dna = cycle_ratio.split('/')[1]

        ratio_values = cycle_data['log10(ratio)'].values

        # 计算直方图
        n, bins = np.histogram(
            ratio_values, bins=self.numBinsCorrelation, density=False
        )

        # 数据范围
        rnge = [bins.min(), bins.max()]

        # 将数据转换为 2D 数组以传递给 GMM
        gmm_data = ratio_values.reshape(-1, 1)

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
            comp_lower = np.percentile(ratio_values, 0.5)
            comp_upper = np.percentile(ratio_values, 99.5)
            gmm_model = None

        # 检查 QC Report 中是否已存在该样本的阈值（需求 3.5）
        try:
            existing = qc_report['cycleCorrelation'][sample]
            lower_cutoff, upper_cutoff = existing[0], existing[1]
            if lower_cutoff is None or upper_cutoff is None:
                lower_cutoff, upper_cutoff = comp_lower, comp_upper
        except (TypeError, KeyError, ValueError, IndexError):
            lower_cutoff, upper_cutoff = comp_lower, comp_upper

        # Override 支持：CLI/YAML 覆盖值优先于 QC Report 和自动计算
        if hasattr(config, 'overrides') and config.overrides is not None:
            ov = config.overrides.get_module_overrides('cycleCorrelation').get(sample)
            if ov is not None and len(ov) == 2:
                lower_cutoff, upper_cutoff = float(ov[0]), float(ov[1])
                logger.info('cycleCorrelation: using override for %s: %s', sample, ov)

        params[sample] = [float(lower_cutoff), float(upper_cutoff)]

        # 保存审查数据用于报告生成
        review_data[sample] = {
            'ratio_values': ratio_values,
            'bins': bins,
            'n': n,
            'gmm_model': gmm_model,
            'lower': float(lower_cutoff),
            'upper': float(upper_cutoff),
            'range': rnge,
            'cycle_ratio': cycle_ratio,
            'last_dna': last_dna,
        }

    return ModuleResult(
        params=params,
        review_data=review_data,
        metadata={'ratios_melt': ratios_melt}
    )


def apply(data, params, self, config, ratios_melt=None):
    """使用阈值过滤每个样本的数据，移除 DNA 周期比率超出范围的细胞。

    Args:
        data: pd.DataFrame，输入数据
        params: dict，{sample_name: [lower_cutoff, upper_cutoff], ...}
        self: QC 实例
        config: Config 实例
        ratios_melt: pd.DataFrame，compute 返回的 ratios_melt（可选，
                     若未提供则重新计算）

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

    if 'cycleCorrelation' not in qc_report:
        qc_report['cycleCorrelation'] = {}

    # 将参数写入 QC Report
    for sample, cutoffs in params.items():
        qc_report['cycleCorrelation'][sample] = [
            float(cutoffs[0]), float(cutoffs[1])
        ]

    # 排序并写入 QC report
    qc_report_sorted = sort_qc_report(
        qc_report, module='cycleCorrelation', order=None
    )
    with open(report_path, 'w') as f:
        yaml.dump(qc_report_sorted, f, sort_keys=False, allow_unicode=False)

    # 创建 cycles 输出目录
    cycles_dir = os.path.join(self.outDir, 'cycles')
    if not os.path.exists(cycles_dir):
        os.makedirs(cycles_dir)

    # 如果未提供 ratios_melt，重新计算
    if ratios_melt is None:
        dna_moniker = str(
            re.search(r'[^\W\d]+', self.counterstainChannel).group()
        )
        dna_cycles = natsorted(
            data.columns[data.columns.str.contains(dna_moniker)]
        )
        ratios = pd.DataFrame(
            [np.log10(
                (data[self.counterstainChannel] + 0.001)
                / (data[i] + 0.001)
            ) for i in dna_cycles]
        ).T
        unnamed_headers = [
            i for i in ratios.columns if i.startswith('Unnamed')
        ]
        ratio_headers = [
            f'{self.counterstainChannel}/{i}' for i in dna_cycles[1:]
        ]
        ratio_columns = dict(zip(unnamed_headers, ratio_headers))
        ratio_columns[self.counterstainChannel] = (
            f'{self.counterstainChannel}/{self.counterstainChannel}'
        )
        ratios.rename(columns=ratio_columns, inplace=True)
        ratios['sample'] = data['Sample']
        ratios_melt = (
            ratios
            .reset_index()
            .melt(
                id_vars=['sample', 'index'],
                var_name='cycle',
                value_name='log10(ratio)'
            )
        )
        ratios_melt['sample'] = pd.Categorical(
            ratios_melt['sample'], ordered=True,
            categories=natsorted(ratios_melt['sample'].unique())
        )
        ratios_melt['cycle'] = pd.Categorical(
            ratios_melt['cycle'], ordered=True,
            categories=natsorted(ratios_melt['cycle'].unique())
        )
        ratios_melt = ratios_melt.sort_values(
            ['sample', 'cycle', 'index']
        )
        ratios_melt['sample'] = ratios_melt['sample'].astype('str')
        ratios_melt['cycle'] = ratios_melt['cycle'].astype('str')

    # 过滤数据
    samples = natsorted(data['Sample'].unique())
    idxs_to_drop = {}

    for sample in samples:
        if sample not in params:
            continue

        # 隔离样本数据
        group = ratios_melt[ratios_melt['sample'] == sample]

        # 仅使用最后一个周期比率
        cycle_ratio = group['cycle'].unique()[-1]
        cycle_data = group[group['cycle'] == cycle_ratio]

        lower_cutoff, upper_cutoff = params[sample]

        # 如果上下阈值相同，选择所有数据点
        if lower_cutoff == upper_cutoff:
            logger.info(f'All data points selected for sample {sample}.')
            lower_cutoff = cycle_data['log10(ratio)'].min()
            upper_cutoff = cycle_data['log10(ratio)'].max()
        else:
            logger.info(
                f'Applying cutoffs ({lower_cutoff:.3f}, '
                f'{upper_cutoff:.3f}) to sample {sample}'
            )

        # 获取超出阈值范围的数据索引
        idxs = list(
            cycle_data['index'][
                (cycle_data['log10(ratio)'] < lower_cutoff)
                | (cycle_data['log10(ratio)'] > upper_cutoff)
            ]
        )

        idxs_to_drop[sample] = idxs

    # 汇总所有需要删除的索引
    indices_to_drop = set()
    for k, v in idxs_to_drop.items():
        for idx in v:
            indices_to_drop.update(set([idx]))

    # 过滤数据
    data = data.loc[~data.index.isin(indices_to_drop)]

    return data


def generate_report(review_data, params, report_dir, report_builder=None,
                    counterstain_channel=None):
    """生成包含每个样本直方图、GMM 拟合曲线和阈值线的 HTML 报告。

    Args:
        review_data: compute 返回的 review_data
        params: dict，{sample_name: [lower_cutoff, upper_cutoff], ...}
        report_dir: 报告输出目录
        report_builder: ReportBuilder 实例（可选）
        counterstain_channel: 对比染色通道名称（用于图表标签）

    Returns:
        str，生成的 HTML 报告文件路径
    """
    if report_builder is None:
        report_builder = ReportBuilder(
            report_dir=report_dir, module_name='cycleCorrelation'
        )

    # 添加参数摘要表格
    param_table = {}
    for sample, cutoffs in params.items():
        param_table[sample] = f'[{cutoffs[0]:.4f}, {cutoffs[1]:.4f}]'
    report_builder.add_parameter_table(param_table)

    # 为每个样本生成直方图
    for sample in natsorted(review_data.keys()):
        rd = review_data[sample]
        ratio_values = rd['ratio_values']
        bins = rd['bins']
        gmm_model = rd['gmm_model']
        lower = rd['lower']
        upper = rd['upper']
        rnge = rd['range']
        cycle_ratio = rd['cycle_ratio']
        last_dna = rd['last_dna']

        fig, ax = plt.subplots(figsize=(8, 5))
        ax2 = ax.twinx()

        # 绘制直方图
        ax.hist(
            ratio_values, bins=bins, density=False,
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

        # 构建标签
        channel_label = counterstain_channel or ''
        xlabel = f'$Log_{{10}}$({channel_label}/{last_dna})'
        ax.set_xlabel(xlabel)
        ax.set_ylabel('Count')
        ax2.set_ylabel('GMM density')
        ax.set_title(
            f'Sample={sample}  {xlabel}',
            size=10
        )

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
            content=(
                f'Cycle ratio: {cycle_ratio}<br>'
                f'Lower cutoff: {lower:.4f}, Upper cutoff: {upper:.4f}'
            ),
            figures=[fig]
        )

    return report_builder.build()


# 顶层入口函数
def cycleCorrelation(data, self, args):
    """cycleCorrelation 模块入口函数。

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
    ratios_melt = result.metadata.get('ratios_melt')
    data = apply(data, result.params, self, args, ratios_melt=ratios_melt)

    # 3. generate_report：生成 HTML 审查报告
    report_dir = os.path.join(self.outDir, 'reports')
    try:
        report_path = generate_report(
            review_data=result.review_data,
            params=result.params,
            report_dir=report_dir,
            counterstain_channel=self.counterstainChannel
        )
        logger.info(f'Report generated: {report_path}')
    except Exception as e:
        logger.warning(f'Failed to generate report: {e}')

    data = reorganize_dfcolumns(data, markers, self.dimensionEmbedding)

    print()
    print()
    return data
