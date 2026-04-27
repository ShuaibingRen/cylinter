import os
import sys
import yaml
import logging
import math

import numpy as np
import pandas as pd

from natsort import natsorted
from itertools import product
from datetime import datetime

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.lines import Line2D
from matplotlib.colors import ListedColormap
from mpl_toolkits.axes_grid1 import make_axes_locatable

import seaborn as sns

from umap import UMAP
from sklearn.manifold import TSNE
import hdbscan
from joblib import Memory

from sklearn.metrics import silhouette_samples, silhouette_score

from ..utils import (
    ModuleResult, input_check, read_markers, categorical_cmap,
    cluster_expression, reorganize_dfcolumns, sort_qc_report,
    log_banner, log_multiline
)
from ..report_builder import ReportBuilder

logger = logging.getLogger(__name__)

# Default candidate MCS values for automatic search
DEFAULT_MCS_CANDIDATES = [50, 100, 200, 300, 500, 1000]
DEFAULT_FALLBACK_MCS = 200


def compute(data, self, config):
    """在候选 MCS 值上搜索最优聚类参数。

    候选 MCS: [50, 100, 200, 300, 500, 1000]（可通过 override 自定义）
    选择标准: 最高平均 Silhouette Score

    Args:
        data: pd.DataFrame，包含所有样本和通道的数据
        self: QC 实例，包含 clustering 相关配置
        config: Config 实例

    Returns:
        ModuleResult:
            params: {mcs: int, silhouette_scores: {mcs: score, ...},
                     abx_channels: list, markers: DataFrame}
            review_data: {embedding: ndarray, cluster_labels: ndarray,
                          silhouette_plot_data: dict, emb_dim: int,
                          data_for_emb_channels: DataFrame}
    """
    check, markers_filepath = input_check(self)

    # read marker metadata
    markers, abx_channels = read_markers(
        markers_filepath=markers_filepath,
        counterstain_channel=self.counterstainChannel,
        markers_to_exclude=self.markersToExclude, data=None
    )

    # drop antibody channel exclusions for clustering
    abx_channels = [
        i for i in abx_channels if i not in self.channelExclusionsClustering
    ]

    # create N-dimensional clustering subdirectory if it hasn't already
    dim_dir = os.path.join(
        self.outDir, 'clustering', f'{self.dimensionEmbedding}d'
    )
    if not os.path.exists(dim_dir):
        os.makedirs(dim_dir)

    # read QC report
    report_path = os.path.join(self.outDir, 'cylinter_report.yml')
    try:
        qc_report = yaml.safe_load(open(report_path))
        if qc_report is None:
            qc_report = {}
        if 'clustering' not in qc_report or qc_report['clustering'] is None:
            qc_report['clustering'] = {}
            qc_report_sorted = sort_qc_report(
                qc_report, module='clustering', order=None
            )
            with open(report_path, 'w') as f:
                yaml.dump(
                    qc_report_sorted, f, sort_keys=False, allow_unicode=False
                )
    except Exception:
        logger.info(
            'Aborting; QC report missing from CyLinter output directory. '
            'Re-start pipeline from aggregateData module to '
            'initialize QC report.'
        )
        sys.exit()

    ###########################################################################
    # Prepare data: sample filtering and subsampling

    data = data[~data['Sample'].isin(self.samplesToRemoveClustering)]

    # pick a random seed for reproducibility
    random_state = 5
    frac = self.fracForEmbedding

    if self.normalizeTissueCounts:

        if frac <= 0:
            raise ValueError(
                '`fracForEmbedding` must be > 0. '
                'Zero or negative values are not allowed because '
                'they produce an empty dataset.'
            )

        elif frac >= 1.0:
            data = data.copy()

        else:
            logger.info(
                'Performing weighted sampling of cells from tissues...'
            )
            logger.info(
                'Check that resulting cell counts below '
                'are similar across samples.'
            )
            logger.info(
                'If not, try embedding a smaller fraction of data '
                'with the fracForEmbedding configuration setting.'
            )

            groups = data.groupby('Sample')
            sample_sizes = groups.size()

            sample_weights = pd.DataFrame({
                'weights': 1 / (sample_sizes * len(sample_sizes))
            })

            weights = data[['Sample']].merge(
                sample_weights,
                left_on='Sample',
                right_index=True
            )['weights']

            try:
                data = data.sample(
                    frac=frac,
                    replace=False,
                    weights=weights,
                    random_state=random_state,
                    axis=0
                )

            except ValueError as e:
                if 'Weighted sampling cannot be achieved' in str(e):
                    raise ValueError(
                        'Weighted sampling without replacement failed due '
                        'to an incompatible weight distribution. Sampling '
                        'with replacement is not allowed because duplicate '
                        'rows (cells) are not permitted. Reduce '
                        '`fracForEmbedding` or set it to 1.0 '
                        'to select all cells.'
                    ) from None
                raise

        log_banner(logger.info, 'Cell counts:')
        log_multiline(
            logger.info,
            data.groupby(['Sample']).size().to_string(index=True)
        )

    else:
        data = data.sample(
            frac=frac,
            replace=False,
            random_state=random_state
        )

    data.reset_index(drop=True, inplace=True)

    ###########################################################################
    # Compute or load embedding

    if os.path.exists(os.path.join(dim_dir, 'embedding.npy')):

        embedding = np.load(os.path.join(dim_dir, 'embedding.npy'))

        if embedding.shape[1] == 2:
            try:
                data['emb1'] = embedding[:, 0]
                data['emb2'] = embedding[:, 1]
                clustering_input = data[['emb1', 'emb2']]
            except ValueError:
                logger.info(
                    'Aborting; the number of rows in the dataframe differs '
                    'from embedding.npy. Ensure that the dataframe contains '
                    'the same cells referred to in the embedding or re-embed '
                    'the current dataframe after removing the existing '
                    'embedding.'
                )
                sys.exit()

        elif embedding.shape[1] == 3:
            try:
                data['emb1'] = embedding[:, 0]
                data['emb2'] = embedding[:, 1]
                data['emb3'] = embedding[:, 2]
                clustering_input = data[['emb1', 'emb2', 'emb3']]
            except ValueError:
                logger.info(
                    'Aborting; the number of rows in the dataframe differs '
                    'from the embedding. Ensure that the dataframe contains '
                    'the same cells referred to in the embedding or re-embed '
                    'the current dataframe after removing the existing '
                    'embedding.'
                )
                sys.exit()

    else:
        # exit program if dimensionEmbedding configuration is not 2 or 3
        if self.dimensionEmbedding not in [2, 3]:
            logger.info('Embedding dimension must be set to 2 or 3.')
            sys.exit()

        startTime = datetime.now()

        if self.embeddingAlgorithm == 'TSNE':
            logger.info('Computing TSNE embedding.')
            embedding = TSNE(
                n_components=self.dimensionEmbedding,
                perplexity=self.perplexity,
                early_exaggeration=self.earlyExaggeration,
                learning_rate=self.learningRateTSNE,
                metric=self.metric,
                random_state=self.randomStateTSNE,
                init='pca', n_jobs=-1).fit_transform(data[abx_channels])

        elif self.embeddingAlgorithm == 'UMAP':
            logger.info('Computing UMAP embedding.')
            embedding = UMAP(
                n_components=self.dimensionEmbedding,
                n_neighbors=self.nNeighbors,
                learning_rate=self.learningRateUMAP,
                output_metric=self.metric,
                min_dist=self.minDist,
                repulsion_strength=self.repulsionStrength,
                random_state=self.randomStateUMAP,
                n_epochs=1000,
                init='spectral',
                metric='euclidean',
                metric_kwds=None,
                output_metric_kwds=None,
                n_jobs=-1,
                low_memory=False,
                spread=1.0,
                local_connectivity=1.0,
                set_op_mix_ratio=0.5,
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
                output_dens=False).fit_transform(data[abx_channels])

        logger.info(
            'Embedding completed in ' + str(datetime.now() - startTime)
        )

        np.save(os.path.join(dim_dir, 'embedding.npy'), embedding)

        if embedding.shape[1] == 2:
            data['emb1'] = embedding[:, 0]
            data['emb2'] = embedding[:, 1]
            clustering_input = data[['emb1', 'emb2']]

        elif embedding.shape[1] == 3:
            data['emb1'] = embedding[:, 0]
            data['emb2'] = embedding[:, 1]
            data['emb3'] = embedding[:, 2]
            clustering_input = data[['emb1', 'emb2', 'emb3']]

    ###########################################################################
    # Save per-channel embedding plot (if not already saved)

    if not os.path.exists(os.path.join(dim_dir, 'emb_channels.png')):

        logger.info('Coloring embedding by channel')

        ncols = 10
        nrows = math.ceil(len(abx_channels) / ncols)

        fig = plt.figure(figsize=(ncols, nrows))
        gs = plt.GridSpec(nrows=nrows, ncols=ncols, figure=fig)

        subsample_size = 50000
        if len(data) < subsample_size:
            plot_sample = data.sample(n=len(data))
        else:
            plot_sample = data.sample(n=subsample_size)

        point_size = 5000 / len(data) if len(data) >= 20000 else 4

        for e, ax_pos in enumerate(product(range(nrows), range(ncols))):

            if e < len(abx_channels):
                ch = abx_channels[e]

                if embedding.shape[1] == 3:
                    ax = fig.add_subplot(
                        gs[ax_pos[0], ax_pos[1]], projection='3d')
                    ax.view_init(azim=-130, elev=10)
                    plot = ax.scatter(
                        plot_sample['emb1'], plot_sample['emb2'],
                        plot_sample['emb3'],
                        c=plot_sample[ch], s=point_size, lw=0.0, alpha=1.0,
                        cmap='magma'
                    )
                    ax.set_aspect('auto')
                    ax.xaxis.set_ticklabels([])
                    ax.yaxis.set_ticklabels([])
                    ax.zaxis.set_ticklabels([])
                else:
                    ax = fig.add_subplot(gs[ax_pos[0], ax_pos[1]])
                    plot = ax.scatter(
                        plot_sample['emb1'], plot_sample['emb2'],
                        c=plot_sample[ch],
                        s=point_size, lw=0.0, alpha=1.0, cmap='magma'
                    )
                    ax.set_aspect('equal')
                    ax.axis('off')

                ax.set_title(ch, fontdict={'fontsize': 6}, pad=-0.1)

            if e == len(abx_channels) - 1:
                divider = make_axes_locatable(ax)
                if embedding.shape[1] == 2:
                    cax = divider.append_axes('right', size='5%', pad=0.0)
                    cbar = fig.colorbar(plot, cax=cax)
                    cax.tick_params(labelsize=4)
                    cbar.outline.set_edgecolor('k')
                    cbar.outline.set_linewidth(0.2)
                    cbar.ax.tick_params(
                        which='both', labelsize=3, width=0.2, length=2, pad=0
                    )

        plt.tight_layout()
        plt.savefig(os.path.join(dim_dir, 'emb_channels.png'), dpi=800)
        plt.close('all')

    ###########################################################################
    # Automatic MCS search using Silhouette Score

    # Determine candidate MCS values (support override)
    mcs_candidates = list(DEFAULT_MCS_CANDIDATES)

    # Check for override via config or override_loader
    # The override key is 'mcs_candidates'
    if hasattr(config, 'get_module_overrides'):
        overrides = config.get_module_overrides('clustering')
        if 'mcs_candidates' in overrides:
            mcs_candidates = list(overrides['mcs_candidates'])
            logger.info(
                f'Using override MCS candidates: {mcs_candidates}')

    logger.info(f'Searching MCS candidates: {mcs_candidates}')

    silhouette_scores = {}
    all_noise = True

    for mcs in mcs_candidates:
        logger.info(f'Trying min_cluster_size = {mcs}')

        clust = hdbscan.HDBSCAN(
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
            match_reference_implementation=False).fit(clustering_input)

        labels = clust.labels_
        unique_labels = np.unique(labels)

        logger.info(
            f'  min_cluster_size = {mcs} -> clusters: {unique_labels}'
        )

        # Check if all points are noise
        non_noise = labels[labels != -1]
        if len(non_noise) == 0 or len(np.unique(non_noise)) < 2:
            logger.info(
                f'  MCS={mcs}: all noise or < 2 clusters, '
                'skipping silhouette scoring.'
            )
            silhouette_scores[mcs] = None
            continue

        all_noise = False

        # Compute silhouette score on non-noise points
        # Subsample for efficiency
        silho_input = clustering_input.copy()
        silho_input['_labels'] = labels
        silho_input = silho_input[silho_input['_labels'] != -1]
        silho_subset = silho_input.head(50000)

        embed_cols = [c for c in silho_subset.columns if c.startswith('emb')]

        try:
            silhouette_avg = silhouette_score(
                silho_subset[embed_cols],
                silho_subset['_labels']
            )
        except Exception as e:
            logger.warning(
                f'  Silhouette score computation failed for MCS={mcs}: {e}'
            )
            silhouette_scores[mcs] = None
            continue

        n_clusters = len(silho_input['_labels'].unique())
        total_clusters = len(np.unique(labels[labels != -1]))

        logger.info(
            f'  MCS={mcs}: average silhouette score for '
            f'{n_clusters}/{total_clusters} clusters = {silhouette_avg:.4f}'
        )

        silhouette_scores[mcs] = float(silhouette_avg)

    ###########################################################################
    # Select optimal MCS

    if all_noise:
        # All candidates produced all-noise results -> fallback
        best_mcs = DEFAULT_FALLBACK_MCS
        logger.warning(
            f'All candidate MCS values produced all-noise clustering results. '
            f'Falling back to default MCS={best_mcs}.'
        )
    else:
        # Select MCS with highest silhouette score
        valid_scores = {
            k: v for k, v in silhouette_scores.items() if v is not None
        }
        best_mcs = max(valid_scores, key=valid_scores.get)
        logger.info(
            f'Best MCS = {best_mcs} with silhouette score = '
            f'{valid_scores[best_mcs]:.4f}'
        )

    ###########################################################################
    # Run final clustering with best MCS to get review data

    final_clust = hdbscan.HDBSCAN(
        min_cluster_size=best_mcs,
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
        match_reference_implementation=False).fit(clustering_input)

    final_labels = final_clust.labels_
    data[f'cluster_{self.dimensionEmbedding}d'] = final_labels

    # Compute silhouette data for the final clustering (for report)
    silhouette_plot_data = None
    non_noise_final = final_labels[final_labels != -1]
    if len(non_noise_final) > 0 and len(np.unique(non_noise_final)) >= 2:
        silho_input = clustering_input.copy()
        silho_input['_labels'] = final_labels
        silho_input = silho_input[silho_input['_labels'] != -1]
        silho_subset = silho_input.head(50000)
        embed_cols = [c for c in silho_subset.columns if c.startswith('emb')]

        try:
            sample_silhouette_values = silhouette_samples(
                silho_subset[embed_cols],
                silho_subset['_labels']
            )
            final_silhouette_avg = silhouette_score(
                silho_subset[embed_cols],
                silho_subset['_labels']
            )
            silhouette_plot_data = {
                'sample_values': sample_silhouette_values,
                'labels': silho_subset['_labels'].values,
                'avg_score': float(final_silhouette_avg),
            }
        except Exception as e:
            logger.warning(f'Failed to compute silhouette data: {e}')

    return ModuleResult(
        params={
            'mcs': int(best_mcs),
            'silhouette_scores': silhouette_scores,
            'abx_channels': abx_channels,
            'markers': markers,
        },
        review_data={
            'embedding': embedding,
            'cluster_labels': final_labels.copy(),
            'silhouette_plot_data': silhouette_plot_data,
            'silhouette_scores': silhouette_scores,
            'emb_dim': self.dimensionEmbedding,
            'data_for_plots': data.copy(),
        },
        metadata={}
    )


def apply(data_from_compute, params, self, config):
    """使用最优 MCS 执行最终聚类，将聚类标签添加到数据中。

    Note: data_from_compute is the data already processed in compute
    (with embedding columns and cluster labels). We use it directly
    since compute already ran the final clustering.

    Args:
        data_from_compute: pd.DataFrame from compute (with cluster labels)
        params: dict from compute result
        self: QC 实例
        config: Config 实例

    Returns:
        pd.DataFrame，包含聚类标签的数据
    """
    best_mcs = params['mcs']
    silhouette_scores = params['silhouette_scores']
    markers = params['markers']

    # Write to QC Report
    report_path = os.path.join(self.outDir, 'cylinter_report.yml')
    try:
        qc_report = yaml.safe_load(open(report_path))
        if qc_report is None:
            qc_report = {}
    except Exception:
        qc_report = {}

    if 'clustering' not in qc_report:
        qc_report['clustering'] = {}

    qc_report['clustering'][f'MCS_{self.dimensionEmbedding}d'] = int(best_mcs)

    # Write silhouette scores to QC report
    scores_for_report = {}
    for mcs_val, score in silhouette_scores.items():
        if score is not None:
            scores_for_report[int(mcs_val)] = round(float(score), 4)
        else:
            scores_for_report[int(mcs_val)] = 'all_noise'
    qc_report['clustering']['silhouette_scores'] = scores_for_report

    qc_report_sorted = sort_qc_report(
        qc_report, module='clustering', order=None
    )
    with open(report_path, 'w') as f:
        yaml.dump(qc_report_sorted, f, sort_keys=False, allow_unicode=False)

    logger.info(f'Applied min_cluster_size = {best_mcs}')

    # The data already has cluster labels from compute
    # Reorganize columns
    data_from_compute = reorganize_dfcolumns(
        data_from_compute, markers, self.dimensionEmbedding
    )

    # Save dataframe in standard CSV format for analysis outside CyLinter
    csv_path = os.path.join(
        self.outDir, 'checkpoints', 'clustering.csv')
    data_from_compute.to_csv(csv_path, index=False)

    return data_from_compute



def generate_report(review_data, params, report_dir, report_builder=None):
    """生成包含 UMAP 嵌入图（按聚类着色）和轮廓系数图的 HTML 报告。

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
            report_dir=report_dir, module_name='clustering'
        )

    best_mcs = params['mcs']
    silhouette_scores = params.get('silhouette_scores', {})
    emb_dim = review_data.get('emb_dim', 2)

    # Parameter summary table
    param_table = {
        'Best MCS (min_cluster_size)': str(best_mcs),
        'Embedding Dimension': str(emb_dim),
    }
    for mcs_val, score in sorted(silhouette_scores.items()):
        if score is not None:
            param_table[f'Silhouette Score (MCS={mcs_val})'] = f'{score:.4f}'
        else:
            param_table[f'Silhouette Score (MCS={mcs_val})'] = 'all noise'
    report_builder.add_parameter_table(param_table)

    embedding = review_data.get('embedding')
    cluster_labels = review_data.get('cluster_labels')
    silhouette_plot_data = review_data.get('silhouette_plot_data')
    data_for_plots = review_data.get('data_for_plots')

    if embedding is None or cluster_labels is None:
        report_builder.add_section(
            title='Clustering Summary',
            content='No embedding data available.')
        return report_builder.build()

    # Define point size
    n_points = len(cluster_labels)
    point_size = max(5000 / n_points, 0.5) if n_points >= 20000 else 4

    ###########################################################################
    # Plot 1: UMAP embedding colored by cluster

    unique_clusters = np.unique(cluster_labels)
    n_clusters = len(unique_clusters)

    if emb_dim == 2 and embedding.shape[1] >= 2:
        fig_emb, ax = plt.subplots(figsize=(10, 8))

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

            ax.scatter(
                embedding[:, 0], embedding[:, 1],
                c=c, cmap=cmap, alpha=1.0,
                s=point_size, ec='none', linewidth=0.0)

        ax.set_title(f'HDBSCAN Clustering (MCS={best_mcs})', fontsize=12)
        ax.set_aspect('equal')
        ax.set_xticks([])
        ax.set_yticks([])
        ax.grid(False)

        # Legend
        legend_elements = []
        abx_channels = params.get('abx_channels', [])
        for e, cl in enumerate(sorted(unique_clusters)):
            if data_for_plots is not None and abx_channels:
                try:
                    hi_markers = cluster_expression(
                        df=data_for_plots, markers=abx_channels,
                        cluster=cl, num_proteins=3,
                        clus_dim=emb_dim
                    )
                except Exception:
                    hi_markers = ''
            else:
                hi_markers = ''

            label = f'C{cl}: {hi_markers}' if cl != -1 else f'Noise (-1)'
            try:
                color = cmap.colors[e] if hasattr(cmap, 'colors') else 'gray'
            except (IndexError, AttributeError):
                color = 'gray'
            legend_elements.append(
                Line2D([0], [0], marker='o', color='none', label=label,
                       markerfacecolor=color, markeredgecolor='none',
                       lw=0.001, markersize=8))

        ax.legend(
            handles=legend_elements, prop={'size': 7},
            loc='upper left', frameon=False)

        fig_emb.tight_layout()

        report_builder.add_section(
            title=f'UMAP Embedding (MCS={best_mcs})',
            content=(
                f'Total cells: {n_points}, '
                f'Clusters: {n_clusters} '
                f'(including noise)'),
            figures=[fig_emb])

    elif emb_dim == 3 and embedding.shape[1] >= 3:
        fig_emb = plt.figure(figsize=(10, 8))
        ax = fig_emb.add_subplot(111, projection='3d')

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

            ax.scatter(
                embedding[:, 0], embedding[:, 1], embedding[:, 2],
                c=c, cmap=cmap, alpha=1.0,
                s=point_size, ec='none', linewidth=0.0)

        ax.set_title(f'HDBSCAN Clustering (MCS={best_mcs})', fontsize=12)
        ax.set_xticklabels([])
        ax.set_yticklabels([])
        ax.set_zticklabels([])

        fig_emb.tight_layout()

        report_builder.add_section(
            title=f'3D Embedding (MCS={best_mcs})',
            content=f'Total cells: {n_points}, Clusters: {n_clusters}',
            figures=[fig_emb])

    ###########################################################################
    # Plot 2: Silhouette coefficient plot

    if silhouette_plot_data is not None:
        sample_values = silhouette_plot_data['sample_values']
        labels = silhouette_plot_data['labels']
        avg_score = silhouette_plot_data['avg_score']

        unique_labels_silho = sorted(np.unique(labels))
        n_clusters_silho = len(unique_labels_silho)

        try:
            cmap_silho = categorical_cmap(
                numUniqueSamples=n_clusters_silho,
                numCatagories=10, cmap='tab10', continuous=False)
        except Exception:
            cmap_silho = None

        silhouette_spacer = 1000

        fig_silho, (ax1, ax2) = plt.subplots(1, 2, figsize=(16, 7))

        ax1.set_xlim([-1, 1])
        ax1.set_ylim(
            [0, len(labels) + (n_clusters_silho + 1) * silhouette_spacer])

        y_lower = silhouette_spacer
        for i in unique_labels_silho:
            ith_values = sample_values[labels == i]
            ith_values = np.sort(ith_values)
            size_cluster_i = ith_values.shape[0]
            y_upper = y_lower + size_cluster_i

            try:
                color = cmap_silho.colors[
                    unique_labels_silho.index(i)]
            except (IndexError, AttributeError):
                color = 'gray'

            ax1.fill_betweenx(
                np.arange(y_lower, y_upper), 0, ith_values,
                facecolor=color, edgecolor=color, alpha=0.7)

            ax1.text(
                0.0, y_lower + 0.5 * size_cluster_i, str(i),
                fontdict={'size': max(20 / np.log(max(n_clusters_silho, 2)), 6)})

            y_lower = y_upper + silhouette_spacer

        ax1.set_title('Silhouette Plot', fontsize=12)
        ax1.set_xlabel('Silhouette Coefficients')
        ax1.set_ylabel('Cluster label')
        ax1.axvline(x=avg_score, color='r', lw=0.75, linestyle='--')
        ax1.set_yticks([])

        # Right panel: embedding colored by cluster (for silhouette context)
        if embedding.shape[1] >= 2:
            # Use non-noise subset for coloring
            non_noise_mask = cluster_labels != -1
            if non_noise_mask.any():
                non_noise_labels = cluster_labels[non_noise_mask]
                non_noise_emb = embedding[non_noise_mask]

                unique_nn = sorted(np.unique(non_noise_labels))
                nn_map = dict(zip(unique_nn, range(len(unique_nn))))
                c_nn = [nn_map[cl] for cl in non_noise_labels]

                ax2.scatter(
                    non_noise_emb[:, 0], non_noise_emb[:, 1],
                    c=c_nn, cmap=cmap_silho, alpha=1.0,
                    s=point_size, ec='none', linewidth=0.0)

                # Plot cluster centers
                cluster_centers = pd.DataFrame(
                    index=unique_nn)
                for cl in unique_nn:
                    mask = non_noise_labels == cl
                    cluster_centers.loc[cl, 'emb1'] = non_noise_emb[mask, 0].mean()
                    cluster_centers.loc[cl, 'emb2'] = non_noise_emb[mask, 1].mean()

                ax2.scatter(
                    cluster_centers['emb1'], cluster_centers['emb2'],
                    marker='o', c='white', alpha=1, s=125, edgecolor='k')

                for idx, row in cluster_centers.iterrows():
                    ax2.scatter(
                        row['emb1'], row['emb2'],
                        marker=f'${idx}$',
                        alpha=1, s=40, edgecolor='k')

        ax2.set_title('Clustering', fontsize=12)
        ax2.set_xlabel('Feature Space 1')
        ax2.set_ylabel('Feature Space 2')

        fig_silho.suptitle(
            f'MCS={best_mcs}, average silhouette score = {avg_score:.4f}',
            fontsize=14, fontweight='bold')

        fig_silho.tight_layout()

        report_builder.add_section(
            title='Silhouette Analysis',
            content=(
                f'Average silhouette score: {avg_score:.4f}, '
                f'MCS: {best_mcs}'),
            figures=[fig_silho])

    ###########################################################################
    # Plot 3: Silhouette scores across MCS candidates

    scores_data = review_data.get('silhouette_scores', {})
    valid_mcs = []
    valid_scores = []
    for mcs_val in sorted(scores_data.keys()):
        score = scores_data[mcs_val]
        if score is not None:
            valid_mcs.append(mcs_val)
            valid_scores.append(score)

    if len(valid_mcs) > 1:
        fig_sweep, ax = plt.subplots(figsize=(8, 5))
        ax.plot(valid_mcs, valid_scores, 'o-', color='steelblue',
                linewidth=2, markersize=8)
        ax.axvline(x=best_mcs, color='r', linestyle='--', linewidth=1.5,
                   label=f'Best MCS = {best_mcs}')
        ax.set_xlabel('Min Cluster Size (MCS)', fontsize=11)
        ax.set_ylabel('Average Silhouette Score', fontsize=11)
        ax.set_title('MCS Search Results', fontsize=12)
        ax.legend(fontsize=10)
        ax.grid(True, alpha=0.3)
        fig_sweep.tight_layout()

        report_builder.add_section(
            title='MCS Search Results',
            content=(
                f'Searched {len(scores_data)} candidates, '
                f'{len(valid_mcs)} produced valid clusters.'),
            figures=[fig_sweep])

    return report_builder.build()


# 顶层入口函数
def clustering(data, self, args):
    """clustering 模块入口函数。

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

    # read marker metadata
    markers, abx_channels = read_markers(
        markers_filepath=markers_filepath,
        counterstain_channel=self.counterstainChannel,
        markers_to_exclude=self.markersToExclude, data=None
    )

    # 1. compute：搜索最优 MCS
    result = compute(data, self, args)

    # 2. apply：使用最优 MCS 执行最终聚类
    # Note: compute already ran the final clustering on the processed data.
    # We pass the data from compute's review_data which has cluster labels.
    data_with_clusters = result.review_data.get('data_for_plots', data)
    data = apply(data_with_clusters, result.params, self, args)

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

    print()
    print()
    return data
