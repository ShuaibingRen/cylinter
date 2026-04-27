import os
import logging
import yaml

import pyarrow
import pyarrow.parquet
import pandas as pd
from . import components
from .report_builder import ReportBuilder

logger = logging.getLogger(__name__)

# 重构模块名称集合：这些模块内部实现了 compute → apply → generate_report 流程
REFACTORED_MODULES = {
    'setContrast',
    'intensityFilter',
    'areaFilter',
    'cycleCorrelation',
    'pruneOutliers',
    'metaQC',
    'clustering',
    'selectROIs',
    'gating',
}

# 直通模块名称集合：保持原有调用方式
PASSTHROUGH_MODULES = {
    'aggregateData',
    'logTransform',
    'PCA',
    'clustermap',
    'frequencyStats',
    'curateThumbnails',
}


def save_checkpoint(data, config, module):
    module_name = module.__name__
    path = config.checkpoint_path / f"{module_name}.parquet"
    path.parent.mkdir(parents=True, exist_ok=True)
    # Ideally we would have just used pandas' to_parquet instead of calling
    # pyarrow directly, but to_parquet has as an over-zealous validity check on
    # the input dataframe that errors with a column MultiIndex. If that bug is
    # resolved we can switch to use just the following commented line.
    # data.to_parquet(path, index=True)
    table = pyarrow.Table.from_pandas(data)
    pyarrow.parquet.write_table(table, path)


def _record_mode_in_qc_report(config, module_name, mode='auto'):
    """在 QC Report 中记录模块的运行模式。

    Args:
        config: Config 实例，包含 outDir
        module_name: 模块名称
        mode: 运行模式字符串，默认 'auto'
    """
    report_path = os.path.join(str(config.outDir), 'cylinter_report.yml')
    try:
        with open(report_path, 'r', encoding='utf-8') as f:
            qc_report = yaml.safe_load(f)
        if qc_report is None:
            qc_report = {}
    except (FileNotFoundError, yaml.YAMLError):
        qc_report = {}

    if module_name not in qc_report:
        qc_report[module_name] = {}
    elif not isinstance(qc_report[module_name], dict):
        qc_report[module_name] = {}

    qc_report[module_name]['mode'] = mode

    with open(report_path, 'w', encoding='utf-8') as f:
        yaml.dump(qc_report, f, sort_keys=False, allow_unicode=False)


def create_qc_instance(config):
    """根据 Config 创建 QC 实例。供 run_pipeline 和 refilter_engine 共用。"""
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


def run_pipeline(config, start_module_name, overrides=None, report_dir=None):
    """管道运行器。

    变更：
    1. 接受 overrides 参数（OverrideLoader 实例）
    2. 接受 report_dir 参数
    3. 对重构模块，顶层入口函数内部已实现 compute → apply → generate_report
    4. 对直通模块保持原有调用方式
    5. 在 QC Report 中记录每个模块的运行模式

    Args:
        config: Config 实例
        start_module_name: 起始模块名称（None 表示从头开始）
        overrides: OverrideLoader 实例（可选）
        report_dir: 报告输出目录（可选，默认 <outDir>/reports/）
    """
    if (
        start_module_name is None
        or start_module_name == components.pipeline_module_names[0]
    ):
        start_index = 0
        data = None
    else:
        start_index = components.pipeline_module_names.index(start_module_name)
        previous_module_name = components.pipeline_module_names[start_index - 1]
        checkpoint_file_path = (
            config.checkpoint_path / f"{previous_module_name}.parquet"
        )
        if not checkpoint_file_path.exists():
            raise Exception(
                f"Checkpoint file for module {previous_module_name} not found"
            )
        data = pd.read_parquet(checkpoint_file_path)

    # 设置报告输出目录
    if report_dir is None:
        report_dir = os.path.join(str(config.outDir), 'reports')

    # 将 overrides 和 report_dir 存储到 config 上，以便模块可以访问
    config.overrides = overrides
    config.report_dir = report_dir

    # make instance of the QC class
    qc = create_qc_instance(config)

    for module in components.pipeline_modules[start_index:]:
        module_name = module.__name__

        print(f'Running: {module}')

        if module_name in REFACTORED_MODULES:
            # 重构模块：顶层入口函数内部已实现
            # compute → apply → generate_report 流程。
            # 这里实现模块级错误处理。
            try:
                data = module(data, qc, config)
            except Exception as e:
                # 区分 compute 阶段和 apply 阶段的错误：
                # 由于顶层入口函数内部按顺序调用 compute → apply → generate_report，
                # 我们通过检查异常消息中的上下文来判断阶段。
                # 但更可靠的方式是：捕获整个模块执行异常，
                # 如果数据未被修改（即 apply 未执行），则视为 compute 失败可跳过；
                # 如果 apply 已部分执行，则数据状态不确定，需终止管道。
                #
                # 实际策略：由于重构模块的顶层入口函数内部已经处理了
                # compute 和 report 的异常（compute 失败会抛出，apply 失败也会抛出），
                # 我们在这里统一处理：
                # - 记录错误
                # - 跳过该模块继续执行（保守策略：不保存检查点）
                logger.error(
                    f"模块 {module_name} 执行失败: {e}",
                    exc_info=True
                )
                logger.error(
                    f"跳过模块 {module_name}，继续执行后续模块。"
                )
                continue

            # 记录运行模式到 QC Report
            try:
                _record_mode_in_qc_report(config, module_name, mode='auto')
            except Exception as e:
                logger.warning(
                    f"记录模块 {module_name} 运行模式失败: {e}"
                )

        elif module_name in PASSTHROUGH_MODULES:
            # 直通模块：保持原有调用方式
            data = module(data, qc, config)

            # 直通模块也记录运行模式
            try:
                _record_mode_in_qc_report(config, module_name, mode='auto')
            except Exception as e:
                logger.warning(
                    f"记录模块 {module_name} 运行模式失败: {e}"
                )

        else:
            # 未知模块类型，使用原有调用方式
            logger.warning(
                f"模块 {module_name} 未在重构或直通列表中，"
                f"使用默认调用方式。"
            )
            data = module(data, qc, config)

        save_checkpoint(data, config, module)
