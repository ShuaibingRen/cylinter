import os
import sys
import yaml
import logging

import numpy as np
import pandas as pd

import cv2

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import matplotlib.figure

from natsort import natsorted

from ..utils import (
    ModuleResult, input_check, read_markers, get_filepath,
    marker_channel_number, sort_qc_report, reorganize_dfcolumns,
    single_channel_pyramid, upscale, artifact_detector_v3
)
from ..report_builder import ReportBuilder
from ..geojson_utils import mask_to_geojson, geojson_to_mask, save_geojson

logger = logging.getLogger(__name__)


def compute(data, self, config):
    """使用 artifact_detector_v3 对每个样本/通道自动检测伪影。

    当 autoArtifactDetection=True 时，对每个样本的每个抗体通道运行
    artifact_detector_v3 检测伪影区域，生成 ROI 掩膜并导出为 GeoJSON。
    当 autoArtifactDetection=False 时，不检测伪影，保留所有数据点。

    Args:
        data: pd.DataFrame，包含所有样本和通道的数据
        self: QC 实例
        config: Config 实例

    Returns:
        ModuleResult，其中：
            params: {
                sample_name: {
                    channel: geojson_dict, ...
                }, ...
            }
            review_data: {
                sample_name: {
                    channel: {
                        'thumbnail': np.ndarray (downscaled image),
                        'mask': np.ndarray (artifact mask, same size as thumbnail),
                    }, ...
                }, ...
            }
            metadata: {
                'check': str,  # input check type
                'markers': pd.DataFrame,
                'abx_channels': list,
            }
    """
    check, markers_filepath = input_check(self)

    markers, abx_channels = read_markers(
        markers_filepath=markers_filepath,
        counterstain_channel=self.counterstainChannel,
        markers_to_exclude=self.markersToExclude,
        data=None
    )

    # 确定要处理的样本列表
    if self.samplesForROISelection:
        samples = self.samplesForROISelection
        # 验证样本名称
        if not set(samples).issubset(data['Sample'].unique()):
            logger.info(
                'Aborting; one or more samples in "samplesForROISelection" '
                'configuration parameter are not in the dataframe.'
            )
            sys.exit()
    else:
        logger.info(
            'Skipping ROI selection, no samples for ROI '
            'selection specified in config.yml'
        )
        return ModuleResult(
            params={},
            review_data={},
            metadata={
                'check': check,
                'markers': markers,
                'abx_channels': abx_channels,
            }
        )

    # 创建 GeoJSON 输出目录
    geojson_dir = os.path.join(self.outDir, 'geojson')
    if not os.path.exists(geojson_dir):
        os.makedirs(geojson_dir)

    params = {}  # {sample: {channel: geojson_dict, ...}, ...}
    review_data = {}  # {sample: {channel: {thumbnail, mask}, ...}, ...}

    for sample in samples:
        logger.info(f'Processing sample: {sample}')
        params[sample] = {}
        review_data[sample] = {}

        if self.autoArtifactDetection:
            # 对每个抗体通道运行 artifact_detector_v3
            for ch in abx_channels:
                try:
                    channel_number = marker_channel_number(
                        self, markers, ch
                    )
                    file_path = get_filepath(self, check, sample, 'TIF')
                    img_pyramid, vmin, vmax = single_channel_pyramid(
                        file_path, channel=channel_number
                    )

                    # 运行伪影检测（使用 downscale=2 级别的图像）
                    artifact_mask, im_transformed, seeds, tols, opt_h = \
                        artifact_detector_v3(
                            img_pyramid, downscale=2
                        )

                    # 检查是否检测到伪影
                    if np.any(artifact_mask > 0):
                        # 将伪影掩膜上采样到全分辨率
                        full_res_shape = img_pyramid[0].shape
                        upscaled_mask = upscale(
                            artifact_mask > 0, img_pyramid[0]
                        )
                        upscaled_mask_uint8 = (
                            upscaled_mask > 0
                        ).astype(np.uint8) * 255

                        # 转换为 GeoJSON
                        geojson = mask_to_geojson(
                            upscaled_mask_uint8,
                            sample_name=sample,
                            channel_name=ch
                        )
                        params[sample][ch] = geojson

                        # 保存缩略图和掩膜用于报告
                        # 使用 downscale=2 级别的图像作为缩略图
                        thumbnail = img_pyramid[2]
                        if hasattr(thumbnail, 'compute'):
                            thumbnail = thumbnail.compute()

                        # 将掩膜缩放到缩略图大小
                        mask_for_report = upscale(
                            artifact_mask > 0, thumbnail
                        )

                        review_data[sample][ch] = {
                            'thumbnail': thumbnail,
                            'mask': mask_for_report,
                        }

                        logger.info(
                            f'  Channel {ch}: detected '
                            f'{len(geojson["features"])} artifact region(s)'
                        )
                    else:
                        logger.info(
                            f'  Channel {ch}: no artifacts detected'
                        )

                except Exception as e:
                    logger.warning(
                        f'  Artifact detection failed for sample {sample}, '
                        f'channel {ch}: {e}'
                    )
                    continue
        else:
            logger.info(
                f'  autoArtifactDetection=False, '
                f'selecting all data points for sample {sample}'
            )

        # 合并所有通道的 GeoJSON 到一个文件（每个样本一个文件）
        if params[sample]:
            combined_features = []
            for ch, geojson in params[sample].items():
                combined_features.extend(geojson.get('features', []))

            combined_geojson = {
                'type': 'FeatureCollection',
                'metadata': {
                    'sample': sample,
                    'source': 'artifact_detector_v3',
                    'channels_with_artifacts': list(params[sample].keys()),
                },
                'features': combined_features,
            }

            # 保存 GeoJSON 文件
            geojson_path = os.path.join(geojson_dir, f'{sample}.geojson')
            save_geojson(combined_geojson, geojson_path)
            logger.info(f'  GeoJSON saved: {geojson_path}')

    return ModuleResult(
        params=params,
        review_data=review_data,
        metadata={
            'check': check,
            'markers': markers,
            'abx_channels': abx_channels,
        }
    )


def apply(data, params, self, config):
    """根据 ROI 多边形过滤位于伪影区域内的细胞。

    对每个样本，将所有通道的伪影掩膜合并为一个联合掩膜，
    然后过滤掉位于伪影区域内的细胞（基于 X_centroid, Y_centroid）。

    Args:
        data: pd.DataFrame，输入数据
        params: dict，{sample_name: {channel: geojson_dict, ...}, ...}
        self: QC 实例
        config: Config 实例

    Returns:
        pd.DataFrame，过滤后的数据
    """
    check, markers_filepath = input_check(self)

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

    if 'selectROIs' not in qc_report or qc_report['selectROIs'] is None:
        qc_report['selectROIs'] = {}

    samples = self.samplesForROISelection if self.samplesForROISelection else []

    if not samples:
        logger.info(
            'Skipping ROI selection, no samples for ROI '
            'selection specified in config.yml'
        )
        return data

    # 创建 ROI 输出目录
    roi_dir = os.path.join(self.outDir, 'ROIs')
    if not os.path.exists(roi_dir):
        os.makedirs(roi_dir)

    idxs_to_drop = {}

    for sample in samples:
        sample_data = data[['X_centroid', 'Y_centroid', 'CellID']][
            data['Sample'] == sample
        ].copy()

        if sample_data.empty:
            continue

        xs = sample_data['X_centroid'].astype(int).values
        ys = sample_data['Y_centroid'].astype(int).values

        sample_params = params.get(sample, {})

        if not sample_params:
            # 没有检测到伪影或 autoArtifactDetection=False
            logger.info(
                f'No artifact ROIs for sample {sample}, '
                f'keeping all data points'
            )
            continue

        # 获取全分辨率图像尺寸（用于创建掩膜）
        file_path = get_filepath(self, check, sample, 'TIF')
        channel_number = marker_channel_number(
            self, markers, self.counterstainChannel
        )
        dna_pyramid, dna_min, dna_max = single_channel_pyramid(
            file_path, channel=channel_number
        )
        full_res_shape = dna_pyramid[0].shape

        # 合并所有通道的伪影掩膜
        masks = []
        for ch, geojson in sample_params.items():
            ch_mask = geojson_to_mask(geojson, full_res_shape)
            masks.append(ch_mask > 0)

        if len(masks) == 0:
            logger.info(
                f'No artifact masks for sample {sample}, '
                f'keeping all data points'
            )
            continue

        # 合并所有通道掩膜（OR 操作）
        combined_mask = np.logical_or.reduce(masks)

        # 找出位于伪影区域内的细胞
        # 确保坐标在图像范围内
        valid = (
            (xs >= 0) & (xs < full_res_shape[1]) &
            (ys >= 0) & (ys < full_res_shape[0])
        )
        in_artifact = np.zeros(len(xs), dtype=bool)
        in_artifact[valid] = combined_mask[ys[valid], xs[valid]]

        cell_ids_to_drop = sample_data['CellID'][in_artifact].tolist()

        if cell_ids_to_drop:
            idxs_to_drop[sample] = cell_ids_to_drop
            logger.info(
                f'Sample {sample}: dropping {len(cell_ids_to_drop)} cells '
                f'in artifact regions'
            )
        else:
            logger.info(
                f'Sample {sample}: no cells in artifact regions'
            )

        # 记录到 QC Report — 使用 sort_qc_report 期望的分类键
        geojson_dir = os.path.join(self.outDir, 'geojson')
        geojson_path = os.path.join(geojson_dir, f'{sample}.geojson')
        channels_with_artifacts = list(sample_params.keys())

        roi_key = 'Automated ROI Selections (neg.)'
        if roi_key not in qc_report['selectROIs']:
            qc_report['selectROIs'][roi_key] = {}

        qc_report['selectROIs'][roi_key][sample] = {
            'geojson_path': geojson_path,
            'channels_with_artifacts': channels_with_artifacts,
        }

    # 写入 QC Report
    qc_report_sorted = sort_qc_report(
        qc_report, module='selectROIs', order=None
    )
    with open(report_path, 'w') as f:
        yaml.dump(qc_report_sorted, f, sort_keys=False, allow_unicode=False)

    # 执行过滤
    for sample, cell_ids in idxs_to_drop.items():
        if cell_ids:
            global_idxs = data[
                (data['Sample'] == sample) &
                (data['CellID'].isin(set(cell_ids)))
            ].index
            data = data.drop(global_idxs)

    return data


def generate_report(review_data, params, report_dir, report_builder=None):
    """生成包含每个样本每个通道缩略图（叠加伪影掩膜和 ROI 多边形）的 HTML 报告。

    Args:
        review_data: compute 返回的 review_data
        params: dict，{sample_name: {channel: geojson_dict, ...}, ...}
        report_dir: 报告输出目录
        report_builder: ReportBuilder 实例（可选）

    Returns:
        str，生成的 HTML 报告文件路径
    """
    if report_builder is None:
        report_builder = ReportBuilder(
            report_dir=report_dir, module_name='selectROIs'
        )

    # 添加参数摘要表格
    param_table = {}
    for sample, channels in params.items():
        if channels:
            ch_list = list(channels.keys())
            total_features = sum(
                len(g.get('features', [])) for g in channels.values()
            )
            param_table[sample] = (
                f'Channels with artifacts: {ch_list}, '
                f'Total ROI regions: {total_features}'
            )
        else:
            param_table[sample] = 'No artifacts detected'
    if param_table:
        report_builder.add_parameter_table(param_table)

    # 为每个样本生成通道缩略图
    for sample in natsorted(review_data.keys()):
        sample_rd = review_data[sample]

        if not sample_rd:
            report_builder.add_section(
                title=f'Sample: {sample}',
                content='No artifacts detected for this sample.',
            )
            continue

        figures = []
        for ch in natsorted(sample_rd.keys()):
            ch_data = sample_rd[ch]
            thumbnail = ch_data['thumbnail']
            mask = ch_data['mask']

            fig, ax = plt.subplots(figsize=(6, 6))

            # 显示缩略图
            ax.imshow(thumbnail, cmap='gray')

            # 叠加伪影掩膜（红色半透明）
            mask_overlay = np.zeros(
                (*mask.shape, 4), dtype=np.float32
            )
            mask_overlay[mask > 0] = [1.0, 0.0, 0.0, 0.3]
            ax.imshow(mask_overlay)

            # 使用 cv2 在缩略图掩膜上找轮廓并绘制 ROI 多边形轮廓
            mask_uint8 = (mask > 0).astype(np.uint8) * 255
            contours, _ = cv2.findContours(
                mask_uint8, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE
            )
            for contour in contours:
                contour_squeezed = contour.squeeze(axis=1)
                if len(contour_squeezed) >= 3:
                    # contour 格式为 (x, y)
                    polygon = plt.Polygon(
                        contour_squeezed,
                        fill=False, edgecolor='cyan',
                        linewidth=1.5, linestyle='-'
                    )
                    ax.add_patch(polygon)

            ax.set_title(f'{ch}', size=10)
            ax.set_axis_off()
            fig.tight_layout()
            figures.append(fig)

        report_builder.add_section(
            title=f'Sample: {sample}',
            content=(
                f'Channels with detected artifacts: '
                f'{", ".join(natsorted(sample_rd.keys()))}'
            ),
            figures=figures,
        )

    return report_builder.build()


# 顶层入口函数
def selectROIs(data, self, args):
    """selectROIs 模块入口函数。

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

    markers, abx_channels = read_markers(
        markers_filepath=markers_filepath,
        counterstain_channel=self.counterstainChannel,
        markers_to_exclude=self.markersToExclude,
        data=None
    )

    # 1. compute：检测伪影并生成 GeoJSON
    result = compute(data, self, args)

    # 2. apply：根据 ROI 过滤伪影区域内的细胞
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
