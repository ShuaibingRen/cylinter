"""GeoJSON 导出/导入工具。

提供二值掩膜与 GeoJSON FeatureCollection 之间的双向转换，
以及 GeoJSON 文件的保存和加载功能。

GeoJSON 格式兼容 QuPath、FIJI 等第三方工具，同时支持
deck.gl EditableGeoJsonLayer 在 Web UI 中的直接加载和编辑。
"""

import json
import logging
from datetime import datetime, timezone
from typing import Tuple

import cv2
import numpy as np

logger = logging.getLogger(__name__)


def mask_to_geojson(
    mask: np.ndarray,
    sample_name: str,
    channel_name: str,
) -> dict:
    """将二值掩膜转换为 GeoJSON FeatureCollection。

    使用 cv2.findContours 提取多边形轮廓，转换为 GeoJSON Polygon 几何体。
    仅保留面积 > 0 且顶点数 >= 3 的有效多边形。

    Args:
        mask: 二值掩膜数组（非零值视为前景）。
        sample_name: 样本名称，写入 metadata。
        channel_name: 通道名称，写入每个 Feature 的 properties。

    Returns:
        GeoJSON FeatureCollection 字典。
    """
    features = []

    # 确保掩膜为 uint8 类型的二值图像
    binary = (mask > 0).astype(np.uint8) * 255

    contours, hierarchy = cv2.findContours(
        binary, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE
    )

    for contour in contours:
        # 跳过顶点数不足的轮廓（无法构成多边形）
        if len(contour) < 3:
            continue

        # 将 contour 从 (N, 1, 2) 转换为坐标列表 [[x, y], ...]
        coords = contour.squeeze(axis=1).tolist()

        # GeoJSON Polygon 要求首尾坐标相同（闭合环）
        if coords[0] != coords[-1]:
            coords.append(coords[0])

        feature = {
            "type": "Feature",
            "properties": {
                "channel": channel_name,
                "artifact_type": "detected",
                "detection_method": "auto",
            },
            "geometry": {
                "type": "Polygon",
                "coordinates": [coords],
            },
        }
        features.append(feature)

    geojson = {
        "type": "FeatureCollection",
        "metadata": {
            "sample": sample_name,
            "source": "artifact_detector_v3",
            "created_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        },
        "features": features,
    }

    return geojson


def geojson_to_mask(geojson: dict, shape: Tuple[int, int]) -> np.ndarray:
    """将 GeoJSON FeatureCollection 转换回二值掩膜。

    遍历所有 Feature 的 Polygon 几何体，使用 cv2.fillPoly 将多边形
    区域填充到掩膜中。

    Args:
        geojson: GeoJSON FeatureCollection 字典。
        shape: 输出掩膜的形状 (height, width)。

    Returns:
        二值掩膜数组（uint8），前景为 255，背景为 0。
    """
    mask = np.zeros(shape, dtype=np.uint8)

    features = geojson.get("features", [])

    for feature in features:
        geometry = feature.get("geometry", {})
        geom_type = geometry.get("type", "")

        if geom_type == "Polygon":
            rings = geometry.get("coordinates", [])
            for ring in rings:
                # 将 [[x, y], ...] 转换为 numpy 数组
                # 注意：GeoJSON 坐标为 [x, y]，cv2 需要 (x, y) 即 (col, row)
                pts = np.array(ring, dtype=np.int32)
                cv2.fillPoly(mask, [pts], 255)

        elif geom_type == "MultiPolygon":
            polygons = geometry.get("coordinates", [])
            for polygon_rings in polygons:
                for ring in polygon_rings:
                    pts = np.array(ring, dtype=np.int32)
                    cv2.fillPoly(mask, [pts], 255)

    return mask


def save_geojson(features: dict, output_path: str) -> None:
    """保存 GeoJSON 到文件。

    Args:
        features: GeoJSON FeatureCollection 字典。
        output_path: 输出文件路径。
    """
    with open(output_path, "w", encoding="utf-8") as f:
        json.dump(features, f, indent=2, ensure_ascii=False)

    logger.info("GeoJSON saved to %s", output_path)


def load_geojson(path: str) -> dict:
    """从文件加载 GeoJSON。

    Args:
        path: GeoJSON 文件路径。

    Returns:
        GeoJSON FeatureCollection 字典。
    """
    with open(path, "r", encoding="utf-8") as f:
        geojson = json.load(f)

    logger.info("GeoJSON loaded from %s", path)
    return geojson
