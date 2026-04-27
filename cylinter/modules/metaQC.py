import os
import re
import sys
import glob
import yaml
import logging

import math
import numpy as np
import pandas as pd

from natsort import natsorted
from sklearn.preprocessing import MinMaxScaler

from datetime import datetime

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.lines import Line2D
from matplotlib.colors import TwoSlopeNorm
from matplotlib.colors import ListedColormap

import seaborn as sns

import hdbscan
from umap import UMAP

from joblib import Memory

from ..utils import (
    ModuleResult, input_check, read_markers, categorical_cmap,
    cluster_expression, reorganize_dfcolumns, sort_qc_report
)
from ..report_builder import ReportBuilder

logger = logging.getLogger(__name__)


def _build_qc_data(self, data, modules, module_dict, abx_channels_dna, reclass_dir):
    """Build QCData: combination of clean (retained) and noisy (dropped) data.

    If QCData.parquet already exists on disk, load it instead of recomputing.

    Returns:
        QCData DataFrame or None if no noisy data exists.
    """
    if os.path.exists(os.path.join(reclass_dir, 'QCData.parquet')):
        return pd.read_parquet(os.path.join(reclass_dir, 'QCData.parquet'))

    # Loop over modules to get data redacted by each module (noisy)
    for module_idx in [i for i in module_dict.keys()][:-1]:
        noise = module_dict[module_idx][1][
            ~module_dict[module_idx][1].index.isin(
                module_dict[module_idx + 1][1].index)].copy()
        if not noise.empty:
            noise.loc[:, 'Filter'] = module_dict[module_idx + 1][0]
        module_dict[module_idx + 1].append(noise)

    # Combine noisy data from all modules
    if self.delintMode:
        noisyData = pd.DataFrame()
        for module_idx, module in enumerate(modules):
            if len(module_dict[module_idx]) == 3:
                noisyData = pd.concat(
                    [noisyData, module_dict[module_idx][2]], axis=0)
    else:
        noisyData = pd.DataFrame()
        for module_idx, module in enumerate(modules):
            if len(module_dict[module_idx]) == 3:
                if not module == 'selectROIs':
                    noisyData = pd.concat(
                        [noisyData, module_dict[module_idx][2]], axis=0)

    if noisyData.empty:
        return None

    noisyData.loc[:, 'QC_status'] = 'noisy'

    first_module_idx = modules.index(modules[0])
    last_module_idx = modules.index(modules[-1])

    cleanDataRescaled = module_dict[last_module_idx][1]
    cleanDataRaw = module_dict[first_module_idx][1][
        module_dict[first_module_idx][1].index.isin(
            cleanDataRescaled.index)].copy()
    cleanDataRaw.loc[:, 'QC_status'] = 'clean'

    QCData = pd.concat([cleanDataRaw, noisyData], axis=0)
    QCData = QCData.sample(frac=1.0, random_state=5)
    QCData.reset_index(drop=True, inplace=True)

    # Log-transform
    QCData.loc[:, abx_channels_dna] += 0.001
    QCData.loc[:, abx_channels_dna] = np.log10(QCData[abx_channels_dna])

    # Rescale per channel per sample
    for channel in abx_channels_dna:
        for sample in natsorted(data['Sample'].unique()):
            sample_channel_data = QCData[QCData['Sample'] == sample][channel]
            scaler = (
                MinMaxScaler(feature_range=(0, 1), copy=True)
                .fit(sample_channel_data.values.reshape(-1, 1))
            )
            rescaled_data = scaler.transform(
                sample_channel_data.values.reshape(-1, 1))
            rescaled_data = pd.DataFrame(
                data=rescaled_data, index=sample_channel_data.index,
            ).rename(columns={0: channel})
            QCData.update(rescaled_data)

    QCData.to_parquet(
        os.path.join(reclass_dir, 'QCData.parquet'), index=False)

    return QCData


def _reclassify_chunk(chunk, clean_cutoff, noisy_cutoff):
    """Reclassify cells in a chunk based on cluster composition thresholds.

    For each cluster (excluding -1):
      - If >= clean_cutoff fraction is clean, reclassify all as clean
      - Elif >= noisy_cutoff fraction is noisy, reclassify all as noisy
      - Else keep original QC_status assignments

    Cluster -1 cells are always considered noisy.

    Returns:
        (chunk, clean_df, noisy_df)
    """
    clean = pd.DataFrame()
    noisy = pd.DataFrame()

    for name, cluster in chunk.groupby('cluster_2d'):
        if name != -1:
            clean_frac = (
                len(cluster[cluster['QC_status'] == 'clean']) / len(cluster))
            noisy_frac = (
                len(cluster[cluster['QC_status'] == 'noisy']) / len(cluster))

            if clean_frac >= clean_cutoff:
                clean = pd.concat([clean, cluster], axis=0)
            elif noisy_frac >= noisy_cutoff:
                noisy = pd.concat([noisy, cluster], axis=0)
            else:
                clean = pd.concat(
                    [clean, cluster[cluster['QC_status'] == 'clean']], axis=0)
                noisy = pd.concat(
                    [noisy, cluster[cluster['QC_status'] == 'noisy']], axis=0)

    # Cluster -1 cells are always noisy
    clean_outliers = chunk[
        (chunk['cluster_2d'] == -1) & (chunk['QC_status'] == 'clean')].copy()
    noisy = pd.concat([noisy, clean_outliers], axis=0)

    noisy_outliers = chunk[
        (chunk['cluster_2d'] == -1) & (chunk['QC_status'] == 'noisy')].copy()
    noisy = pd.concat([noisy, noisy_outliers], axis=0)

    clean['Reclass'] = 'clean'
    noisy['Reclass'] = 'noisy'

    chunk.loc[chunk.index.isin(clean.index), 'Reclass'] = 'clean'
    chunk.loc[chunk.index.isin(noisy.index), 'Reclass'] = 'noisy'

    return chunk, clean, noisy



def compute(data, self, config):
    """使用默认 MCS=200 和 reclass_tuple=(0.75, 0.75) 对所有数据块执行
    UMAP 嵌入、HDBSCAN 聚类和 clean/noisy 重分类。

    Args:
        data: pd.DataFrame
        self: QC 实例
        config: Config 实例

    Returns:
        ModuleResult:
            params: {mcs, reclass_tuple, chunk_results, modules, module_dict,
                     abx_channels}
            review_data: {chunks: [{embedding, cluster_labels, qc_status,
                          reclass_status}, ...]}
    """
    check, markers_filepath = input_check(self)

    markers, abx_channels = read_markers(
        markers_filepath=markers_filepath,
        counterstain_channel=self.counterstainChannel,
        markers_to_exclude=self.markersToExclude, data=None
    )

    abx_channels = [
        i for i in abx_channels
        if i not in self.channelExclusionsClusteringQC]

    reclass_dir = os.path.join(self.outDir, 'metaQC')
    if not os.path.exists(reclass_dir):
        os.makedirs(reclass_dir)

    # Read QC report
    report_path = os.path.join(self.outDir, 'cylinter_report.yml')
    try:
        qc_report = yaml.safe_load(open(report_path))
        if qc_report is None:
            qc_report = {}
        if 'metaQC' not in qc_report or qc_report['metaQC'] is None:
            qc_report['metaQC'] = {}
            qc_report_sorted = sort_qc_report(
                qc_report, module='metaQC', order=None)
            with open(report_path, 'w') as f:
                yaml.dump(qc_report_sorted, f, sort_keys=False,
                          allow_unicode=False)
            qc_report = yaml.safe_load(open(report_path))
    except Exception:
        logger.info(
            'Aborting; QC report missing from CyLinter output directory. '
            'Re-start pipeline from aggregateData module to '
            'initialize QC report.')
        sys.exit()

    modules = ['aggregateData', 'selectROIs', 'intensityFilter',
               'areaFilter', 'cycleCorrelation', 'pruneOutliers']

    module_dict = {}
    for module_idx, module in enumerate(modules):
        mod_data = pd.read_parquet(
            os.path.join(self.outDir, f'checkpoints/{module}.parquet'))
        module_dict[module_idx] = [module, mod_data]

    if not self.metaQC:
        # metaQC disabled — return empty result, data passes through
        return ModuleResult(
            params={
                'mcs': None,
                'reclass_tuple': None,
                'chunk_results': [],
                'modules': modules,
                'module_dict': module_dict,
                'abx_channels': abx_channels,
                'metaQC_enabled': False,
            },
            review_data={'chunks': []},
            metadata={}
        )

    abx_channels_dna = [self.counterstainChannel] + abx_channels

    # Build QCData
    QCData = _build_qc_data(
        self, data, modules, module_dict, abx_channels_dna, reclass_dir)

    if QCData is None:
        logger.info(
            'No data were filtered during prior QC stages. '
            'Returning unfiltered data without reclassification.')
        return ModuleResult(
            params={
                'mcs': None,
                'reclass_tuple': None,
                'chunk_results': [],
                'modules': modules,
                'module_dict': module_dict,
                'abx_channels': abx_channels,
                'metaQC_enabled': True,
                'no_noisy_data': True,
            },
            review_data={'chunks': []},
            metadata={}
        )

    # Get default MCS and reclass_tuple
    mcs = getattr(self, 'default_mcsQC', 200)
    if mcs is None:
        mcs = 200

    reclass_str = getattr(self, 'default_reclass_tuple', '0.75, 0.75')
    if reclass_str is None:
        reclass_str = '0.75, 0.75'
    if isinstance(reclass_str, str):
        reclass_tuple = tuple(float(x.strip()) for x in reclass_str.split(','))
    else:
        reclass_tuple = tuple(reclass_str)

    clean_cutoff, noisy_cutoff = reclass_tuple

    # Chunk QCData
    batch_size = len(QCData) * self.percentDataPerChunk
    if len(QCData) < batch_size * 2:
        num_chunks = 1
        chunks = np.array_split(QCData, num_chunks)
    else:
        num_chunks = math.ceil(len(QCData) / batch_size)
        chunks = np.array_split(QCData, num_chunks)

    # Process each chunk
    chunk_results = []
    review_chunks = []

    for chunk_index, chunk in enumerate(chunks):
        if not isinstance(chunk, pd.DataFrame):
            continue

        logger.info(
            f'Working on data chunk {chunk_index + 1} of {len(chunks)}')

        chunk_dir = os.path.join(reclass_dir, f'chunk_{chunk_index + 1}')
        if not os.path.exists(chunk_dir):
            os.makedirs(chunk_dir)

        # Remove excluded samples and reshuffle
        chunk = chunk[~chunk['Sample'].isin(
            self.samplesToRemoveClusteringQC)]
        chunk = chunk.sample(frac=1.0, random_state=5)

        # Compute or load embedding
        embedding_path = os.path.join(chunk_dir, 'embedding.npy')
        if os.path.exists(embedding_path):
            logger.info(
                f'Embedding for chunk {chunk_index + 1} already exists; '
                'loading.')
            embedding = np.load(embedding_path)
        else:
            startTime = datetime.now()
            logger.info('Computing UMAP embedding...')
            embedding = UMAP(
                n_components=2,
                n_neighbors=self.nNeighborsQC,
                learning_rate=self.learningRateUMAPQC,
                output_metric=self.metricQC,
                min_dist=self.minDistQC,
                repulsion_strength=self.repulsionStrengthQC,
                random_state=3,
                n_epochs=1000,
                init='spectral',
                metric='euclidean',
                metric_kwds=None,
                output_metric_kwds=None,
                n_jobs=-1,
                low_memory=False,
                spread=1.0,
                local_connectivity=1.0,
                set_op_mix_ratio=1.0,
                negative_sample_rate=5,
                transform_queue_size=4.0,
                a=None,
                b=None,
                angular_rp_forest=False,
                target_n_neighbors=-1,
                target_metric='categorical',
                target_metric_kwds=None,
                target_weight=0.5,
                transform_seed=42,
                transform_mode='embedding',
                force_approximation_algorithm=False,
                verbose=False,
                unique=False,
                densmap=False,
                dens_lambda=2.0,
                dens_frac=0.6,
                dens_var_shift=0.1,
                disconnection_distance=None,
                output_dens=False,
            ).fit_transform(chunk[abx_channels_dna])

            logger.info(
                f'Embedding completed in {str(datetime.now() - startTime)}')
            np.save(os.path.join(chunk_dir, 'embedding'), embedding)

        chunk['emb1'] = embedding[:, 0]
        chunk['emb2'] = embedding[:, 1]

        # HDBSCAN clustering with default MCS
        logger.info(f'Clustering with min_cluster_size={mcs}')
        clustering = hdbscan.HDBSCAN(
            min_cluster_size=mcs,
            min_samples=None,
            metric='euclidean', alpha=1.0, p=None,
            algorithm='best', leaf_size=40,
            memory=Memory(location=None),
            approx_min_span_tree=True,
            gen_min_span_tree=False,
            core_dist_n_jobs=-1,
            cluster_selection_method='eom',
            allow_single_cluster=False,
            prediction_data=False,
            match_reference_implementation=False,
        ).fit(chunk[['emb1', 'emb2']])

        chunk['cluster_2d'] = clustering.labels_

        logger.info(
            f'min_cluster_size = {mcs} '
            f'{np.unique(clustering.labels_)}')

        if chunk['cluster_2d'].eq(-1).all():
            logger.warning(
                f'All cells in chunk {chunk_index + 1} were deemed '
                'ambiguous by clustering (assigned to cluster -1). '
                'Try using larger batch size.')

        # Reclassify
        logger.info(
            f'Reclassifying chunk {chunk_index + 1} with '
            f'clean_cutoff={clean_cutoff}, noisy_cutoff={noisy_cutoff}')

        chunk, clean, noisy = _reclassify_chunk(
            chunk, clean_cutoff, noisy_cutoff)

        chunk_results.append({
            'chunk_index': chunk_index,
            'clean': clean,
            'noisy': noisy,
        })

        review_chunks.append({
            'chunk_index': chunk_index,
            'emb1': chunk['emb1'].values.copy(),
            'emb2': chunk['emb2'].values.copy(),
            'cluster_labels': chunk['cluster_2d'].values.copy(),
            'qc_status': chunk['QC_status'].values.copy(),
            'reclass_status': chunk['Reclass'].values.copy()
                if 'Reclass' in chunk.columns
                else np.full(len(chunk), 'unknown'),
        })

    return ModuleResult(
        params={
            'mcs': mcs,
            'reclass_tuple': reclass_tuple,
            'chunk_results': chunk_results,
            'modules': modules,
            'module_dict': module_dict,
            'abx_channels': abx_channels,
            'metaQC_enabled': True,
            'no_noisy_data': False,
        },
        review_data={'chunks': review_chunks},
        metadata={}
    )


def apply(data, params, self, config):
    """根据重分类结果标记 clean/noisy 细胞，过滤 noisy 细胞。

    Args:
        data: pd.DataFrame
        params: dict from compute result
        self: QC 实例
        config: Config 实例

    Returns:
        pd.DataFrame，过滤后的数据
    """
    modules = params['modules']
    module_dict = params['module_dict']
    abx_channels = params['abx_channels']

    if not params.get('metaQC_enabled', True):
        # metaQC disabled — pass through
        # Still need to do log transform + rescale like the original
        pass
    elif params.get('no_noisy_data', False):
        # No noisy data — return data as-is
        return data
    else:
        chunk_results = params['chunk_results']
        mcs = params['mcs']
        reclass_tuple = params['reclass_tuple']

        # Write MCS and reclass thresholds to QC Report
        report_path = os.path.join(self.outDir, 'cylinter_report.yml')
        try:
            qc_report = yaml.safe_load(open(report_path))
            if qc_report is None:
                qc_report = {}
        except Exception:
            qc_report = {}

        if 'metaQC' not in qc_report:
            qc_report['metaQC'] = {}

        qc_report['metaQC']['MCS'] = int(mcs)
        qc_report['metaQC']['reclassThresholds'] = [
            float(reclass_tuple[0]), float(reclass_tuple[1])]

        qc_report_sorted = sort_qc_report(
            qc_report, module='metaQC', order=None)
        with open(report_path, 'w') as f:
            yaml.dump(qc_report_sorted, f, sort_keys=False,
                      allow_unicode=False)

        # Build combined reclass dataframe from all chunks
        reclass = pd.DataFrame(
            columns=['Reclass', 'CellID', 'Sample', 'QC_status',
                     'Filter', 'ChunkIDX'])

        for cr in chunk_results:
            clean = cr['clean'].copy()
            noisy = cr['noisy'].copy()
            clean['ChunkIDX'] = cr['chunk_index']
            noisy['ChunkIDX'] = cr['chunk_index']

            reclass = pd.concat([
                reclass,
                clean[['Reclass', 'CellID', 'Sample', 'QC_status',
                       'Filter', 'ChunkIDX']],
                noisy[['Reclass', 'CellID', 'Sample', 'QC_status',
                       'Filter', 'ChunkIDX']],
            ], axis=0)

        # Get pre-QC data (aggregateData)
        for module_idx, module in enumerate(modules):
            if module_dict[module_idx][0] == 'aggregateData':
                pre_qc = module_dict[module_idx][1].copy()
                pre_qc['handle'] = (
                    pre_qc['CellID'].map(str) + '_' + pre_qc['Sample'])

        # Get post-QC data (last module before metaQC)
        post_qc = module_dict[
            [i for i in module_dict.keys()][-1]][1].copy()
        post_qc['handle'] = (
            post_qc['CellID'].map(str) + '_' + post_qc['Sample'])

        # Get raw values of cells in post_qc data
        cleaned_raw = pre_qc[pre_qc['handle'].isin(post_qc['handle'])]

        # Isolate clean cells reclassified as noisy
        drop = reclass[
            (reclass['Reclass'] == 'noisy') &
            (reclass['QC_status'] == 'clean')
        ].copy()
        if not drop.empty:
            drop['handle'] = (
                drop['CellID'].map(str) + '_' + drop['Sample'])
        else:
            drop['handle'] = pd.Series()

        dropped = cleaned_raw[~cleaned_raw['handle'].isin(drop['handle'])]

        # Isolate noisy cells reclassified as clean
        replace = reclass[
            (reclass['Reclass'] == 'clean') &
            (reclass['QC_status'] == 'noisy')
        ].copy()
        if not replace.empty:
            replace['handle'] = (
                replace['CellID'].map(str) + '_' + replace['Sample'])
        else:
            replace['handle'] = pd.Series()

        replaced = pre_qc[pre_qc['handle'].isin(replace['handle'])]

        data = pd.concat(
            [dropped, replaced], axis=0).reset_index(drop=True)

        # Log transform
        data.loc[:, abx_channels] += 0.001
        data.loc[:, abx_channels] = np.log10(data[abx_channels])

        # Rescale per channel per sample
        for channel in abx_channels:
            for sample in natsorted(data['Sample'].unique()):
                sample_channel_data = data[
                    data['Sample'] == sample][channel]
                scaler = (
                    MinMaxScaler(feature_range=(0, 1), copy=True)
                    .fit(sample_channel_data.values.reshape(-1, 1)))
                rescaled_data = scaler.transform(
                    sample_channel_data.values.reshape(-1, 1))
                rescaled_data = pd.DataFrame(
                    data=rescaled_data,
                    index=sample_channel_data.index,
                ).rename(columns={0: channel})
                data.update(rescaled_data)

        # Drop handle column
        if 'handle' in data.columns:
            data.drop('handle', axis=1, inplace=True)

    return data



def generate_report(review_data, params, report_dir, report_builder=None):
    """生成包含 UMAP 嵌入图（按聚类、QC 状态和重分类状态着色）的 HTML 报告。

    Args:
        review_data: compute 返回的 review_data
        params: dict from compute result
        report_dir: 报告输出目录
        report_builder: ReportBuilder 实例（可选）

    Returns:
        str，生成的 HTML 报告文件路径
    """
    if report_builder is None:
        report_builder = ReportBuilder(
            report_dir=report_dir, module_name='metaQC')

    mcs = params.get('mcs')
    reclass_tuple = params.get('reclass_tuple')

    # Parameter summary
    param_table = {
        'MCS (min_cluster_size)': str(mcs) if mcs is not None else 'N/A',
        'Reclassification Thresholds (clean, noisy)': (
            str(reclass_tuple) if reclass_tuple is not None else 'N/A'),
        'metaQC Enabled': str(params.get('metaQC_enabled', False)),
    }
    report_builder.add_parameter_table(param_table)

    chunks = review_data.get('chunks', [])
    if not chunks:
        report_builder.add_section(
            title='metaQC Summary',
            content='No chunks to display (metaQC disabled or no noisy data).')
        return report_builder.build()

    for chunk_data in chunks:
        chunk_idx = chunk_data['chunk_index']
        emb1 = chunk_data['emb1']
        emb2 = chunk_data['emb2']
        cluster_labels = chunk_data['cluster_labels']
        qc_status = chunk_data['qc_status']
        reclass_status = chunk_data['reclass_status']

        point_size = max(50000 / len(emb1), 0.5) if len(emb1) > 0 else 1.0

        fig, axes = plt.subplots(1, 3, figsize=(18, 6))

        # --- Plot 1: Clusters ---
        ax = axes[0]
        unique_clusters = np.unique(cluster_labels)
        n_clusters = len(unique_clusters)

        if n_clusters > 0:
            try:
                cmap = categorical_cmap(
                    numUniqueSamples=n_clusters,
                    numCatagories=10, cmap='tab10', continuous=False)
                if -1 in unique_clusters:
                    cmap = ListedColormap(
                        np.insert(arr=cmap.colors, obj=0,
                                  values=[0, 0, 0], axis=0))
                    trim = len(cmap.colors) - n_clusters
                    if trim > 0:
                        cmap = ListedColormap(cmap.colors[:-trim])
            except Exception:
                cmap = 'tab10'

            cluster_map = dict(zip(
                sorted(unique_clusters), range(n_clusters)))
            c = [cluster_map[cl] for cl in cluster_labels]
            ax.scatter(emb1, emb2, c=c, cmap=cmap, alpha=1.0,
                       s=point_size, ec='none', linewidth=0.0)

        ax.set_title(f'HDBSCAN Clusters (MCS={mcs})', fontsize=10)
        ax.axis('equal')
        ax.set_xticks([])
        ax.set_yticks([])
        ax.grid(False)

        # Legend for clusters
        legend_elements = []
        for cl in sorted(unique_clusters):
            label = f'Cluster {cl}' if cl != -1 else 'Noise (-1)'
            idx_in_map = cluster_map.get(cl, 0)
            try:
                color = cmap.colors[idx_in_map] if hasattr(cmap, 'colors') else 'gray'
            except (IndexError, AttributeError):
                color = 'gray'
            legend_elements.append(
                Line2D([0], [0], marker='o', color='none', label=label,
                       markerfacecolor=color, markeredgecolor='none',
                       lw=0.001, markersize=6))
        ax.legend(handles=legend_elements, prop={'size': 7},
                  loc='upper left', frameon=False)

        # --- Plot 2: QC Status ---
        ax = axes[1]
        status_cmap = ListedColormap(
            np.array([[0.91, 0.29, 0.235], [0.18, 0.16, 0.15]]))
        unique_statuses = sorted(np.unique(qc_status))
        status_map = dict(zip(unique_statuses, range(len(unique_statuses))))
        c = [status_map.get(s, 0) for s in qc_status]
        ax.scatter(emb1, emb2, c=c, cmap=status_cmap, alpha=1.0,
                   s=point_size, ec='none', linewidth=0.0)
        ax.set_title('QC Status', fontsize=10)
        ax.axis('equal')
        ax.set_xticks([])
        ax.set_yticks([])
        ax.grid(False)

        legend_elements = []
        for e, s in enumerate(unique_statuses):
            try:
                color = status_cmap.colors[e]
            except (IndexError, AttributeError):
                color = 'gray'
            legend_elements.append(
                Line2D([0], [0], marker='o', color='none', label=s,
                       markerfacecolor=color, markeredgecolor='none',
                       lw=0.001, markersize=8))
        ax.legend(handles=legend_elements, prop={'size': 8},
                  loc='upper left', frameon=False)

        # --- Plot 3: Reclassification ---
        ax = axes[2]
        reclass_cmap = ListedColormap(
            np.array([[0.91, 0.29, 0.235], [0.18, 0.16, 0.15]]))
        unique_reclass = sorted(np.unique(reclass_status))
        reclass_map = dict(zip(unique_reclass, range(len(unique_reclass))))
        c = [reclass_map.get(r, 0) for r in reclass_status]
        ax.scatter(emb1, emb2, c=c, cmap=reclass_cmap, alpha=1.0,
                   s=point_size, ec='none', linewidth=0.0)
        ax.set_title('Reclassification', fontsize=10)
        ax.axis('equal')
        ax.set_xticks([])
        ax.set_yticks([])
        ax.grid(False)

        legend_elements = []
        for e, r in enumerate(unique_reclass):
            try:
                color = reclass_cmap.colors[e]
            except (IndexError, AttributeError):
                color = 'gray'
            legend_elements.append(
                Line2D([0], [0], marker='o', color='none', label=r,
                       markerfacecolor=color, markeredgecolor='none',
                       lw=0.001, markersize=8))
        ax.legend(handles=legend_elements, prop={'size': 8},
                  loc='upper left', frameon=False)

        fig.suptitle(f'Chunk {chunk_idx + 1}', fontsize=12, y=1.02)
        fig.tight_layout()

        report_builder.add_section(
            title=f'Chunk {chunk_idx + 1}',
            content=(
                f'Cells: {len(emb1)}, '
                f'Clusters: {len(unique_clusters)}, '
                f'MCS: {mcs}'),
            figures=[fig])

    return report_builder.build()



def metaQC(data, self, args):
    """metaQC 模块入口函数。

    内部调用 compute → apply → generate_report。

    Args:
        data: pd.DataFrame
        self: QC 实例
        args: Config 实例

    Returns:
        pd.DataFrame，处理后的数据
    """
    print()

    check, markers_filepath = input_check(self)

    markers, abx_channels = read_markers(
        markers_filepath=markers_filepath,
        counterstain_channel=self.counterstainChannel,
        markers_to_exclude=self.markersToExclude, data=None
    )

    # 1. compute
    result = compute(data, self, args)

    # 2. apply
    data = apply(data, result.params, self, args)

    # 3. generate_report
    report_dir = os.path.join(self.outDir, 'reports')
    try:
        report_path = generate_report(
            review_data=result.review_data,
            params=result.params,
            report_dir=report_dir)
        logger.info(f'Report generated: {report_path}')
    except Exception as e:
        logger.warning(f'Failed to generate report: {e}')

    # Compute QC stage statistics (pie chart)
    modules = result.params['modules']
    module_dict = result.params['module_dict']

    reclass_dir = os.path.join(self.outDir, 'metaQC')

    if self.metaQC and not result.params.get('no_noisy_data', False):
        # Build reclass from chunk_results for stats
        chunk_results = result.params['chunk_results']
        reclass = pd.DataFrame(
            columns=['Reclass', 'CellID', 'Sample', 'QC_status', 'Filter'])
        for cr in chunk_results:
            clean = cr['clean'].copy()
            noisy = cr['noisy'].copy()
            reclass = pd.concat([
                reclass,
                clean[['Reclass', 'CellID', 'Sample', 'QC_status', 'Filter']],
                noisy[['Reclass', 'CellID', 'Sample', 'QC_status', 'Filter']],
            ], axis=0)

        replace = reclass[
            (reclass['Reclass'] == 'clean') &
            (reclass['QC_status'] == 'noisy')]
        drop = reclass[
            (reclass['Reclass'] == 'noisy') &
            (reclass['QC_status'] == 'clean')]
    else:
        replace = pd.DataFrame(columns=['Filter'])
        drop = pd.DataFrame(columns=['QC_status'])

    qc_dict = {}
    for module_idx, module in enumerate(modules):
        mod_name = module_dict[module_idx][0]
        mod_data = len(module_dict[module_idx][1])

        if mod_name not in ['aggregateData', 'selectROIs']:
            if self.metaQC and not result.params.get('no_noisy_data', False):
                qc_dict[mod_name] = mod_data + len(
                    replace[replace['Filter'] == mod_name])
            else:
                qc_dict[mod_name] = mod_data
        elif mod_name == 'selectROIs':
            if self.metaQC and not result.params.get('no_noisy_data', False):
                if self.delintMode:
                    qc_dict[mod_name] = mod_data + len(
                        replace[replace['Filter'] == mod_name])
                else:
                    qc_dict[mod_name] = mod_data
            else:
                qc_dict[mod_name] = mod_data
        elif mod_name == 'aggregateData':
            qc_dict[mod_name] = mod_data

    if self.metaQC and not result.params.get('no_noisy_data', False):
        meta_qc = len(drop[drop['QC_status'] == 'clean'])
        qc_dict['metaQC'] = meta_qc
    else:
        qc_dict['metaQC'] = 0

    percents = {}
    qc_keys = list(qc_dict)
    for i in range(len(modules) - 1):
        if qc_dict[qc_keys[0]] > 0:
            percent = (
                (qc_dict[qc_keys[i]] -
                 qc_dict[qc_keys[i + 1]]) / qc_dict[qc_keys[0]]) * 100
        else:
            percent = 0
        percents[qc_keys[i + 1]] = percent

    if qc_dict[qc_keys[0]] > 0:
        percents['metaQC'] = (
            qc_dict[qc_keys[-1]] / qc_dict[qc_keys[0]]) * 100
    else:
        percents['metaQC'] = 0

    percents['residual'] = 100 - sum(percents.values())

    # Plot pie chart
    try:
        labels = list(percents.keys())
        sizes = list(percents.values())
        explode = [0.0] * len(sizes)
        theme = plt.get_cmap('Set2')

        fig1, ax1 = plt.subplots()
        ax1.set_prop_cycle('color', [theme(1.0 * i / len(sizes))
                                     for i in range(len(sizes))])
        patches, texts, autotexts = ax1.pie(
            sizes, explode=explode, labels=labels, autopct='%1.2f%%',
            shadow=False, startangle=90)
        for i in range(len(texts)):
            texts[i].set_fontsize(4)
            autotexts[i].set_fontsize(4)
        ax1.axis('equal')
        plt.savefig(
            os.path.join(reclass_dir, 'censored_by_stage.pdf'),
            bbox_inches='tight')
        plt.close('all')
    except Exception as e:
        logger.warning(f'Failed to generate pie chart: {e}')

    data = reorganize_dfcolumns(data, markers, 2)

    print()
    print()
    return data
