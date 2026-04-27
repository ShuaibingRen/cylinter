import os
import sys
import yaml
import logging
import math

import numpy as np
import pandas as pd

from natsort import natsorted

from sklearn.preprocessing import MinMaxScaler

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt

from ..utils import (
    ModuleResult, input_check, read_markers, reorganize_dfcolumns,
    sort_qc_report
)
from ..report_builder import ReportBuilder

logger = logging.getLogger(__name__)

# 默认百分位截断值
DEFAULT_PERCENTILES = [1.0, 99.0]


def compute(data, self, config):
    """对每个抗体通道使用固定百分位截断 [1.0, 99.0]，支持通过 Override_Config 自定义。

    Args:
        data: pd.DataFrame，包含所有样本和通道的数据
        self: QC 实例，包含 markersToExclude、counterstainChannel 等配置
        config: Config 实例

    Returns:
        ModuleResult，其中：
            params: {channel_name: [lower_percentile, upper_percentile], ...}
            review_data: {channel_name: {per_sample_histograms, scatter_data, cell_counts}, ...}
    """
    check, markers_filepath = input_check(self)

    # 读取 marker 元数据
    markers, abx_channels = read_markers(
        markers_filepath=markers_filepath,
        counterstain_channel=self.counterstainChannel,
        markers_to_exclude=self.markersToExclude,
        data=None
    )

    # 读取 QC report
    report_path = os.path.join(self.outDir, 'cylinter_report.yml')
    try:
        qc_report = yaml.safe_load(open(report_path))
        if qc_report is None:
            qc_report = {}
        if ('pruneOutliers' not in qc_report
                or qc_report['pruneOutliers'] is None):
            qc_report['pruneOutliers'] = {}
    except Exception:
        qc_report = {'pruneOutliers': {}}

    # 尝试加载 Override 参数
    overrides = {}
    try:
        if hasattr(config, 'overrides') and config.overrides is not None:
            overrides = config.overrides.get_module_overrides('pruneOutliers')
    except Exception:
        pass

    params = {}
    review_data = {}
    samples = natsorted(data['Sample'].unique())

    for channel in abx_channels:
        # 确定百分位截断值：Override > QC Report > 默认值
        if channel in overrides:
            override_val = overrides[channel]
            if isinstance(override_val, (list, tuple)) and len(override_val) == 2:
                lower_pct, upper_pct = float(override_val[0]), float(override_val[1])
            else:
                lower_pct, upper_pct = DEFAULT_PERCENTILES
        elif channel in qc_report.get('pruneOutliers', {}):
            try:
                existing = qc_report['pruneOutliers'][channel]
                if (existing is not None
                        and isinstance(existing, (list, tuple))
                        and len(existing) == 2
                        and existing[0] is not None
                        and existing[1] is not None):
                    lower_pct, upper_pct = float(existing[0]), float(existing[1])
                else:
                    lower_pct, upper_pct = DEFAULT_PERCENTILES
            except (TypeError, ValueError, IndexError):
                lower_pct, upper_pct = DEFAULT_PERCENTILES
        else:
            lower_pct, upper_pct = DEFAULT_PERCENTILES

        params[channel] = [lower_pct, upper_pct]

        # 收集审查数据（每个通道、每个样本的统计信息）
        channel_review = {}
        for sample in samples:
            sample_data = data[data['Sample'] == sample]
            signal_values = sample_data[channel].values
            area_values = sample_data['Area'].values if 'Area' in sample_data.columns else None

            # 计算实际截断值
            if len(signal_values) > 0:
                lower_val = np.percentile(signal_values, lower_pct)
                upper_val = np.percentile(signal_values, upper_pct)
            else:
                lower_val = 0.0
                upper_val = 0.0

            channel_review[sample] = {
                'signal_values': signal_values,
                'area_values': area_values,
                'lower_cutoff_value': lower_val,
                'upper_cutoff_value': upper_val,
                'total_cells': len(signal_values),
                'condition': sample_data['Condition'].iloc[0] if len(sample_data) > 0 and 'Condition' in sample_data.columns else '',
            }

        review_data[channel] = channel_review

    return ModuleResult(
        params=params,
        review_data=review_data,
        metadata={'abx_channels': abx_channels}
    )


def apply(data, params, self, config):
    """按通道顺序依次应用百分位截断，每个通道截断后使用 MinMaxScaler 重新缩放残余信号至 [0, 1]。

    处理逻辑与原始交互模式一致：
    1. 对每个通道，遍历所有样本
    2. 计算该样本中该通道的百分位截断值
    3. 移除超出截断范围的细胞
    4. 使用 MinMaxScaler 将残余信号缩放至 [0, 1]
    5. 处理完一个通道后，再处理下一个通道

    Args:
        data: pd.DataFrame，输入数据
        params: dict，{channel_name: [lower_percentile, upper_percentile], ...}
        self: QC 实例
        config: Config 实例

    Returns:
        pd.DataFrame，处理后的数据
    """
    check, markers_filepath = input_check(self)

    # 读取 marker 元数据
    markers, abx_channels = read_markers(
        markers_filepath=markers_filepath,
        counterstain_channel=self.counterstainChannel,
        markers_to_exclude=self.markersToExclude,
        data=None
    )

    # 读取 QC report 并更新
    report_path = os.path.join(self.outDir, 'cylinter_report.yml')
    try:
        qc_report = yaml.safe_load(open(report_path))
        if qc_report is None:
            qc_report = {}
    except Exception:
        qc_report = {}

    if 'pruneOutliers' not in qc_report:
        qc_report['pruneOutliers'] = {}

    # 将参数写入 QC Report
    for channel, cutoffs in params.items():
        qc_report['pruneOutliers'][channel] = [
            float(cutoffs[0]), float(cutoffs[1])
        ]

    # 排序并写入 QC report
    qc_report_sorted = sort_qc_report(
        qc_report, module='pruneOutliers', order=abx_channels
    )
    with open(report_path, 'w') as f:
        yaml.dump(qc_report_sorted, f, sort_keys=False, allow_unicode=False)

    # 创建 pruning 输出目录
    pruning_dir = os.path.join(self.outDir, 'pruning')
    if not os.path.exists(pruning_dir):
        os.makedirs(pruning_dir)

    # 按通道顺序依次应用截断和缩放
    data = data.copy()

    for channel in abx_channels:
        if channel not in params:
            continue

        lower_pct, upper_pct = params[channel]

        if lower_pct == 0.0 and upper_pct == 100.0:
            logger.info(f'All data points selected for {channel} channel')
        else:
            logger.info(
                f'Applying percentile cutoffs ({lower_pct:.3f}, '
                f'{upper_pct:.3f}) to {channel} channel.'
            )

        for sample in natsorted(data['Sample'].unique()):
            sample_channel_data = data[data['Sample'] == sample][channel]

            if len(sample_channel_data) == 0:
                continue

            # 计算实际截断值
            lower_val = np.percentile(sample_channel_data, lower_pct)
            upper_val = np.percentile(sample_channel_data, upper_pct)

            # 找出超出范围的细胞索引
            indices_to_drop = []

            low_drop_idxs = sample_channel_data.index[
                sample_channel_data < lower_val
            ]
            indices_to_drop.extend(low_drop_idxs)

            high_drop_idxs = sample_channel_data.index[
                sample_channel_data > upper_val
            ]
            indices_to_drop.extend(high_drop_idxs)

            # 移除超出范围的细胞
            data.drop(
                labels=set(indices_to_drop), axis=0,
                inplace=True, errors='raise'
            )

            # 使用 MinMaxScaler 重新缩放残余信号至 [0, 1]
            trimmed_data = data[data['Sample'] == sample][channel]

            if len(trimmed_data) > 0:
                scaler = (
                    MinMaxScaler(feature_range=(0, 1), copy=True)
                    .fit(trimmed_data.values.reshape(-1, 1))
                )
                rescaled_data = scaler.transform(
                    trimmed_data.values.reshape(-1, 1)
                )
                rescaled_data = pd.DataFrame(
                    data=rescaled_data, index=trimmed_data.index
                ).rename(columns={0: channel})

                data.update(rescaled_data)

    return data


def generate_report(review_data, params, report_dir, report_builder=None):
    """生成包含每个通道/样本的信号强度分布直方图（标注截断线）、
    截断前后细胞数量和比例、信号强度 vs 面积散点图的 HTML 报告。

    Args:
        review_data: compute 返回的 review_data
        params: dict，{channel_name: [lower_percentile, upper_percentile], ...}
        report_dir: 报告输出目录
        report_builder: ReportBuilder 实例（可选）

    Returns:
        str，生成的 HTML 报告文件路径
    """
    if report_builder is None:
        report_builder = ReportBuilder(
            report_dir=report_dir, module_name='pruneOutliers'
        )

    # 添加参数摘要表格
    param_table = {}
    for channel, cutoffs in params.items():
        param_table[channel] = f'[{cutoffs[0]:.2f}, {cutoffs[1]:.2f}]'
    report_builder.add_parameter_table(param_table)

    # 为每个通道生成报告章节
    for channel in params.keys():
        if channel not in review_data:
            continue

        channel_data = review_data[channel]
        samples = natsorted(channel_data.keys())
        lower_pct, upper_pct = params[channel]

        # 构建截断统计摘要
        stats_rows = []
        for sample in samples:
            sd = channel_data[sample]
            total = sd['total_cells']
            lower_val = sd['lower_cutoff_value']
            upper_val = sd['upper_cutoff_value']
            signal = sd['signal_values']

            if total > 0:
                removed_low = int(np.sum(signal < lower_val))
                removed_high = int(np.sum(signal > upper_val))
                removed_total = removed_low + removed_high
                retained = total - removed_total
                pct_retained = (retained / total) * 100
            else:
                removed_total = 0
                retained = 0
                pct_retained = 0.0

            stats_rows.append(
                f'{sample}: {total} → {retained} '
                f'({pct_retained:.1f}% retained, '
                f'{removed_total} removed)'
            )

        stats_content = '<br>'.join(stats_rows)

        # 生成直方图（每个样本一个子图）
        n_samples = len(samples)
        if n_samples == 0:
            continue

        col_wrap = min(5, n_samples)
        n_rows = math.ceil(n_samples / col_wrap)

        fig_hist, axes_hist = plt.subplots(
            n_rows, col_wrap,
            figsize=(3.5 * col_wrap, 3.0 * n_rows),
            squeeze=False
        )

        for idx, sample in enumerate(samples):
            row = idx // col_wrap
            col = idx % col_wrap
            ax = axes_hist[row, col]

            sd = channel_data[sample]
            signal = sd['signal_values']
            lower_val = sd['lower_cutoff_value']
            upper_val = sd['upper_cutoff_value']
            condition = sd.get('condition', '')

            if len(signal) > 0:
                ax.hist(
                    signal, bins=50, density=False,
                    color='grey', ec='none', alpha=0.75,
                    histtype='stepfilled'
                )
                ax.axvline(x=lower_val, c='b', linewidth=1.5,
                           linestyle='--', label=f'low={lower_val:.4f}')
                ax.axvline(x=upper_val, c='r', linewidth=1.5,
                           linestyle='--', label=f'high={upper_val:.4f}')

            title = f'{sample}'
            if condition:
                title += f', {condition}'
            ax.set_title(title, fontsize=7, fontweight='bold', pad=2)
            ax.tick_params(axis='both', which='major', labelsize=5, pad=-2)
            ax.set_xlabel('Signal', fontsize=6, labelpad=1)
            ax.set_ylabel('Count', fontsize=6, labelpad=1)

        # 隐藏多余的子图
        for idx in range(n_samples, n_rows * col_wrap):
            row = idx // col_wrap
            col = idx % col_wrap
            axes_hist[row, col].set_visible(False)

        fig_hist.suptitle(
            f'{channel} - Signal Intensity Histograms '
            f'(percentiles: [{lower_pct:.1f}, {upper_pct:.1f}])',
            fontsize=10, fontweight='bold'
        )
        fig_hist.tight_layout(rect=[0, 0, 1, 0.95])

        # 生成散点图（信号强度 vs 面积）
        figures = [fig_hist]

        # 检查是否有面积数据
        has_area = any(
            channel_data[s].get('area_values') is not None
            and len(channel_data[s]['area_values']) > 0
            for s in samples
        )

        if has_area:
            fig_scatter, axes_scatter = plt.subplots(
                n_rows, col_wrap,
                figsize=(3.5 * col_wrap, 3.0 * n_rows),
                squeeze=False
            )

            for idx, sample in enumerate(samples):
                row = idx // col_wrap
                col = idx % col_wrap
                ax = axes_scatter[row, col]

                sd = channel_data[sample]
                signal = sd['signal_values']
                area = sd['area_values']
                condition = sd.get('condition', '')

                if area is not None and len(signal) > 0 and len(area) > 0:
                    # 采样以避免过多数据点
                    max_points = 5000
                    if len(signal) > max_points:
                        idx_sample = np.random.choice(
                            len(signal), max_points, replace=False
                        )
                        signal_plot = signal[idx_sample]
                        area_plot = area[idx_sample]
                    else:
                        signal_plot = signal
                        area_plot = area

                    ax.scatter(
                        signal_plot, area_plot,
                        s=0.3, alpha=0.3, c='k', linewidths=0
                    )

                title = f'{sample}'
                if condition:
                    title += f', {condition}'
                ax.set_title(title, fontsize=7, fontweight='bold', pad=2)
                ax.tick_params(axis='both', which='major', labelsize=5, pad=-2)
                ax.set_xlabel('Signal', fontsize=6, labelpad=1)
                ax.set_ylabel('Area', fontsize=6, labelpad=1)

            # 隐藏多余的子图
            for idx in range(n_samples, n_rows * col_wrap):
                row = idx // col_wrap
                col = idx % col_wrap
                axes_scatter[row, col].set_visible(False)

            fig_scatter.suptitle(
                f'{channel} - Signal Intensity vs Area',
                fontsize=10, fontweight='bold'
            )
            fig_scatter.tight_layout(rect=[0, 0, 1, 0.95])
            figures.append(fig_scatter)

        report_builder.add_section(
            title=f'Channel: {channel}',
            content=f'<p>Percentile cutoffs: [{lower_pct:.2f}, {upper_pct:.2f}]</p>'
                    f'<p><strong>Cell counts (before → after truncation):</strong><br>'
                    f'{stats_content}</p>',
            figures=figures
        )

    return report_builder.build()


# 顶层入口函数
def pruneOutliers(data, self, args):
    """pruneOutliers 模块入口函数。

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

    # 1. compute：计算百分位截断参数
    result = compute(data, self, args)

    # 2. apply：按通道顺序依次应用截断和缩放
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
