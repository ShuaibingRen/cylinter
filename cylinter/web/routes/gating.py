"""gating Web 审查路由。

提供 gating 模块的 Web 审查 API 端点：
- GET  /api/gating/markers          — 列出标记
- GET  /api/gating/scatter/{marker}/{sample} — 散点数据
- POST /api/gating/threshold        — 更新阈值
- POST /api/gating/apply            — 触发 apply 重新计算

需求：9.3, 9.4, 9.5
"""

import logging
import yaml
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from natsort import natsorted

from ...utils import (
    input_check,
    read_markers,
    sort_qc_report,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/gating", tags=["gating"])


# ---------------------------------------------------------------------------
# Pydantic 请求模型
# ---------------------------------------------------------------------------

class ThresholdRequest(BaseModel):
    """POST /api/gating/threshold 请求体。"""
    marker: str
    sample: str
    condition: str
    replicate: str
    threshold: float


# ---------------------------------------------------------------------------
# 辅助函数
# ---------------------------------------------------------------------------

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
    """保存 QC Report，按 gating key 顺序排序。"""
    report_path = _qc_report_path(config)
    gating_keys = list(qc_report.get("gating", {}).keys())
    qc_report_sorted = sort_qc_report(
        qc_report, module="gating", order=gating_keys
    )
    with open(report_path, "w") as f:
        yaml.dump(qc_report_sorted, f, sort_keys=False, allow_unicode=False)


def _load_checkpoint_data(config):
    """加载最近的检查点数据。

    优先读取 gating 前一个模块（setContrast）的 checkpoint，
    回退到 checkpoints/ 下最新的 parquet 文件。
    """
    import pandas as pd

    checkpoint_dir = Path(config.outDir) / "checkpoints"

    # gating 的前一个模块是 setContrast
    preferred = checkpoint_dir / "setContrast.parquet"
    if preferred.exists():
        return pd.read_parquet(preferred)

    # 回退：按修改时间找最新的 checkpoint
    parquet_files = sorted(
        checkpoint_dir.glob("*.parquet"),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    if parquet_files:
        return pd.read_parquet(parquet_files[0])

    raise FileNotFoundError(
        f"No checkpoint files found in {checkpoint_dir}. "
        "Run the pipeline first to generate checkpoint data."
    )


# ---------------------------------------------------------------------------
# GET /api/gating/markers — 列出标记
# ---------------------------------------------------------------------------
@router.get("/markers")
async def list_markers(request: Request):
    """列出所有可用于 gating 的标记和样本信息。

    返回抗体通道列表、样本列表，以及每个标记/样本组合的
    当前门控阈值（如果已存在于 QC Report 中）。
    """
    config = _get_config(request)

    try:
        check, markers, abx_channels = _get_markers_info(config)
    except Exception as e:
        logger.error("Failed to load markers info: %s", e, exc_info=True)
        raise HTTPException(
            status_code=500,
            detail=f"Failed to load markers info: {e}. "
                   f"Check that inDir ({config.inDir}) contains the expected files.",
        )

    # 排除指定通道
    abx_channels = [
        ch for ch in abx_channels
        if ch not in config.channelExclusionsGating
    ]

    # 加载数据以获取样本列表
    try:
        data = _load_checkpoint_data(config)
    except Exception as e:
        logger.error("Failed to load checkpoint data: %s", e, exc_info=True)
        raise HTTPException(
            status_code=500, detail=f"Failed to load checkpoint data: {e}"
        )

    # 排除指定样本
    filtered_data = data[~data["Sample"].isin(config.samplesToRemoveGating)]
    samples = natsorted(filtered_data["Sample"].unique().tolist())

    # 加载 QC Report 中已有的门控阈值
    qc_report = _load_qc_report(config)
    existing_gates = qc_report.get("gating", {}) or {}

    # 构建每个标记/样本组合的信息
    gate_info = []
    for marker in abx_channels:
        for sample in samples:
            sample_data = filtered_data[filtered_data["Sample"] == sample]
            cond = sample_data["Condition"].unique().item()
            rep = sample_data["Replicate"].unique().item()
            key = f"{marker}, {sample}, {cond}, {rep}"

            gate_value = existing_gates.get(key)
            gate_info.append({
                "key": key,
                "marker": marker,
                "sample": sample,
                "condition": str(cond),
                "replicate": str(rep),
                "threshold": float(gate_value) if gate_value is not None else None,
            })

    return {
        "markers": abx_channels,
        "samples": samples,
        "gates": gate_info,
    }


# ---------------------------------------------------------------------------
# GET /api/gating/scatter/{marker}/{sample} — 散点数据
# ---------------------------------------------------------------------------
@router.get("/scatter/{marker}/{sample}")
async def get_scatter_data(marker: str, sample: str, request: Request):
    """返回指定标记/样本组合的散点图数据。

    返回信号强度值和细胞面积值，以及当前门控阈值（如果存在）。
    """
    config = _get_config(request)

    try:
        check, markers, abx_channels = _get_markers_info(config)
    except Exception as e:
        raise HTTPException(
            status_code=500, detail=f"Failed to load markers: {e}"
        )

    # 排除指定通道
    abx_channels = [
        ch for ch in abx_channels
        if ch not in config.channelExclusionsGating
    ]

    # 验证标记名称
    if marker not in abx_channels:
        raise HTTPException(
            status_code=404, detail=f"Marker '{marker}' not found"
        )

    # 加载数据
    try:
        data = _load_checkpoint_data(config)
    except Exception as e:
        raise HTTPException(
            status_code=500, detail=f"Failed to load checkpoint data: {e}"
        )

    # 排除指定样本
    filtered_data = data[~data["Sample"].isin(config.samplesToRemoveGating)]
    samples = natsorted(filtered_data["Sample"].unique().tolist())

    # 验证样本名称
    if sample not in samples:
        raise HTTPException(
            status_code=404, detail=f"Sample '{sample}' not found"
        )

    # 获取该标记/样本组合的数据
    sample_data = filtered_data[filtered_data["Sample"] == sample]

    if marker not in sample_data.columns:
        raise HTTPException(
            status_code=404,
            detail=f"Marker '{marker}' not found in data columns",
        )

    signal_values = sample_data[marker].tolist()
    area_values = sample_data["Area"].tolist()

    # 获取 condition 和 replicate
    cond = sample_data["Condition"].unique().item()
    rep = sample_data["Replicate"].unique().item()
    key = f"{marker}, {sample}, {cond}, {rep}"

    # 查找已有的门控阈值
    qc_report = _load_qc_report(config)
    existing_gates = qc_report.get("gating", {}) or {}
    gate_value = existing_gates.get(key)

    return {
        "key": key,
        "marker": marker,
        "sample": sample,
        "condition": str(cond),
        "replicate": str(rep),
        "signal_values": signal_values,
        "area_values": area_values,
        "threshold": float(gate_value) if gate_value is not None else None,
        "num_cells": len(signal_values),
    }


# ---------------------------------------------------------------------------
# POST /api/gating/threshold — 更新阈值
# ---------------------------------------------------------------------------
@router.post("/threshold")
async def update_threshold(body: ThresholdRequest, request: Request):
    """更新指定标记/样本组合的门控阈值。

    将新阈值写入 QC Report。
    """
    config = _get_config(request)

    # 构建 gating key
    key = f"{body.marker}, {body.sample}, {body.condition}, {body.replicate}"

    # 加载并更新 QC Report
    qc_report = _load_qc_report(config)
    if "gating" not in qc_report or qc_report["gating"] is None:
        qc_report["gating"] = {}

    qc_report["gating"][key] = float(body.threshold)

    # 保存 QC Report
    try:
        _save_qc_report(config, qc_report)
    except Exception as e:
        raise HTTPException(
            status_code=500, detail=f"Failed to save QC Report: {e}"
        )

    logger.info("Updated gate for %s: %.4f", key, body.threshold)

    return {
        "status": "updated",
        "key": key,
        "threshold": float(body.threshold),
    }


# ---------------------------------------------------------------------------
# POST /api/gating/apply — 触发 apply 重新计算
# ---------------------------------------------------------------------------
@router.post("/apply")
async def apply_gates(request: Request):
    """触发 gating 模块的 apply 函数重新计算布尔向量和细胞分类。

    从 QC Report 中读取所有门控阈值，调用 gating.apply 重新处理数据，
    并保存更新后的检查点。
    """
    config = _get_config(request)

    # 加载 QC Report 中的门控阈值
    qc_report = _load_qc_report(config)
    existing_gates = qc_report.get("gating", {}) or {}

    if not existing_gates:
        raise HTTPException(
            status_code=400,
            detail="No gate thresholds found in QC Report. "
                   "Please set thresholds before applying.",
        )

    # 检查是否有 None 值
    missing_keys = [k for k, v in existing_gates.items() if v is None]
    if missing_keys:
        raise HTTPException(
            status_code=400,
            detail=f"Missing gate values for: {', '.join(missing_keys[:5])}"
                   + (f" and {len(missing_keys) - 5} more"
                      if len(missing_keys) > 5 else ""),
        )

    # 加载检查点数据
    try:
        data = _load_checkpoint_data(config)
    except Exception as e:
        raise HTTPException(
            status_code=500,
            detail=f"Failed to load checkpoint data: {e}",
        )

    original_count = len(data)

    # 调用 gating.apply
    try:
        from ...modules.gating import apply as gating_apply

        processed_data = gating_apply(
            data, existing_gates, config, config
        )
    except Exception as e:
        raise HTTPException(
            status_code=500,
            detail=f"Failed to apply gating: {e}",
        )

    # 保存更新后的检查点
    try:
        from ...utils import save_dataframe

        save_dataframe(processed_data, str(config.outDir), "gating")
    except Exception as e:
        raise HTTPException(
            status_code=500,
            detail=f"Failed to save checkpoint: {e}",
        )

    processed_count = len(processed_data)

    return {
        "status": "applied",
        "original_cell_count": original_count,
        "processed_cell_count": processed_count,
        "num_gates": len(existing_gates),
    }
