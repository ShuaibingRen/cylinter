"""selectROIs Web 审查路由。

提供 selectROIs 模块的 Web 审查 API 端点：
- GET  /api/selectROIs/samples       — 列出样本
- GET  /api/selectROIs/tiff/{sample} — OME-TIFF 文件服务（支持 Range Requests）
- GET  /api/selectROIs/image/{sample}/{channel} — 图像元数据
- GET  /api/selectROIs/geojson/{sample}  — 获取 GeoJSON
- POST /api/selectROIs/geojson/{sample}  — 保存 GeoJSON
- POST /api/selectROIs/apply             — 触发 apply 重新过滤

需求：2.1, 2.2, 2.3, 2.4, 2.5, 2.6, 8.5, 8.6, 8.7, 8.8
"""

import logging
import yaml
import threading
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse

from ...geojson_utils import load_geojson, save_geojson
from ...utils import (
    input_check,
    read_markers,
    get_filepath,
    marker_channel_number,
    sort_qc_report,
)

logger = logging.getLogger(__name__)

# 转换状态追踪
_conversion_status = {}  # sample -> {"status": "converting"|"done"|"error", "progress": str}
_conversion_lock = threading.Lock()

router = APIRouter(prefix="/api/selectROIs", tags=["selectROIs"])


def _get_config(request: Request):
    """从 request.app.state 获取 config 对象。"""
    config = getattr(request.app.state, "config", None)
    if config is None:
        raise HTTPException(status_code=500, detail="Config not available")
    return config


def _get_markers_info(config):
    """获取 markers 和 abx_channels 信息。"""
    check, markers_filepath = input_check(config)
    markers, abx_channels = read_markers(
        markers_filepath=markers_filepath,
        counterstain_channel=config.counterstainChannel,
        markers_to_exclude=config.markersToExclude,
        data=None,
    )
    return check, markers, abx_channels


def _geojson_dir(config) -> Path:
    """返回 GeoJSON 文件存储目录。"""
    return Path(config.outDir) / "geojson"


def _qc_report_path(config) -> Path:
    """返回 QC Report 文件路径。"""
    return Path(config.outDir) / "cylinter_report.yml"


def _load_qc_report(config) -> dict:
    """加载 QC Report，不存在则返回空字典。"""
    report_path = _qc_report_path(config)
    try:
        with open(report_path, "r") as f:
            report = yaml.safe_load(f)
        if report is None:
            report = {}
    except Exception:
        report = {}
    return report


def _save_qc_report(config, qc_report: dict):
    """保存 QC Report。"""
    report_path = _qc_report_path(config)
    qc_report_sorted = sort_qc_report(qc_report, module="selectROIs", order=None)
    with open(report_path, "w") as f:
        yaml.dump(qc_report_sorted, f, sort_keys=False, allow_unicode=False)


# ---------------------------------------------------------------------------
# GET /api/selectROIs/samples — 列出样本
# ---------------------------------------------------------------------------
@router.get("/samples")
async def list_samples(request: Request):
    """列出所有可用于 ROI 选择的样本。

    返回 samplesForROISelection 中配置的样本列表，
    以及每个样本是否已有 GeoJSON 文件。
    """
    config = _get_config(request)

    samples = config.samplesForROISelection or []
    geojson_dir = _geojson_dir(config)

    sample_info = []
    for sample in samples:
        geojson_path = geojson_dir / f"{sample}.geojson"
        sample_info.append(
            {
                "name": sample,
                "has_geojson": geojson_path.exists(),
            }
        )

    return {"samples": sample_info}


# ---------------------------------------------------------------------------
# TIFF 转换辅助函数
# ---------------------------------------------------------------------------

def _get_tiled_cache_path(config, sample: str) -> Path:
    """返回 tiled OME-TIFF 缓存文件路径。"""
    cache_dir = Path(config.outDir) / "web_cache"
    cache_dir.mkdir(parents=True, exist_ok=True)
    return cache_dir / f"{sample}_tiled.ome.tif"


def _needs_conversion(file_path: str) -> bool:
    """检查 TIFF 文件是否需要转换为 tiled 格式。"""
    import tifffile
    try:
        with tifffile.TiffFile(file_path) as tif:
            if not tif.pages:
                return True
            return not tif.pages[0].is_tiled
    except Exception:
        return True


def _convert_to_tiled_ome_tiff(src_path: str, dst_path: str, sample: str):
    """将未分块的 OME-TIFF 转换为 tiled + 金字塔格式。

    参考 ~/spatialPipeline/ST/prepare4ST/ometiff2pyramid.py 的实现，
    使用 tifffile.TiffWriter(ome=True) + data generator 方式写入。
    """
    import tifffile
    import numpy as np
    import zarr
    import math

    global _conversion_status

    logger.info("Starting TIFF conversion: %s -> %s", src_path, dst_path)

    with _conversion_lock:
        _conversion_status[sample] = {
            "status": "converting", "progress": "Reading source file..."
        }

    tile_size = 1024
    peak_size = 1024
    scale = 2

    try:
        # 读取源文件信息
        with tifffile.TiffFile(src_path) as tif:
            series = tif.series[0]
            dtype = series.dtype
            shape = series.shape
            axes = series.axes.upper()

            # 解析通道数和空间尺寸
            if "C" in axes:
                c_idx = axes.index("C")
                num_channels = shape[c_idx]
                h_idx, w_idx = axes.index("Y"), axes.index("X")
                base_shape = (shape[h_idx], shape[w_idx])
            elif "I" in axes:
                # IYX 格式（如本例）
                i_idx = axes.index("I")
                num_channels = shape[i_idx]
                h_idx, w_idx = axes.index("Y"), axes.index("X")
                base_shape = (shape[h_idx], shape[w_idx])
            else:
                num_channels = 1
                h_idx, w_idx = axes.index("Y"), axes.index("X")
                base_shape = (shape[h_idx], shape[w_idx])

            # 提取像素尺寸
            pixel_size = None
            if tif.ome_metadata:
                import xml.etree.ElementTree as ET
                root = ET.fromstring(tif.ome_metadata)
                ns = root.tag.split("}")[0] + "}" if "}" in root.tag else ""
                pixels = root.find(f".//{ns}Pixels")
                if pixels is not None:
                    ps = pixels.get("PhysicalSizeX")
                    if ps:
                        pixel_size = float(ps)

        logger.info(
            "Source: shape=%s, axes=%s, channels=%d, base=%s, dtype=%s",
            shape, axes, num_channels, base_shape, dtype,
        )

        with _conversion_lock:
            _conversion_status[sample]["progress"] = (
                f"Preparing: {num_channels} channels, {base_shape[1]}×{base_shape[0]}"
            )

        # 计算金字塔层级
        h, w = base_shape
        factor = max(base_shape) / peak_size
        num_levels = max(math.ceil(math.log(factor, scale)) + 1, 1)

        factors = scale ** np.arange(num_levels)
        level_shapes = [
            tuple(int(x) for x in np.ceil(np.array(base_shape) / f))
            for f in factors
        ]
        level_full_shapes = [(num_channels, *s) for s in level_shapes]

        arr = np.array(level_shapes)
        tip_level = int(np.argmax(np.all(arr < tile_size, axis=1)))
        tile_shapes = [
            (tile_size, tile_size) if i <= tip_level else None
            for i in range(num_levels)
        ]

        logger.info("Pyramid: %d levels, tile_size=%d", num_levels, tile_size)

        # 用 zarr 打开源文件以便逐通道读取
        tif_handle = tifffile.TiffFile(src_path)
        zimg = zarr.open(tif_handle.aszarr(series=0, squeeze=False), mode="r")
        logger.info("Zarr shape: %s", zimg.shape)

        # base_tiles generator
        def base_tiles():
            for c in range(num_channels):
                with _conversion_lock:
                    _conversion_status[sample]["progress"] = (
                        f"Base level: channel {c + 1}/{num_channels}"
                    )
                logger.info("Base: channel %d/%d", c + 1, num_channels)
                img = _get_2d_plane(zimg, c)
                th, tw = tile_shapes[0]
                for y in range(0, h, th):
                    for x in range(0, w, tw):
                        yield img[y:y + th, x:x + tw].copy()
                del img

        # subres_tiles generator
        def subres_tiles(level):
            import skimage.transform
            nc, lh, lw = level_full_shapes[level]
            tshape = tile_shapes[level] or (lh, lw)
            sub_tif = tifffile.TiffFile(dst_path)
            sub_zimg = zarr.open(
                sub_tif.aszarr(series=0, level=level - 1, squeeze=False),
                mode="r",
            )
            zshape = sub_zimg.shape
            for c in range(nc):
                with _conversion_lock:
                    _conversion_status[sample]["progress"] = (
                        f"Level {level}: channel {c + 1}/{nc}"
                    )
                th = tshape[0] * scale
                tw = tshape[1] * scale
                if len(zshape) == 3:
                    y_size, x_size = zshape[1], zshape[2]
                    for y in range(0, y_size, th):
                        for x in range(0, x_size, tw):
                            a = np.asarray(sub_zimg[c, y:y + th, x:x + tw])
                            a = skimage.transform.downscale_local_mean(
                                a, (scale, scale)
                            )
                            yield a.astype(sub_zimg.dtype)
                else:
                    # 通用回退
                    arr_sq = np.asarray(sub_zimg).squeeze()
                    if arr_sq.ndim == 3:
                        y_size, x_size = arr_sq.shape[1], arr_sq.shape[2]
                        for y in range(0, y_size, th):
                            for x in range(0, x_size, tw):
                                a = arr_sq[c, y:y + th, x:x + tw]
                                a = skimage.transform.downscale_local_mean(
                                    a, (scale, scale)
                                )
                                yield a.astype(arr_sq.dtype)
                    else:
                        raise ValueError(
                            f"Cannot handle zarr shape {zshape}"
                        )
            sub_tif.close()

        # 构建 OME metadata
        metadata = {}
        if pixel_size:
            metadata["Pixels"] = {
                "PhysicalSizeX": pixel_size,
                "PhysicalSizeXUnit": "\u00b5m",
                "PhysicalSizeY": pixel_size,
                "PhysicalSizeYUnit": "\u00b5m",
            }
        resolution = (
            (10000 / pixel_size, 10000 / pixel_size, "centimeter")
            if pixel_size
            else None
        )

        # 写入金字塔 OME-TIFF
        with _conversion_lock:
            _conversion_status[sample]["progress"] = "Writing base level..."

        with tifffile.TiffWriter(dst_path, ome=True, bigtiff=True) as tw:
            tw.write(
                data=base_tiles(),
                metadata=metadata or None,
                shape=level_full_shapes[0],
                subifds=int(num_levels - 1),
                dtype=dtype,
                tile=tile_shapes[0],
                resolution=resolution,
                photometric="minisblack",
                compression="adobe_deflate",
                predictor=True,
            )
            for level in range(1, num_levels):
                with _conversion_lock:
                    _conversion_status[sample]["progress"] = (
                        f"Writing pyramid level {level}/{num_levels - 1}..."
                    )
                logger.info("Writing pyramid level %d", level)
                tw.write(
                    data=subres_tiles(level),
                    shape=level_full_shapes[level],
                    subfiletype=1,
                    dtype=dtype,
                    tile=tile_shapes[level],
                    compression="adobe_deflate",
                    predictor=True,
                )

        tif_handle.close()

        with _conversion_lock:
            _conversion_status[sample] = {"status": "done", "progress": "Complete"}

        logger.info("TIFF conversion complete: %s", dst_path)

    except Exception as e:
        logger.error("TIFF conversion failed: %s", e, exc_info=True)
        with _conversion_lock:
            _conversion_status[sample] = {
                "status": "error", "progress": str(e)
            }
        try:
            Path(dst_path).unlink(missing_ok=True)
        except Exception:
            pass
        raise


def _get_2d_plane(zimg, c):
    """从 zarr 数组中提取第 c 个通道的 2D (Y, X) 平面。"""
    import numpy as np
    ndim = len(zimg.shape)
    if ndim == 3:
        return np.asarray(zimg[c]).squeeze()
    elif ndim == 5:
        return np.asarray(zimg[0, c, 0]).squeeze()
    elif ndim == 6:
        return np.asarray(zimg[0, 0, c, :, :, 0]).squeeze()
    else:
        arr = np.asarray(zimg).squeeze()
        if arr.ndim == 3:
            return arr[c]
        elif arr.ndim == 2:
            return arr
        else:
            raise ValueError(
                f"Cannot extract 2D plane from zarr shape {zimg.shape}"
            )


# ---------------------------------------------------------------------------
# GET /api/selectROIs/tiff-status/{sample} — 转换状态查询
# ---------------------------------------------------------------------------
@router.get("/tiff-status/{sample}")
async def tiff_conversion_status(sample: str, request: Request):
    """查询 TIFF 转换状态。"""
    config = _get_config(request)
    samples = config.samplesForROISelection or []
    if sample not in samples:
        raise HTTPException(status_code=404, detail=f"Sample '{sample}' not found")

    cached_path = _get_tiled_cache_path(config, sample)
    if cached_path.exists():
        return {"status": "ready", "progress": "Tiled OME-TIFF available"}

    with _conversion_lock:
        status = _conversion_status.get(sample)

    if status:
        return status
    return {"status": "pending", "progress": "Not started"}


# ---------------------------------------------------------------------------
# GET /api/selectROIs/tiff/{sample} — OME-TIFF 文件服务
# ---------------------------------------------------------------------------

@router.get("/tiff-info/{sample}")
async def tiff_info(sample: str, request: Request):
    """诊断端点：返回 TIFF 文件的格式信息。"""
    config = _get_config(request)
    samples = config.samplesForROISelection or []
    if sample not in samples:
        raise HTTPException(status_code=404, detail=f"Sample '{sample}' not found")

    try:
        check, markers, abx_channels = _get_markers_info(config)
        file_path = get_filepath(config, check, sample, "TIF")
    except Exception as e:
        raise HTTPException(status_code=404, detail=str(e))

    import tifffile
    import os

    info = {"file_path": str(file_path), "file_size_mb": os.path.getsize(file_path) / (1024 * 1024)}
    try:
        tif = tifffile.TiffFile(file_path)
        info["is_ome"] = tif.is_ome
        info["is_bigtiff"] = tif.is_bigtiff
        info["is_shaped"] = tif.is_shaped
        info["is_imagej"] = tif.is_imagej
        info["num_pages"] = len(tif.pages)
        info["num_series"] = len(tif.series)
        if tif.series:
            s0 = tif.series[0]
            info["series0_shape"] = list(s0.shape)
            info["series0_axes"] = s0.axes
            info["series0_dtype"] = str(s0.dtype)
            info["series0_num_levels"] = len(s0.levels)
        if tif.pages:
            p0 = tif.pages[0]
            info["page0_shape"] = list(p0.shape)
            info["page0_compression"] = str(p0.compression)
            info["page0_is_tiled"] = p0.is_tiled
            if p0.is_tiled:
                info["page0_tile_width"] = p0.tilewidth
                info["page0_tile_length"] = p0.tilelength
        # OME-XML 描述
        if tif.is_ome and tif.ome_metadata:
            ome_xml = tif.ome_metadata
            info["ome_xml_length"] = len(ome_xml)
            info["ome_xml_preview"] = ome_xml[:500]
        else:
            desc = tif.pages[0].description if tif.pages else ""
            info["page0_description_length"] = len(desc)
            info["page0_description_preview"] = desc[:500] if desc else ""
        tif.close()
    except Exception as e:
        info["error"] = str(e)

    return info


@router.head("/tiff/{sample}")
@router.get("/tiff/{sample}")
async def serve_tiff(sample: str, request: Request):
    """提供 OME-TIFF 文件服务，支持 HTTP Range Requests。

    如果源文件未分块（untiled），自动转换为 tiled + 金字塔格式并缓存。
    Viv 的 geotiff.js 通过 fromUrl() 发起 Range Requests，
    按需加载 OME-TIFF 文件的特定字节范围。
    """
    config = _get_config(request)

    # 验证样本名称
    samples = config.samplesForROISelection or []
    if sample not in samples:
        raise HTTPException(status_code=404, detail=f"Sample '{sample}' not found")

    # 获取 OME-TIFF 文件路径
    try:
        check, markers, abx_channels = _get_markers_info(config)
        file_path = get_filepath(config, check, sample, "TIF")
    except Exception as e:
        raise HTTPException(status_code=404, detail=f"TIFF file not found: {e}")

    if not Path(file_path).exists():
        raise HTTPException(status_code=404, detail="TIFF file does not exist")

    # 检查是否需要转换
    cached_path = _get_tiled_cache_path(config, sample)
    serve_path = str(file_path)

    if cached_path.exists():
        # 已有缓存的 tiled 版本
        serve_path = str(cached_path)
        logger.info("Serving cached tiled TIFF: %s", serve_path)
    elif _needs_conversion(file_path):
        # 需要转换：检查是否正在转换
        with _conversion_lock:
            status = _conversion_status.get(sample)

        if status and status["status"] == "converting":
            # 正在转换中，返回 202 让前端轮询
            return JSONResponse(
                status_code=202,
                content={
                    "status": "converting",
                    "progress": status.get("progress", "Converting..."),
                    "message": "TIFF file is being converted to tiled format. "
                               "Please poll /api/selectROIs/tiff-status/{sample} "
                               "and retry when ready.",
                },
            )
        elif status and status["status"] == "error":
            raise HTTPException(
                status_code=500,
                detail=f"TIFF conversion failed: {status.get('progress', 'Unknown error')}",
            )
        else:
            # 启动后台转换
            logger.info(
                "Source TIFF is untiled, starting background conversion: %s",
                file_path,
            )
            thread = threading.Thread(
                target=_convert_to_tiled_ome_tiff,
                args=(str(file_path), str(cached_path), sample),
                daemon=True,
            )
            thread.start()
            return JSONResponse(
                status_code=202,
                content={
                    "status": "converting",
                    "progress": "Starting conversion...",
                    "message": "TIFF file is being converted to tiled format for "
                               "efficient web viewing. This may take a few minutes "
                               "for large files.",
                },
            )
    else:
        logger.info("Source TIFF is already tiled, serving directly: %s", serve_path)

    # 调试日志
    import os
    file_size = os.path.getsize(serve_path)
    range_header = request.headers.get("range")
    logger.info(
        "TIFF serve: sample=%s, file=%s, size=%.1f MB, Range=%s",
        sample, serve_path, file_size / (1024 * 1024), range_header,
    )

    response = FileResponse(
        path=serve_path,
        media_type="image/tiff",
        headers={
            "Accept-Ranges": "bytes",
            "Access-Control-Allow-Origin": "*",
            "Access-Control-Allow-Headers": "Range",
            "Access-Control-Expose-Headers": "Content-Range, Content-Length, Accept-Ranges",
            "Cache-Control": "public, max-age=3600",
        },
    )
    return response


# ---------------------------------------------------------------------------
# GET /api/selectROIs/image/{sample}/{channel} — 图像元数据
# ---------------------------------------------------------------------------
@router.get("/image/{sample}/{channel}")
async def get_image_metadata(sample: str, channel: str, request: Request):
    """返回指定样本/通道的图像元数据。

    返回图像尺寸、通道信息和文件路径，供 Viv 前端直接加载。
    Viv 通过 HTTP Range Requests 从 OME-TIFF/Zarr 文件按需加载瓦片，
    无需后端预处理。
    """
    config = _get_config(request)

    try:
        check, markers, abx_channels = _get_markers_info(config)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to load markers: {e}")

    # 验证样本名称
    samples = config.samplesForROISelection or []
    if sample not in samples:
        raise HTTPException(status_code=404, detail=f"Sample '{sample}' not found")

    # 获取所有通道名称
    all_channels = list(markers["marker_name"])

    # 支持 __list__ 占位符：仅返回通道列表，不加载图像元数据
    if channel == "__list__":
        return {
            "sample": sample,
            "channel": None,
            "channel_number": None,
            "file_path": None,
            "width": 0,
            "height": 0,
            "num_levels": 0,
            "num_channels": len(all_channels),
            "all_channels": all_channels,
        }

    # 验证通道名称
    if channel not in all_channels:
        raise HTTPException(status_code=404, detail=f"Channel '{channel}' not found")

    try:
        channel_number = marker_channel_number(config, markers, channel)
        file_path = get_filepath(config, check, sample, "TIF")
    except Exception as e:
        raise HTTPException(
            status_code=404, detail=f"Image file not found: {e}"
        )

    # 获取图像尺寸信息（通过 tifffile 读取元数据，不加载完整图像）
    import tifffile

    try:
        tiff = tifffile.TiffFile(file_path)
        # 获取全分辨率尺寸
        page = tiff.pages[0]
        height = page.shape[-2] if len(page.shape) >= 2 else page.shape[0]
        width = page.shape[-1] if len(page.shape) >= 2 else page.shape[1]

        # 检查是否为金字塔格式
        num_levels = len(tiff.series[0].levels) if tiff.series else 1
        num_channels = len(tiff.pages) if tiff.pages else 1

        tiff.close()
    except Exception as e:
        raise HTTPException(
            status_code=500, detail=f"Failed to read image metadata: {e}"
        )

    return {
        "sample": sample,
        "channel": channel,
        "channel_number": channel_number,
        "file_path": str(file_path),
        "width": int(width),
        "height": int(height),
        "num_levels": num_levels,
        "num_channels": num_channels,
        "all_channels": all_channels,
    }


# ---------------------------------------------------------------------------
# GET /api/selectROIs/geojson/{sample} — 获取 GeoJSON
# ---------------------------------------------------------------------------
@router.get("/geojson/{sample}")
async def get_geojson(sample: str, request: Request):
    """获取指定样本的 GeoJSON ROI 数据。

    如果 GeoJSON 文件不存在，返回空的 FeatureCollection。
    """
    config = _get_config(request)

    # 验证样本名称
    samples = config.samplesForROISelection or []
    if sample not in samples:
        raise HTTPException(status_code=404, detail=f"Sample '{sample}' not found")

    geojson_path = _geojson_dir(config) / f"{sample}.geojson"

    if not geojson_path.exists():
        # 返回空的 FeatureCollection
        return {
            "type": "FeatureCollection",
            "metadata": {"sample": sample},
            "features": [],
        }

    try:
        geojson = load_geojson(str(geojson_path))
    except Exception as e:
        raise HTTPException(
            status_code=500, detail=f"Failed to load GeoJSON: {e}"
        )

    return geojson


# ---------------------------------------------------------------------------
# POST /api/selectROIs/geojson/{sample} — 保存 GeoJSON
# ---------------------------------------------------------------------------
@router.post("/geojson/{sample}")
async def save_geojson_endpoint(sample: str, request: Request):
    """保存指定样本的 GeoJSON ROI 数据。

    同时更新 GeoJSON 文件和 QC Report。
    请求体应为有效的 GeoJSON FeatureCollection。
    """
    config = _get_config(request)

    # 验证样本名称
    samples = config.samplesForROISelection or []
    if sample not in samples:
        raise HTTPException(status_code=404, detail=f"Sample '{sample}' not found")

    # 解析请求体
    try:
        geojson_data = await request.json()
    except Exception as e:
        raise HTTPException(status_code=422, detail=f"Invalid JSON body: {e}")

    # 验证 GeoJSON 格式
    if not isinstance(geojson_data, dict):
        raise HTTPException(status_code=422, detail="GeoJSON must be a JSON object")
    if geojson_data.get("type") != "FeatureCollection":
        raise HTTPException(
            status_code=422, detail="GeoJSON type must be 'FeatureCollection'"
        )

    # 确保 GeoJSON 目录存在
    geojson_dir = _geojson_dir(config)
    geojson_dir.mkdir(parents=True, exist_ok=True)

    # 保存 GeoJSON 文件
    geojson_path = geojson_dir / f"{sample}.geojson"
    try:
        save_geojson(geojson_data, str(geojson_path))
    except Exception as e:
        raise HTTPException(
            status_code=500, detail=f"Failed to save GeoJSON: {e}"
        )

    # 更新 QC Report
    try:
        qc_report = _load_qc_report(config)
        if "selectROIs" not in qc_report or qc_report["selectROIs"] is None:
            qc_report["selectROIs"] = {}

        # 从 GeoJSON features 中提取通道信息
        channels_with_artifacts = set()
        for feature in geojson_data.get("features", []):
            ch = feature.get("properties", {}).get("channel")
            if ch:
                channels_with_artifacts.add(ch)

        qc_report["selectROIs"][sample] = {
            "geojson_path": str(geojson_path),
            "channels_with_artifacts": sorted(channels_with_artifacts),
        }

        _save_qc_report(config, qc_report)
    except Exception as e:
        logger.warning("Failed to update QC Report: %s", e)

    return {
        "status": "saved",
        "sample": sample,
        "geojson_path": str(geojson_path),
        "num_features": len(geojson_data.get("features", [])),
    }


# ---------------------------------------------------------------------------
# POST /api/selectROIs/apply — 触发 apply 重新过滤
# ---------------------------------------------------------------------------
@router.post("/apply")
async def apply_rois(request: Request):
    """触发 selectROIs 模块的 apply 函数重新过滤数据。

    从 GeoJSON 文件加载所有样本的 ROI 数据，
    调用 selectROIs.apply 重新过滤伪影区域内的细胞，
    并保存更新后的检查点。
    """
    config = _get_config(request)

    samples = config.samplesForROISelection or []
    if not samples:
        return {"status": "skipped", "message": "No samples for ROI selection"}

    # 从 GeoJSON 文件加载所有样本的 ROI 参数
    geojson_dir = _geojson_dir(config)
    params = {}

    for sample in samples:
        geojson_path = geojson_dir / f"{sample}.geojson"
        if geojson_path.exists():
            try:
                geojson_data = load_geojson(str(geojson_path))
                # 按通道分组 features
                channel_geojsons = {}
                for feature in geojson_data.get("features", []):
                    ch = feature.get("properties", {}).get("channel", "unknown")
                    if ch not in channel_geojsons:
                        channel_geojsons[ch] = {
                            "type": "FeatureCollection",
                            "metadata": geojson_data.get("metadata", {}),
                            "features": [],
                        }
                    channel_geojsons[ch]["features"].append(feature)
                params[sample] = channel_geojsons
            except Exception as e:
                logger.warning(
                    "Failed to load GeoJSON for sample %s: %s", sample, e
                )
                continue

    # 加载当前数据（从 selectROIs 前一个模块的检查点）
    try:
        import pandas as pd

        # selectROIs 是流程中第二个模块，前一个是 aggregateData
        checkpoint_dir = Path(config.outDir) / "checkpoints"
        # 优先读取 aggregateData checkpoint（selectROIs 的输入）
        agg_checkpoint = checkpoint_dir / "aggregateData.parquet"
        if agg_checkpoint.exists():
            data = pd.read_parquet(agg_checkpoint)
            logger.info("Loaded checkpoint: %s (%d rows)", agg_checkpoint, len(data))
        else:
            # 回退：尝试读取任何可用的 checkpoint
            parquet_files = sorted(checkpoint_dir.glob("*.parquet"))
            if not parquet_files:
                return {
                    "status": "saved_only",
                    "message": "GeoJSON saved. No checkpoint data found yet — "
                               "ROI filtering will be applied when the pipeline "
                               "reaches the selectROIs step.",
                }
            data = pd.read_parquet(parquet_files[0])
            logger.info("Loaded fallback checkpoint: %s (%d rows)", parquet_files[0], len(data))
    except Exception as e:
        raise HTTPException(
            status_code=500,
            detail=f"Failed to load checkpoint data: {e}",
        )

    # 调用 selectROIs.apply
    try:
        from ...modules.selectROIs import apply as selectROIs_apply

        filtered_data = selectROIs_apply(data, params, config, config)
    except Exception as e:
        raise HTTPException(
            status_code=500,
            detail=f"Failed to apply ROI filtering: {e}",
        )

    # 保存更新后的检查点
    try:
        checkpoint_path = Path(config.outDir) / "checkpoints" / "selectROIs.parquet"
        checkpoint_path.parent.mkdir(parents=True, exist_ok=True)
        import pyarrow
        import pyarrow.parquet
        table = pyarrow.Table.from_pandas(filtered_data)
        pyarrow.parquet.write_table(table, checkpoint_path)
        logger.info("Saved checkpoint: %s (%d rows)", checkpoint_path, len(filtered_data))
    except Exception as e:
        raise HTTPException(
            status_code=500,
            detail=f"Failed to save checkpoint: {e}",
        )

    original_count = len(data)
    filtered_count = len(filtered_data)
    dropped_count = original_count - filtered_count

    return {
        "status": "applied",
        "original_cell_count": original_count,
        "filtered_cell_count": filtered_count,
        "dropped_cell_count": dropped_count,
    }
