"""CyLinter Refilter Engine.

对已有的 parquet 表格重新应用单个或多个过滤模块的 apply 函数，
无需重跑整个串行流程。

用法（通过 CLI）::

    cylinter config.yml --refilter selectROIs --inpar input.parquet --outpar output.parquet
    cylinter config.yml --refilter selectROIs,intensityFilter --inpar in.parquet --outpar out.parquet
"""

import os
import sys
import logging
from pathlib import Path

import yaml
import pandas as pd
import pyarrow
import pyarrow.parquet

from .pipeline import REFACTORED_MODULES
from . import components
from .utils import input_check, read_markers, sort_qc_report
from .geojson_utils import load_geojson

logger = logging.getLogger(__name__)


# 每个模块的 apply 函数所需的关键列
_REQUIRED_COLUMNS = {
    'selectROIs': ['X_centroid', 'Y_centroid', 'CellID', 'Sample'],
    'intensityFilter': ['CellID', 'Sample'],
    'areaFilter': ['CellID', 'Sample', 'Area'],
    'cycleCorrelation': ['CellID', 'Sample'],
    'pruneOutliers': ['CellID', 'Sample'],
    'metaQC': ['CellID', 'Sample'],
    'gating': ['CellID', 'Sample'],
    'setContrast': ['CellID', 'Sample'],
    'clustering': ['CellID', 'Sample'],
}


def run_refilter(config, module_names, input_path, output_path):
    """执行 refilter 流程。

    Args:
        config: Config 实例
        module_names: list[str]，要重新应用的模块名称列表
        input_path: Path，输入 parquet 文件路径
        output_path: Path，输出 parquet 文件路径
    """
    # ── 1. 验证模块名称 ──
    for name in module_names:
        if name not in REFACTORED_MODULES:
            valid = sorted(REFACTORED_MODULES)
            logger.error(
                "Invalid module '%s'. Valid modules: %s",
                name, ', '.join(valid),
            )
            sys.exit(1)

    # ── 2. 验证输入文件 ──
    if not input_path.exists():
        logger.error("Input file not found: %s", input_path)
        sys.exit(1)

    try:
        data = pd.read_parquet(input_path)
    except Exception as e:
        logger.error("Failed to read parquet file '%s': %s", input_path, e)
        sys.exit(1)

    logger.info(
        "Refilter: modules=%s, input=%s (%d rows), output=%s",
        ','.join(module_names), input_path, len(data), output_path,
    )

    # ── 3. 验证关键列 ──
    for name in module_names:
        required = _REQUIRED_COLUMNS.get(name, [])
        missing = [col for col in required if col not in data.columns]
        if missing:
            logger.error(
                "Input data missing columns required by '%s': %s",
                name, ', '.join(missing),
            )
            sys.exit(1)

    # ── 4. 创建 QC 实例（与 run_pipeline 一致）──
    qc = _create_qc_instance(config)

    # ── 5. 加载 QC Report ──
    report_path = Path(config.outDir) / 'cylinter_report.yml'
    qc_report = _load_qc_report(report_path)

    # ── 6. 依次调用每个模块的 apply ──
    for name in module_names:
        rows_before = len(data)
        logger.info("Applying module: %s (%d rows)", name, rows_before)

        try:
            params = _build_params(name, config, qc, qc_report)
            apply_fn = _get_apply_function(name)
            data = apply_fn(data, params, qc, config)
        except Exception as e:
            logger.error("Module '%s' failed: %s", name, e, exc_info=True)
            sys.exit(1)

        rows_after = len(data)
        dropped = rows_before - rows_after
        logger.info(
            "  %s: %d → %d rows (-%d)",
            name, rows_before, rows_after, dropped,
        )

    # ── 7. 保存输出 ──
    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)

    try:
        table = pyarrow.Table.from_pandas(data)
        pyarrow.parquet.write_table(table, str(output_path))
    except Exception as e:
        logger.error("Failed to save output: %s", e)
        sys.exit(1)

    logger.info(
        "Refilter complete: %s → %s (%d → %d rows)",
        input_path.name, output_path.name,
        pd.read_parquet(input_path).shape[0], len(data),
    )


def _get_apply_function(module_name):
    """动态导入并返回指定模块的 apply 函数。"""
    import importlib
    mod = importlib.import_module(f'.modules.{module_name}', package='cylinter')
    fn = getattr(mod, 'apply', None)
    if fn is None:
        raise ValueError(f"Module '{module_name}' has no 'apply' function")
    return fn


def _build_params(module_name, config, qc, qc_report):
    """根据模块类型，从 GeoJSON 文件或 QC Report 构建 params 字典。"""

    if module_name == 'selectROIs':
        return _build_selectrois_params(config)

    elif module_name == 'gating':
        return _build_gating_params(qc_report)

    else:
        # intensityFilter, areaFilter, cycleCorrelation, pruneOutliers, metaQC, etc.
        # 这些模块的 params 直接从 QC Report 中读取
        params = qc_report.get(module_name)
        if params is None:
            raise ValueError(
                f"No parameters found for '{module_name}' in QC Report. "
                f"Run the full pipeline first."
            )
        # 去掉 'mode' 键（不是 apply 参数）
        if isinstance(params, dict):
            params = {k: v for k, v in params.items() if k != 'mode'}
        return params


def _build_selectrois_params(config):
    """从 GeoJSON 文件构建 selectROIs 的 params。

    返回: {sample_name: {channel: geojson_dict, ...}, ...}
    """
    samples = config.samplesForROISelection or []
    geojson_dir = Path(config.outDir) / 'geojson'
    params = {}

    for sample in samples:
        geojson_path = geojson_dir / f'{sample}.geojson'
        if not geojson_path.exists():
            logger.warning("GeoJSON not found for sample '%s', skipping", sample)
            continue

        geojson_data = load_geojson(str(geojson_path))
        channel_geojsons = {}
        for feature in geojson_data.get('features', []):
            ch = feature.get('properties', {}).get('channel', 'unknown')
            if ch not in channel_geojsons:
                channel_geojsons[ch] = {
                    'type': 'FeatureCollection',
                    'metadata': geojson_data.get('metadata', {}),
                    'features': [],
                }
            channel_geojsons[ch]['features'].append(feature)
        params[sample] = channel_geojsons

    if not params:
        raise ValueError(
            "No GeoJSON files found. Save ROIs via web review first."
        )

    return params


def _build_gating_params(qc_report):
    """从 QC Report 构建 gating 的 params。

    QC Report 中 gating 的格式:
        gating:
          "marker, sample, condition, replicate": threshold_value
          mode: auto

    返回: {"marker, sample, condition, replicate": threshold, ...}
    """
    gating_params = qc_report.get('gating')
    if gating_params is None:
        raise ValueError(
            "No gating parameters found in QC Report. "
            "Set thresholds via web review first."
        )
    # 去掉 'mode' 键
    if isinstance(gating_params, dict):
        return {k: v for k, v in gating_params.items() if k != 'mode'}
    return gating_params


def _load_qc_report(report_path):
    """加载 QC Report YAML 文件。"""
    if not report_path.exists():
        raise FileNotFoundError(
            f"QC Report not found: {report_path}. "
            f"Run the full pipeline first."
        )
    try:
        with open(report_path) as f:
            report = yaml.safe_load(f)
        return report or {}
    except Exception as e:
        raise ValueError(f"Failed to parse QC Report: {e}")


def _create_qc_instance(config):
    """创建 QC 实例，与 run_pipeline 中的逻辑一致。"""
    return components.QC(
        inDir=config.inDir,
        outDir=config.outDir,
        sampleNames=config.sampleNames,
        sampleConditions=config.sampleConditions,
        sampleConditionAbbrs=config.sampleConditionAbbrs,
        sampleStatuses=config.sampleStatuses,
        sampleReplicates=config.sampleReplicates,
        samplesToExclude=config.samplesToExclude,
        counterstainChannel=config.counterstainChannel,
        markersToExclude=config.markersToExclude,
        delintMode=config.delintMode,
        samplesForROISelection=config.samplesForROISelection,
        autoArtifactDetection=config.autoArtifactDetection,
        artifactDetectionMethod=config.artifactDetectionMethod,
        numBinsIntensity=config.numBinsIntensity,
        numBinsArea=config.numBinsArea,
        numBinsCorrelation=config.numBinsCorrelation,
        metaQC=config.metaQC,
        channelExclusionsPCA=config.channelExclusionsPCA,
        samplesToRemovePCA=config.samplesToRemovePCA,
        dimensionPCA=config.dimensionPCA,
        pointSize=config.pointSize,
        labelPoints=config.labelPoints,
        distanceCutoff=config.distanceCutoff,
        conditionsToSilhouette=config.conditionsToSilhouette,
        gating=config.gating,
        channelExclusionsGating=config.channelExclusionsGating,
        samplesToRemoveGating=config.samplesToRemoveGating,
        vectorThreshold=config.vectorThreshold,
        classes=config.classes,
        embeddingAlgorithmQC=config.embeddingAlgorithmQC,
        embeddingAlgorithm=config.embeddingAlgorithm,
        channelExclusionsClusteringQC=config.channelExclusionsClusteringQC,
        channelExclusionsClustering=config.channelExclusionsClustering,
        normalizeTissueCounts=config.normalizeTissueCounts,
        samplesToRemoveClusteringQC=config.samplesToRemoveClusteringQC,
        samplesToRemoveClustering=config.samplesToRemoveClustering,
        percentDataPerChunk=config.percentDataPerChunk,
        fracForEmbedding=config.fracForEmbedding,
        dimensionEmbedding=config.dimensionEmbedding,
        colormapAnnotationQC=config.colormapAnnotationQC,
        colormapAnnotationClustering=config.colormapAnnotationClustering,
        perplexityQC=config.perplexityQC,
        perplexity=config.perplexity,
        earlyExaggerationQC=config.earlyExaggerationQC,
        earlyExaggeration=config.earlyExaggeration,
        learningRateTSNEQC=config.learningRateTSNEQC,
        learningRateTSNE=config.learningRateTSNE,
        metricQC=config.metricQC,
        metric=config.metric,
        randomStateQC=config.randomStateQC,
        randomStateTSNE=config.randomStateTSNE,
        nNeighborsQC=config.nNeighborsQC,
        nNeighbors=config.nNeighbors,
        learningRateUMAPQC=config.learningRateUMAPQC,
        learningRateUMAP=config.learningRateUMAP,
        minDistQC=config.minDistQC,
        minDist=config.minDist,
        repulsionStrengthQC=config.repulsionStrengthQC,
        repulsionStrength=config.repulsionStrength,
        randomStateUMAP=config.randomStateUMAP,
        controlGroups=config.controlGroups,
        denominatorCluster=config.denominatorCluster,
        FDRCorrection=config.FDRCorrection,
        numThumbnails=config.numThumbnails,
        windowSize=config.windowSize,
        segOutlines=config.segOutlines,
    )
