import os
import sys
import yaml
import math
import logging
import warnings

import numpy as np
import pandas as pd
from itertools import combinations
from natsort import natsorted

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import matplotlib.ticker as ticker
from matplotlib.lines import Line2D

import seaborn as sns

from skimage.filters import threshold_otsu

from ..utils import (
    ModuleResult, input_check, read_markers, reorganize_dfcolumns,
    sort_qc_report, compute_gmm, log_banner, log_multiline
)
from ..report_builder import ReportBuilder
from ..config import BooleanTerm

logger = logging.getLogger(__name__)


def invert_bool(value):
    if value is None:
        return value
    return not value


def _compute_gate_gmm(signal_values):
    """使用 GMM 计算门控阈值。

    对信号值拟合 GMM，使用最高峰组分的 0.5 百分位作为门控阈值。

    Args:
        signal_values: 1D array of signal intensity values

    Returns:
        float: 门控阈值，如果 GMM 失败则返回 None
    """
    if len(signal_values) < 10:
        return None

    data_2d = signal_values.values.reshape(-1, 1) if hasattr(signal_values, 'values') else signal_values.reshape(-1, 1)
    x_min = float(np.min(data_2d))
    x_max = float(np.max(data_2d))

    if x_max - x_min < 1e-10:
        return None

    try:
        lower, upper, gmm_model = compute_gmm(
            data=data_2d, x_min=x_min, x_max=x_max
        )
        # 使用 lower cutoff 作为门控阈值（正向门控）
        # 这是 GMM 最高峰组分的 0.5th 百分位
        return float(lower)
    except Exception as e:
        logger.warning(f'GMM fitting failed: {e}')
        return None


def _compute_gate_otsu(signal_values):
    """使用 Otsu 方法计算门控阈值。

    Args:
        signal_values: 1D array of signal intensity values

    Returns:
        float: 门控阈值，如果 Otsu 失败则返回 None
    """
    if len(signal_values) < 10:
        return None

    vals = signal_values.values if hasattr(signal_values, 'values') else signal_values

    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            gate = float(threshold_otsu(vals))
        return gate
    except Exception as e:
        logger.warning(f'Otsu thresholding failed: {e}')
        return None


def compute(data, self, config):
    """对每个标记/样本组合使用 GMM 或 Otsu 方法计算默认门控阈值。

    若 QC Report 中已存在该组合的阈值则优先使用。
    首先尝试 GMM 方法，如果失败则回退到 Otsu 方法。

    Args:
        data: pd.DataFrame，包含所有样本和通道的数据
        self: QC 实例
        config: Config 实例

    Returns:
        ModuleResult，其中：
            params: {"marker, sample, condition, replicate": gate_value, ...}
            review_data: {key: {signal_values, area_values, gate_value}, ...}
    """
    # 读取 QC report
    report_path = os.path.join(self.outDir, 'cylinter_report.yml')
    try:
        qc_report = yaml.safe_load(open(report_path))
        if qc_report is None:
            qc_report = {}
        if 'gating' not in qc_report or qc_report['gating'] is None:
            qc_report['gating'] = {}
    except Exception:
        qc_report = {'gating': {}}

    # 读取 marker 元数据
    check, markers_filepath = input_check(self)
    markers, abx_channels = read_markers(
        markers_filepath=markers_filepath,
        counterstain_channel=self.counterstainChannel,
        markers_to_exclude=self.markersToExclude,
        data=None
    )

    # 排除指定样本
    filtered_data = data[~data['Sample'].isin(self.samplesToRemoveGating)]

    # 排除指定通道
    abx_channels = [ch for ch in abx_channels if ch not in self.channelExclusionsGating]

    samples = natsorted(filtered_data['Sample'].unique())

    if len(samples) == 0:
        logger.info(
            'Aborting; No samples available for gating after exclusions.'
        )
        sys.exit()

    # 构建所有 gating keys
    gating_keys = []
    for marker in abx_channels:
        for sample in samples:
            cond = filtered_data['Condition'][filtered_data['Sample'] == sample].unique().item()
            rep = filtered_data['Replicate'][filtered_data['Sample'] == sample].unique().item()
            key = f"{marker}, {sample}, {cond}, {rep}"
            gating_keys.append(key)

    params = {}
    review_data = {}

    for key in gating_keys:
        parts = key.split(', ')
        marker = parts[0]
        sample = parts[1]

        # 检查 QC Report 中是否已存在该组合的阈值
        existing_gate = None
        try:
            existing_gate = qc_report['gating'].get(key)
        except (TypeError, KeyError):
            pass

        if existing_gate is not None:
            gate_value = float(existing_gate)
            logger.info(f'Using existing gate for {key}: {gate_value:.4f}')
        else:
            # 获取该标记/样本组合的信号值
            sample_data = filtered_data[filtered_data['Sample'] == sample]

            if marker not in sample_data.columns:
                logger.warning(f'Marker {marker} not found in data columns, skipping.')
                params[key] = None
                continue

            signal_values = sample_data[marker]

            # 首先尝试 GMM
            gate_value = _compute_gate_gmm(signal_values)

            # 如果 GMM 失败，回退到 Otsu
            if gate_value is None:
                gate_value = _compute_gate_otsu(signal_values)

            # 如果两种方法都失败，使用中位数作为回退
            if gate_value is None:
                gate_value = float(np.median(signal_values))
                logger.warning(
                    f'Both GMM and Otsu failed for {key}, '
                    f'using median as fallback: {gate_value:.4f}'
                )
            else:
                logger.info(f'Computed gate for {key}: {gate_value:.4f}')

        params[key] = float(gate_value) if gate_value is not None else None

        # 保存审查数据用于报告生成
        sample_data = filtered_data[filtered_data['Sample'] == sample]
        if marker in sample_data.columns:
            review_data[key] = {
                'signal_values': sample_data[marker].values,
                'area_values': sample_data['Area'].values,
                'gate_value': params[key],
            }

    return ModuleResult(
        params=params,
        review_data=review_data,
        metadata={
            'abx_channels': abx_channels,
            'gating_keys': gating_keys,
        }
    )



def apply(data, params, self, config):
    """使用门控阈值减去信号、二值化，计算布尔向量和细胞分类。

    Args:
        data: pd.DataFrame，输入数据
        params: dict，{"marker, sample, condition, replicate": gate_value, ...}
        self: QC 实例
        config: Config 实例

    Returns:
        pd.DataFrame，处理后的数据（包含布尔列、向量列和分类列）
    """
    # 读取 QC report 并更新
    report_path = os.path.join(self.outDir, 'cylinter_report.yml')
    try:
        qc_report = yaml.safe_load(open(report_path))
        if qc_report is None:
            qc_report = {}
    except Exception:
        qc_report = {}

    if 'gating' not in qc_report:
        qc_report['gating'] = {}

    # 将参数写入 QC Report
    for key, gate_value in params.items():
        if gate_value is not None:
            qc_report['gating'][key] = float(gate_value)
        else:
            qc_report['gating'][key] = None

    # 排序并写入 QC report
    gating_keys = list(params.keys())
    qc_report_sorted = sort_qc_report(
        qc_report, module='gating', order=gating_keys
    )
    with open(report_path, 'w') as f:
        yaml.dump(qc_report_sorted, f, sort_keys=False, allow_unicode=False)

    # 创建 gating 输出目录
    gate_dir = os.path.join(self.outDir, 'gating')
    if not os.path.exists(gate_dir):
        os.makedirs(gate_dir)

    # 读取 marker 元数据
    check, markers_filepath = input_check(self)
    markers, abx_channels = read_markers(
        markers_filepath=markers_filepath,
        counterstain_channel=self.counterstainChannel,
        markers_to_exclude=self.markersToExclude,
        data=None
    )

    # 排除指定通道
    abx_channels = [ch for ch in abx_channels if ch not in self.channelExclusionsGating]

    # 排除指定样本
    data = data[~data['Sample'].isin(self.samplesToRemoveGating)].copy()

    # 检查所有门控值是否已设置
    for key, gate_value in params.items():
        if gate_value is None:
            logger.info(
                f'Aborting; gate for {key} is missing (Null). '
                'Re-run the gating module to ensure all '
                'sample/marker combinations have a gate.'
            )
            sys.exit()

    ###########################################################################
    # 减去门控值并二值化数据

    gated = pd.DataFrame()

    for sample in natsorted(data['Sample'].unique()):

        logger.info(f'Applying gates to sample {sample}')

        cond = data['Condition'][data['Sample'] == sample].unique().item()
        rep = data['Replicate'][data['Sample'] == sample].unique().item()

        # 初始化存储减去门控值后的样本数据
        gated_temp = pd.DataFrame()
        gated_temp[['Sample', 'CellID']] = data[['Sample', 'CellID']][
            data['Sample'] == sample
        ]

        for marker in abx_channels:
            sample_data = data[marker][data['Sample'] == sample]
            gate = params[f'{marker}, {sample}, {cond}, {rep}']
            gated_temp[marker] = sample_data - gate

        gated = pd.concat([gated, gated_temp], ignore_index=True)

    # 二值化：信号 > 0 表示阳性
    gated[abx_channels] = gated[abx_channels] > 0.0

    # 合并布尔列到原始数据
    data = data.merge(
        gated, how='inner', on=['Sample', 'CellID'],
        suffixes=(None, '_bool')
    )

    bool_cols = [f'{i}_bool' for i in abx_channels]

    ###########################################################################
    # 计算布尔向量

    data['vector'] = data[bool_cols].apply(
        lambda row: ''.join('1' if cell else '0' for cell in row), axis=1
    )

    total_vector_counts = (
        data
        .groupby('vector')
        .size()
        .sort_values(ascending=False)
    )

    selected_vector_counts = total_vector_counts[
        total_vector_counts >= self.vectorThreshold]

    print()
    logger.info(
        '%d Boolean vectors with >= %d events.',
        len(selected_vector_counts), self.vectorThreshold
    )

    ###########################################################################
    # 保存布尔向量计数图

    sns.set_style('white')

    fig, ax = plt.subplots()
    plt.bar(
        x=list(range(len(total_vector_counts))),
        height=total_vector_counts, lw=0.0, color='grey'
    )
    ax.set_xlabel('Vector', fontsize=15, labelpad=10)
    ax.set_ylabel('Count', fontsize=15, labelpad=10)
    plt.yscale('log')
    plt.xticks(rotation=90)
    plt.tight_layout()
    plt.savefig(os.path.join(gate_dir, 'total_vector_counts.pdf'))
    plt.close('all')

    ###########################################################################
    # 绘制阈值向量热图

    unique_vectors = (
        data[['vector'] + bool_cols][
            data['vector'].isin(selected_vector_counts.index)]
        .drop_duplicates(subset=bool_cols)
        .set_index(keys='vector')
        .reindex(selected_vector_counts.index)
    )

    if not unique_vectors.empty:

        num_rows = unique_vectors.shape[0]
        num_cols = unique_vectors.shape[1]

        sns.set(font_scale=1.0)
        sns.set_style('white')
        fig, axs = plt.subplots(
            1, 2, figsize=(num_cols, (num_rows / 2) + 2), sharey=False,
            gridspec_kw=dict(width_ratios=[1, 0.25])
        )

        heatmap = sns.heatmap(
            unique_vectors, annot=False, lw=0.1, linecolor='k',
            xticklabels=True, cmap='Greys', vmax=1.75, cbar=False,
            square=False, ax=axs[0]
        )

        heatmap.set_xticklabels(
            [i.get_text().split('_bool')[0] for
             i in heatmap.get_xticklabels()], rotation=90
        )

        for _, spine in heatmap.spines.items():
            spine.set_linewidth(2)
        axs[0].set_ylabel('')
        axs[0].set_yticks([])
        axs[0].set_xlabel(
            'Marker', fontsize=18, labelpad=20, fontweight='bold'
        )

        selected_vector_counts_df = pd.DataFrame(selected_vector_counts)
        selected_vector_counts_df.reset_index(inplace=True)
        selected_vector_counts_df.rename(columns={0: 'counts'}, inplace=True)

        # 避免 matplotlib 信息日志
        mlogger = logging.getLogger('matplotlib')
        mlogger.setLevel(logging.WARNING)

        sns.barplot(
            x=selected_vector_counts_df['counts'],
            y=selected_vector_counts_df['vector'],
            orient='horizontal', color='grey', ax=axs[1]
        )
        plt.xscale('log')
        axs[1].invert_yaxis()
        axs[1].spines['left'].set_visible(False)
        axs[1].spines['right'].set_visible(False)
        axs[1].spines['top'].set_visible(False)
        axs[1].set_xlabel(
            'Cell Count', fontsize=18, labelpad=10, fontweight='bold'
        )
        axs[1].set_ylabel('')
        axs[1].set_yticks([])

        plt.subplots_adjust(wspace=-0.1)
        plt.tight_layout()
        plt.savefig(os.path.join(gate_dir, 'threshold_vectors.pdf'))
        plt.close('all')

    else:
        logger.info(
            'No vector signatures to plot for '
            'threshold_vectors.pdf, skipping.'
        )

    ###########################################################################
    # 细胞分类

    # 添加忽略的标记到 self.classes 的内部字典
    for clss, inner_dict in self.classes.items():
        terms = []
        for name, channels in inner_dict.items():
            terms.extend(channels)
        channel_list = [
            str(i).split('~')[1] if '~' in str(i) else
            str(i) for i in terms
        ]
        ignore = sorted(set(abx_channels).difference(set(channel_list)))
        boo = [BooleanTerm.parse_str(t) for t in ignore]
        inner_dict['ignore'] = boo
        self.classes[clss] = inner_dict

    # 创建免疫标记签名的扩展字典
    signatures = {}
    for clss, inner_dict in self.classes.items():

        # 生成子集标记的所有组合
        combos = []
        for length in range(0, len(inner_dict['subsets']) + 1):
            combos.extend(combinations(inner_dict['subsets'], length))
        combos = [sorted(i) for i in combos]

        # 命名签名
        signature_names = [f"{'_'.join(i)}_{clss}" for i in combos]
        signature_names[0] = clss  # 移除基础表型的 "_"

        # 生成取反的子集标记互补列表
        negated = [
            list(set(inner_dict['subsets']).difference(set(i))) for
            i in combos
        ]
        negated = [sorted(i) for i in negated]

        # 在取反的子集标记前添加减号
        negated = [[f'-{element}' for element in inner_list] for
                   inner_list in negated]

        # 在表达的子集标记前添加加号
        combos = [[f'+{element}' for element in inner_list] for
                  inner_list in combos]

        # 合并表达和取反的子集标记
        subsets = [
            expressed + not_expressed for expressed, not_expressed in zip(
                combos, negated)
        ]

        # 将细胞类型子集写入签名字典
        for name, i in zip(signature_names, subsets):
            boo = [BooleanTerm.parse_str(t) for t in i]
            boo = inner_dict['definition'] + boo
            boo = boo + inner_dict['ignore']
            signatures[name] = boo

    # 将签名写入 yaml 文件
    with open(os.path.join(gate_dir, 'signatures.yml'), 'w') as f:
        sigs = {
            key: [f'{value}/~{value}' if value.negated is None else
                  str(value) for value in values] for
            key, values in signatures.items()
        }
        yaml.dump(sigs, f)

    if signatures:
        data['class'] = None
        for class_name, terms in signatures.items():

            positives = pd.Series(
                np.ones(len(data), dtype=bool), index=data.index
            )

            for term in terms:
                if term.negated is not None:

                    try:
                        col = data[f'{term.name}_bool']
                    except KeyError:
                        logger.warning(
                            'Aborting; classes dictionary '
                            f'term {term.name} '
                            'not a marker in dataframe.'
                        )
                        sys.exit()

                    if term.negated:
                        col = ~col
                    positives = positives[col]

            indexer = (positives.index, 'class')
            conflicts = set(data.loc[indexer][data.loc[indexer].notna()])
            if conflicts:
                raise ValueError(
                    f"Boolean class '{class_name}' "
                    f"overlaps with {conflicts}"
                )
            data.loc[indexer] = class_name

        data['class'] = data['class'].fillna('unclassified')
        data['class'] = data['class'].astype('str')

    else:
        print()
        logger.info(
            'No cell state classifications have been made. Please '
            'update "classes" dictionary in config.yml.'
        )
        sys.exit()

    classified_counts = data.groupby('class').size()
    classified_counts.sort_values(ascending=False, inplace=True)
    classified_counts.name = 'cell_count'
    classified_counts.index.name = 'class'
    classified_counts = classified_counts.reset_index()

    log_banner(logger.info, 'Boolean classifications')
    log_multiline(logger.info, classified_counts.to_string(index=False))

    pct_classified = classified_counts['cell_count'][
        classified_counts[
            'class'] != 'unclassified'].sum() / len(data) * 100

    unclassified = data[data['class'] == 'unclassified']

    unclassified_vector_counts = (
        unclassified
        .groupby('vector')
        .size()
        .sort_values(ascending=False)
    )

    unclassified_vector_counts = unclassified_vector_counts[
        unclassified_vector_counts >= self.vectorThreshold
    ]

    unique_unclassified_vectors = (
        unclassified[['vector'] + bool_cols][
            unclassified['vector'].isin(unclassified_vector_counts.index)]
        .drop_duplicates(subset=bool_cols)
        .set_index(keys='vector')
    )

    logger.info('')
    logger.info(
        'Current classification accounts for %.2f%% of data; '
        '%d Boolean vectors with >= %d events remain unclassified.',
        pct_classified, len(unique_unclassified_vectors),
        self.vectorThreshold
    )

    ###########################################################################
    # 绘制未分类向量热图

    if not unique_unclassified_vectors.empty:

        sns.set(font_scale=1)
        sns.set_style('white')

        num_rows = unique_unclassified_vectors.shape[0]
        num_cols_hm = unique_unclassified_vectors.shape[1]

        fig, axs = plt.subplots(
            1, 2, figsize=(num_cols_hm, (num_rows / 2) + 2), sharey=False,
            gridspec_kw=dict(width_ratios=[1, 0.25])
        )

        heatmap = sns.heatmap(
            unique_unclassified_vectors, annot=False, lw=0.1, linecolor='k',
            xticklabels=True, cmap='Greys', vmax=1.75, cbar=False,
            square=False, ax=axs[0]
        )

        heatmap.set_xticklabels(
            [i.get_text().split('_bool')[0] for i in
             heatmap.get_xticklabels()], rotation=90
        )

        for _, spine in heatmap.spines.items():
            spine.set_linewidth(2)

        axs[0].set_ylabel('')
        axs[0].set_yticks([])
        axs[0].set_xlabel(
            'Marker', fontsize=18, labelpad=20, fontweight='bold'
        )

        unclassified_vector_counts_df = pd.DataFrame(
            unclassified_vector_counts
        )
        unclassified_vector_counts_df.rename(
            columns={0: 'counts'}, inplace=True
        )

        sns.barplot(
            data=unclassified_vector_counts_df, x='counts',
            y=unclassified_vector_counts_df.index, orient='horizontal',
            color='grey', ax=axs[1]
        )

        plt.xscale('log')
        axs[1].invert_yaxis()
        axs[1].spines['left'].set_visible(False)
        axs[1].spines['right'].set_visible(False)
        axs[1].spines['top'].set_visible(False)
        axs[1].set_xlabel(
            'Cell Count', fontsize=18, labelpad=10, fontweight='bold'
        )
        axs[1].set_ylabel('')
        axs[1].set_yticks([])
        plt.subplots_adjust(wspace=-0.1)
        plt.tight_layout()
        plt.savefig(os.path.join(gate_dir, 'unclassified_vectors.pdf'))
        plt.close('all')

    return data


def generate_report(review_data, params, report_dir, report_builder=None):
    """生成包含每个标记/样本组合的散点图和门控线的 HTML 报告。

    Args:
        review_data: compute 返回的 review_data
        params: dict，{"marker, sample, condition, replicate": gate_value, ...}
        report_dir: 报告输出目录
        report_builder: ReportBuilder 实例（可选）

    Returns:
        str，生成的 HTML 报告文件路径
    """
    if report_builder is None:
        report_builder = ReportBuilder(
            report_dir=report_dir, module_name='gating'
        )

    # 添加参数摘要表格
    param_table = {}
    for key, gate_value in params.items():
        if gate_value is not None:
            param_table[key] = f'{gate_value:.4f}'
        else:
            param_table[key] = 'None'
    report_builder.add_parameter_table(param_table)

    # 按标记分组生成散点图
    # 从 keys 中提取标记名
    markers_seen = []
    for key in review_data.keys():
        marker = key.split(', ')[0]
        if marker not in markers_seen:
            markers_seen.append(marker)

    for marker in markers_seen:
        # 收集该标记的所有样本
        marker_keys = [k for k in review_data.keys() if k.startswith(f'{marker}, ')]

        # 计算子图布局
        n_plots = len(marker_keys)
        if n_plots == 0:
            continue

        ncols = min(4, n_plots)
        nrows = math.ceil(n_plots / ncols)

        fig, axes = plt.subplots(
            nrows, ncols, figsize=(5 * ncols, 4 * nrows),
            squeeze=False
        )

        for idx, key in enumerate(natsorted(marker_keys)):
            row = idx // ncols
            col = idx % ncols
            ax = axes[row][col]

            rd = review_data[key]
            signal_values = rd['signal_values']
            area_values = rd['area_values']
            gate_value = rd['gate_value']

            # 散点图：信号强度 vs 细胞面积
            ax.scatter(
                x=signal_values, y=area_values,
                s=max(1, 2000 / max(len(signal_values), 1)),
                alpha=0.5, color='steelblue', edgecolors='none'
            )

            # 绘制门控线
            if gate_value is not None:
                ax.axvline(
                    x=gate_value, color='orange', linewidth=2.0,
                    linestyle='-', label=f'gate={gate_value:.4f}'
                )

            # 标题使用 sample, condition, replicate
            parts = key.split(', ')
            title = f'{parts[1]}_{parts[2]}_{parts[3]}'
            ax.set_title(title, fontsize=9, fontweight='bold')
            ax.set_ylabel('Segmentation Area', fontsize=8)
            ax.set_xlabel(marker, fontsize=8)

            if gate_value is not None:
                ax.legend(fontsize=7, loc='best')

        # 隐藏多余的子图
        for idx in range(n_plots, nrows * ncols):
            row = idx // ncols
            col = idx % ncols
            axes[row][col].set_visible(False)

        fig.suptitle(f'Marker: {marker}', fontsize=14, fontweight='bold')
        fig.tight_layout()

        report_builder.add_section(
            title=f'Marker: {marker}',
            content=f'{n_plots} sample(s)',
            figures=[fig]
        )

    return report_builder.build()


# 顶层入口函数
def gating(data, self, args):
    """gating 模块入口函数。

    内部调用 compute → apply → generate_report。

    Args:
        data: pd.DataFrame，输入数据
        self: QC 实例
        args: Config 实例

    Returns:
        pd.DataFrame，处理后的数据
    """
    print()

    if not self.gating:
        # 如果 gating 被禁用，直接返回数据
        logger.info('Gating is disabled in config. Skipping.')
        return data

    check, markers_filepath = input_check(self)

    # 读取 marker 元数据
    markers, abx_channels = read_markers(
        markers_filepath=markers_filepath,
        counterstain_channel=self.counterstainChannel,
        markers_to_exclude=self.markersToExclude,
        data=None
    )

    # 1. compute：计算门控阈值
    result = compute(data, self, args)

    # 2. apply：使用门控阈值处理数据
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
