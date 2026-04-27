# 设计文档：CyLinter 自动化模式与 Web 界面重构

## 概述

本设计文档描述了 CyLinter 管道从基于 Napari/Qt 的交互式 GUI 向"CLI 自动模式 + 选择性 Web UI"架构的重构方案。核心目标是使管道能在无头 Linux 服务器上全自动运行，同时为需要人工判断的模块（selectROIs、gating）提供轻量级浏览器交互界面。

### 设计目标

1. **移除 Napari/Qt 依赖**：所有模块默认以自动模式运行，不启动任何 GUI 窗口
2. **模块 compute + apply 重构**：将 9 个交互模块拆分为纯计算函数和应用函数，实现逻辑解耦
3. **静态 HTML 审查报告**：每个模块生成独立的 HTML 报告，使用 `ReportBuilder` 工具类统一模板和 base64 图像嵌入
4. **轻量级 Web UI**：仅 selectROIs 和 gating 模块提供 FastAPI + Viv/deck.gl 浏览器交互界面
5. **GeoJSON ROI 导出**：selectROIs 模块将 ROI 多边形导出为 GeoJSON 格式，兼容第三方工具
6. **CLI 扩展**：新增 `--web-review`、`--override`、`--override-file`、`--rerun`、`--report-dir`、`--module` 参数

### 设计决策与理由

| 决策 | 理由 |
|------|------|
| 使用 `compute` + `apply` 两函数模式而非三函数 | `get_review_data` 可作为 `compute` 返回值的一部分，减少接口复杂度；审查报告生成可在 `compute` 之后独立调用 |
| 使用 `artifact_detector_v3`（经典形态学）而非 MLP | 已有实现经过验证，无需训练数据，在无头环境下更可靠 |
| pruneOutliers 使用固定百分位 `[1.0, 99.0]` 而非 IQR/MAD | 简单可预测，与当前交互模式中用户常用的默认值一致，通过 override 机制可按通道自定义 |
| clustering 使用轮廓系数自动搜索 MCS | 提供客观的聚类质量评估，避免人工试错 |
| Web UI 仅限 selectROIs 和 gating | 这两个模块需要空间/图像上下文的人工判断，其他模块的统计默认值足够可靠 |
| ROI 导出为 GeoJSON 而非自定义格式 | GeoJSON 是开放标准，deck.gl 原生支持，QuPath/FIJI 等工具可直接导入 |
| HTML 报告使用 base64 嵌入图像 | 生成完全独立的单文件报告，无需额外资源文件，便于分享和归档 |

## 架构

### 系统架构图

```mermaid
graph TB
    subgraph CLI["CLI 入口 (cylinter.py)"]
        ArgParser["argparse 扩展<br/>--web-review, --override,<br/>--override-file, --rerun,<br/>--report-dir, --module"]
    end

    subgraph Pipeline["管道运行器 (pipeline.py)"]
        RunPipeline["run_pipeline()"]
        OverrideLoader["OverrideLoader<br/>加载 CLI/YAML 覆盖参数"]
        Checkpoint["save_checkpoint()<br/>Parquet 检查点"]
    end

    subgraph Modules["模块层 (modules/)"]
        direction TB
        subgraph AutoModules["自动模式模块"]
            IF["intensityFilter<br/>compute → apply"]
            AF["areaFilter<br/>compute → apply"]
            CC["cycleCorrelation<br/>compute → apply"]
            PO["pruneOutliers<br/>compute → apply"]
            MQ["metaQC<br/>compute → apply"]
            SC["setContrast<br/>compute → apply"]
            CL["clustering<br/>compute → apply"]
        end
        subgraph WebModules["Web UI 模块"]
            SR["selectROIs<br/>compute → apply"]
            GA["gating<br/>compute → apply"]
        end
        subgraph PassThrough["直通模块（无需重构）"]
            AD["aggregateData"]
            LT["logTransform"]
            PCA_M["PCA"]
            CM["clustermap"]
            FS["frequencyStats"]
            CT["curateThumbnails"]
        end
    end

    subgraph Shared["共享工具层"]
        RB["ReportBuilder<br/>HTML 模板 + base64 嵌入"]
        GMM["compute_gmm()<br/>GMM 阈值计算"]
        AD3["artifact_detector_v3()<br/>经典形态学伪影检测"]
        GeoJSON["GeoJSON 导出工具"]
        QCReport["QC Report YAML 读写"]
    end

    subgraph WebUI["Web UI 层"]
        FastAPI["FastAPI 服务器"]
        VivFE["Viv + deck.gl 前端<br/>OME-TIFF/Zarr 渲染"]
        GatingFE["Gating 交互前端<br/>散点图 + 滑块"]
    end

    CLI --> Pipeline
    RunPipeline --> Modules
    Modules --> Shared
    Modules --> Checkpoint
    WebModules --> WebUI
    FastAPI --> Shared
```

### 模块执行流程

```mermaid
sequenceDiagram
    participant CLI as CLI
    participant PL as Pipeline
    participant MOD as Module
    participant RB as ReportBuilder
    participant QC as QC Report
    participant CP as Checkpoint

    CLI->>PL: run_pipeline(config, overrides)
    loop 每个模块
        PL->>MOD: module(data, qc, config)
        
        alt 重构模块（自动模式）
            MOD->>MOD: result = compute(data, qc, config)
            MOD->>QC: 写入自动参数
            MOD->>MOD: data = apply(data, result.params)
            MOD->>RB: 生成 HTML 审查报告
        else 直通模块
            MOD->>MOD: data = process(data, qc, config)
        end
        
        PL->>CP: save_checkpoint(data)
    end
```

### 目录结构变更

```
cylinter/
├── cylinter.py          # CLI 入口（扩展 argparse）
├── pipeline.py          # 管道运行器（新增 override 加载）
├── components.py        # QC 类 + 模块注册（移除 Napari/Qt 依赖）
├── config.py            # Config 类（不变）
├── utils.py             # 共享工具（移除 Napari 导入，保留 compute_gmm、artifact_detector_v3）
├── report_builder.py    # 新增：ReportBuilder HTML 报告生成工具
├── override_loader.py   # 新增：参数覆盖加载器
├── geojson_utils.py     # 新增：GeoJSON 导出/导入工具
├── web/                 # 新增：Web UI 层
│   ├── __init__.py
│   ├── app.py           # FastAPI 应用
│   ├── routes/
│   │   ├── selectROIs.py
│   │   └── gating.py
│   └── static/          # Viv/deck.gl 前端资源
│       ├── index.html
│       ├── selectROIs.js
│       └── gating.js
└── modules/
    ├── intensityFilter.py   # 重构：compute + apply
    ├── areaFilter.py        # 重构：compute + apply
    ├── cycleCorrelation.py  # 重构：compute + apply
    ├── pruneOutliers.py     # 重构：compute + apply
    ├── metaQC.py            # 重构：compute + apply
    ├── setContrast.py       # 重构：compute + apply
    ├── clustering.py        # 重构：compute + apply
    ├── selectROIs.py        # 重构：compute + apply + GeoJSON
    ├── gating.py            # 重构：compute + apply
    ├── aggregateData.py     # 不变
    ├── logTransform.py      # 不变
    ├── PCA.py               # 不变
    ├── clustermap.py        # 不变
    ├── frequencyStats.py    # 不变
    └── curateThumbnails.py  # 不变
```

## 组件与接口

### 1. 模块 compute/apply 接口规范

所有重构模块遵循统一的接口模式：

```python
from dataclasses import dataclass, field
from typing import Dict, Any, Optional
import pandas as pd

@dataclass
class ModuleResult:
    """模块 compute 函数的统一返回类型"""
    params: Dict[str, Any]           # 自动计算的参数（写入 QC Report）
    review_data: Optional[Any] = None  # 用于生成审查报告的数据（图表、统计等）
    metadata: Dict[str, Any] = field(default_factory=dict)  # 额外元数据

# 每个重构模块导出以下函数：
def compute(data: pd.DataFrame, qc: 'QC', config: 'Config') -> ModuleResult:
    """纯计算函数：执行统计/ML 计算，返回默认参数和审查数据。
    不修改 data，不产生副作用。"""
    ...

def apply(data: pd.DataFrame, params: Dict[str, Any], qc: 'QC', config: 'Config') -> pd.DataFrame:
    """应用函数：使用给定参数过滤/转换数据，返回处理后的 DataFrame。"""
    ...

def generate_report(review_data: Any, params: Dict[str, Any], report_dir: str, report_builder: 'ReportBuilder') -> str:
    """生成 HTML 审查报告，返回报告文件路径。"""
    ...
```

### 2. 各模块 compute/apply 详细接口

#### intensityFilter

```python
def compute(data: pd.DataFrame, qc: QC, config: Config) -> ModuleResult:
    """对每个样本使用 GMM 计算 DNA 强度的上下阈值。
    
    Returns:
        ModuleResult.params: {sample_name: [lower_cutoff, upper_cutoff], ...}
        ModuleResult.review_data: {sample_name: {histogram_data, gmm_curves, cutoff_lines}, ...}
    """

def apply(data: pd.DataFrame, params: Dict[str, list], qc: QC, config: Config) -> pd.DataFrame:
    """使用阈值过滤每个样本的数据，移除 DNA 强度超出范围的细胞。"""
```

#### areaFilter

```python
def compute(data: pd.DataFrame, qc: QC, config: Config) -> ModuleResult:
    """对每个样本使用 GMM 计算细胞面积的上下阈值。
    
    Returns:
        ModuleResult.params: {sample_name: [lower_cutoff, upper_cutoff], ...}
        ModuleResult.review_data: {sample_name: {histogram_data, gmm_curves, cutoff_lines}, ...}
    """

def apply(data: pd.DataFrame, params: Dict[str, list], qc: QC, config: Config) -> pd.DataFrame:
    """使用阈值过滤每个样本的数据，移除面积超出范围的细胞。"""
```

#### cycleCorrelation

```python
def compute(data: pd.DataFrame, qc: QC, config: Config) -> ModuleResult:
    """对每个样本使用 GMM 计算 DNA 周期比率的上下阈值。
    
    Returns:
        ModuleResult.params: {sample_name: [lower_cutoff, upper_cutoff], ...}
        ModuleResult.review_data: {sample_name: {histogram_data, gmm_curves, cutoff_lines}, ...}
    """

def apply(data: pd.DataFrame, params: Dict[str, list], qc: QC, config: Config) -> pd.DataFrame:
    """使用阈值过滤每个样本的数据，移除 DNA 周期比率超出范围的细胞。"""
```

#### pruneOutliers

```python
def compute(data: pd.DataFrame, qc: QC, config: Config) -> ModuleResult:
    """对每个抗体通道使用固定百分位截断 [1.0, 99.0]。
    
    Returns:
        ModuleResult.params: {channel_name: [lower_percentile, upper_percentile], ...}
        ModuleResult.review_data: {channel_name: {per_sample_histograms, scatter_data, cell_counts}, ...}
    """

def apply(data: pd.DataFrame, params: Dict[str, list], qc: QC, config: Config) -> pd.DataFrame:
    """按通道顺序依次应用百分位截断，每个通道截断后重新缩放残余信号至 [0, 1]。"""
```

#### metaQC

```python
def compute(data: pd.DataFrame, qc: QC, config: Config) -> ModuleResult:
    """使用默认 MCS=200 和 reclass_tuple=(0.75, 0.75) 执行 UMAP/HDBSCAN 聚类和重分类。
    
    Returns:
        ModuleResult.params: {mcs: int, reclass_tuple: (float, float), chunk_results: [...]}
        ModuleResult.review_data: {umap_embeddings, cluster_labels, qc_status, reclass_status}
    """

def apply(data: pd.DataFrame, params: Dict[str, Any], qc: QC, config: Config) -> pd.DataFrame:
    """根据重分类结果标记 clean/noisy 细胞，过滤 noisy 细胞。"""
```

#### setContrast

```python
def compute(data: pd.DataFrame, qc: QC, config: Config) -> ModuleResult:
    """对每个抗体通道使用第 1/99 百分位计算对比度范围。
    
    Returns:
        ModuleResult.params: {channel_name: [contrast_min, contrast_max], ...}
    """

def apply(data: pd.DataFrame, params: Dict[str, list], qc: QC, config: Config) -> pd.DataFrame:
    """将对比度参数写入 QC Report，数据本身不变（直通）。"""
```

#### clustering

```python
def compute(data: pd.DataFrame, qc: QC, config: Config) -> ModuleResult:
    """在候选 MCS 值上搜索最优聚类参数。
    
    候选 MCS: [50, 100, 200, 300, 500, 1000]（可通过 override 自定义）
    选择标准: 最高平均 Silhouette Score
    
    Returns:
        ModuleResult.params: {mcs: int, silhouette_scores: {mcs: score, ...}}
        ModuleResult.review_data: {embedding, cluster_labels, silhouette_plot_data}
    """

def apply(data: pd.DataFrame, params: Dict[str, Any], qc: QC, config: Config) -> pd.DataFrame:
    """使用最优 MCS 执行最终聚类，将聚类标签添加到数据中。"""
```

#### selectROIs

```python
def compute(data: pd.DataFrame, qc: QC, config: Config) -> ModuleResult:
    """使用 artifact_detector_v3 对每个样本/通道自动检测伪影。
    
    Returns:
        ModuleResult.params: {sample_name: {channel: roi_polygons_geojson, ...}, ...}
        ModuleResult.review_data: {sample_name: {channel: {thumbnail, mask_overlay}, ...}, ...}
    """

def apply(data: pd.DataFrame, params: Dict[str, Any], qc: QC, config: Config) -> pd.DataFrame:
    """根据 ROI 多边形过滤位于伪影区域内的细胞。"""
```

#### gating

```python
def compute(data: pd.DataFrame, qc: QC, config: Config) -> ModuleResult:
    """对每个标记/样本组合使用 GMM 计算默认门控阈值。
    
    Returns:
        ModuleResult.params: {"marker, sample, condition, replicate": gate_value, ...}
        ModuleResult.review_data: {key: {scatter_data, gate_line}, ...}
    """

def apply(data: pd.DataFrame, params: Dict[str, Any], qc: QC, config: Config) -> pd.DataFrame:
    """使用门控阈值减去信号、二值化，计算布尔向量和细胞分类。"""
```

### 3. ReportBuilder 工具类

```python
class ReportBuilder:
    """HTML 审查报告生成工具。
    
    提供统一的 HTML 模板、base64 图像嵌入和报告组装功能。
    每个模块负责生成自己的 matplotlib 图表，ReportBuilder 负责将图表
    嵌入到标准化的 HTML 模板中。
    """
    
    def __init__(self, report_dir: str, module_name: str):
        """初始化报告构建器。
        
        Args:
            report_dir: 报告输出目录
            module_name: 模块名称（用于文件命名和标题）
        """
    
    def add_section(self, title: str, content: str = "", figures: list = None):
        """添加报告章节。
        
        Args:
            title: 章节标题
            content: HTML 文本内容
            figures: matplotlib Figure 对象列表
        """
    
    def add_parameter_table(self, params: Dict[str, Any]):
        """添加参数摘要表格。"""
    
    def figure_to_base64(self, fig) -> str:
        """将 matplotlib Figure 转换为 base64 编码的 PNG 字符串。"""
    
    def build(self) -> str:
        """组装并写入最终 HTML 文件，返回文件路径。"""
```

### 4. OverrideLoader 参数覆盖加载器

```python
class OverrideLoader:
    """加载和合并 CLI/YAML 参数覆盖。"""
    
    def __init__(self, cli_overrides: list = None, override_file: str = None):
        """
        Args:
            cli_overrides: CLI --override 参数列表，格式 ["module param=value", ...]
            override_file: --override-file 指定的 YAML 文件路径
        """
    
    def get_module_overrides(self, module_name: str) -> Dict[str, Any]:
        """获取指定模块的覆盖参数。"""
    
    def validate(self, module_name: str, valid_params: list) -> None:
        """验证覆盖参数名称是否有效，无效则抛出异常。"""
```

Override YAML 文件格式：

```yaml
intensityFilter:
  sample_001: [0.5, 8.0]
  sample_002: [0.3, 7.5]

pruneOutliers:
  CD3: [2.0, 98.0]
  CD8: [0.5, 99.5]

clustering:
  mcs_candidates: [100, 200, 500]
```

### 5. GeoJSON 工具

```python
def mask_to_geojson(mask: np.ndarray, sample_name: str, channel_name: str) -> dict:
    """将二值掩膜转换为 GeoJSON FeatureCollection。
    
    使用 cv2.findContours 提取多边形轮廓，转换为 GeoJSON Polygon 几何体。
    """

def geojson_to_mask(geojson: dict, shape: tuple) -> np.ndarray:
    """将 GeoJSON FeatureCollection 转换回二值掩膜。"""

def save_geojson(features: dict, output_path: str) -> None:
    """保存 GeoJSON 到文件。"""

def load_geojson(path: str) -> dict:
    """从文件加载 GeoJSON。"""
```

### 6. Web UI 层（FastAPI + Viv/deck.gl）

```python
# web/app.py
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

app = FastAPI(title="CyLinter Web Review")

# 静态文件服务（Viv/deck.gl 前端）
app.mount("/static", StaticFiles(directory="static"), name="static")

# selectROIs 路由
@app.get("/api/selectROIs/samples")
async def list_samples(): ...

@app.get("/api/selectROIs/image/{sample}/{channel}")
async def get_image_metadata(sample: str, channel: str): ...

@app.get("/api/selectROIs/geojson/{sample}")
async def get_geojson(sample: str): ...

@app.post("/api/selectROIs/geojson/{sample}")
async def save_geojson(sample: str, geojson: dict): ...

@app.post("/api/selectROIs/apply")
async def apply_rois(): ...

# gating 路由
@app.get("/api/gating/markers")
async def list_markers(): ...

@app.get("/api/gating/scatter/{marker}/{sample}")
async def get_scatter_data(marker: str, sample: str): ...

@app.post("/api/gating/threshold")
async def update_threshold(marker: str, sample: str, value: float): ...

@app.post("/api/gating/apply")
async def apply_gates(): ...
```

### 7. CLI 扩展接口

```python
# cylinter.py 新增参数
parser.add_argument('--web-review', type=str, metavar='MODULE',
    help='启动指定模块的 Web 审查界面 (selectROIs|gating)')
parser.add_argument('--override', nargs='+', action='append',
    help='覆盖模块参数: --override <module> <param>=<value>')
parser.add_argument('--override-file', type=path_resolved,
    help='从 YAML 文件加载覆盖参数')
parser.add_argument('--rerun', type=str, metavar='MODULE',
    help='从指定模块的前一个检查点重新执行')
parser.add_argument('--report-dir', type=path_resolved,
    help='审查报告输出目录（默认 <outDir>/reports/）')
# --module 已存在，保持不变
```

### 8. Pipeline 运行器修改

```python
def run_pipeline(config, start_module_name, overrides=None, report_dir=None):
    """
    修改后的管道运行器。
    
    变更：
    1. 接受 overrides 参数（OverrideLoader 实例）
    2. 接受 report_dir 参数
    3. 对重构模块调用 compute → merge_overrides → apply → generate_report
    4. 对直通模块保持原有调用方式
    5. 在 QC Report 中记录每个模块的运行模式
    """
```

## 数据模型

### QC Report YAML 结构（扩展）

```yaml
# cylinter_report.yml

aggregateData:
  mode: auto  # 新增：运行模式标记

selectROIs:
  mode: auto
  sample_001:
    geojson_path: "output/geojson/sample_001.geojson"
    channels_with_artifacts: ["CD3", "CD8"]
  sample_002:
    geojson_path: "output/geojson/sample_002.geojson"
    channels_with_artifacts: []

intensityFilter:
  mode: auto
  sample_001: [0.5, 8.0]
  sample_002: [0.3, 7.5]

areaFilter:
  mode: auto
  sample_001: [100.0, 5000.0]
  sample_002: [120.0, 4800.0]

cycleCorrelation:
  mode: auto
  sample_001: [0.2, 1.8]
  sample_002: [0.15, 1.9]

pruneOutliers:
  mode: auto
  CD3: [1.0, 99.0]
  CD8: [1.0, 99.0]

metaQC:
  mode: auto
  MCS: 200
  reclass_tuple: "0.75, 0.75"

setContrast:
  mode: auto
  CD3: [50, 12000]
  CD8: [30, 8000]

gating:
  mode: auto
  "CD3, sample_001, condition_A, 1": 0.35
  "CD8, sample_001, condition_A, 1": 0.42

clustering:
  mode: auto
  MCS_2d: 200
  silhouette_scores:
    50: 0.32
    100: 0.41
    200: 0.45
    300: 0.43
    500: 0.38
    1000: 0.25
```

### GeoJSON ROI 格式

```json
{
  "type": "FeatureCollection",
  "metadata": {
    "sample": "sample_001",
    "source": "artifact_detector_v3",
    "created_at": "2024-01-15T10:30:00Z"
  },
  "features": [
    {
      "type": "Feature",
      "properties": {
        "channel": "CD3",
        "artifact_type": "tissue_fold",
        "detection_method": "auto"
      },
      "geometry": {
        "type": "Polygon",
        "coordinates": [[[x1, y1], [x2, y2], ..., [x1, y1]]]
      }
    }
  ]
}
```

### Override YAML 格式

```yaml
# override_config.yml
intensityFilter:
  sample_001: [0.6, 7.5]

pruneOutliers:
  CD3: [2.0, 98.0]
  CD8: [0.5, 99.5]

clustering:
  mcs_candidates: [100, 200, 500]

gating:
  "CD3, sample_001, condition_A, 1": 0.40
```

### Checkpoint Parquet 文件格式

检查点文件格式保持不变，确保与现有实现完全兼容：

- 每个模块执行后通过 `save_checkpoint(data, config, module)` 保存
- 使用 `pyarrow.Table.from_pandas(data)` 序列化
- 列结构和数据类型与当前实现一致
- 自动模式和交互模式生成的检查点文件可互换使用


## 正确性属性

*属性（Property）是系统在所有有效执行中都应保持为真的特征或行为——本质上是对系统应做什么的形式化陈述。属性是人类可读规范与机器可验证正确性保证之间的桥梁。*

### 属性 1：GMM/统计阈值有序性

*对于任意*有效的数值分布数据（DNA 强度、细胞面积、周期比率、通道强度），使用 GMM 或百分位方法计算的阈值对 `[lower, upper]` 应满足 `lower < upper`，且两个值都在输入数据的合理范围内。

**验证需求：3.1, 3.2, 3.3, 6.1, 9.1**

### 属性 2：compute 函数返回结构不变量

*对于任意*包含 N 个样本和 M 个通道的有效输入 DataFrame，所有重构模块的 `compute` 函数返回的 `params` 字典应满足：(a) 键集合与输入的样本名称集合或通道名称集合完全匹配，(b) 每个值为包含两个浮点数的列表 `[lower, upper]`，且 `lower < upper`。

**验证需求：3.4, 4.2, 6.2**

### 属性 3：QC Report YAML 往返一致性

*对于任意*有效的模块参数字典，将其写入 QC Report YAML 文件后再读取回来，应产生与原始参数等价的值（浮点数在合理精度内相等，字符串完全相等）。

**验证需求：1.3, 11.2**

### 属性 4：参数覆盖优先级

*对于任意*自动计算的默认参数集合和用户指定的覆盖参数集合，合并后的最终参数应满足：(a) 覆盖参数中存在的键使用覆盖值，(b) 覆盖参数中不存在的键保留默认值，(c) QC Report 中已存在的值优先于重新计算的值。

**验证需求：3.5, 4.3, 11.1**

### 属性 5：pruneOutliers 信号缩放不变量

*对于任意*有效的 DataFrame 和百分位截断参数，`pruneOutliers.apply` 执行后，每个抗体通道在每个样本中的残余信号强度值应全部落在 `[0.0, 1.0]` 范围内。

**验证需求：4.4**

### 属性 6：GeoJSON 掩膜往返一致性

*对于任意*有效的二值掩膜（numpy 数组），将其转换为 GeoJSON 格式后再转换回二值掩膜，应产生与原始掩膜在像素级别等价的结果（允许多边形近似导致的边界像素差异在可接受范围内）。

**验证需求：8.4**

### 属性 7：聚类最优 MCS 选择

*对于任意*候选 MCS 值集合及其对应的轮廓系数映射（至少有一个非噪声聚类结果），选择的最优 MCS 应是产生最高平均轮廓系数的那个值。

**验证需求：7.1, 7.3**

### 属性 8：Checkpoint Parquet 往返一致性

*对于任意*有效的管道 DataFrame，通过 `save_checkpoint` 保存为 Parquet 文件后再通过 `pd.read_parquet` 读取回来，应产生与原始 DataFrame 具有相同列名、相同数据类型和相同数据值的 DataFrame。

**验证需求：2.4, 13.1, 13.2, 13.3**

### 属性 9：HTML 报告自包含性

*对于任意*模块生成的审查报告 HTML 文件，文件中所有 `<img>` 标签的 `src` 属性应使用 `data:image/png;base64,...` 格式，不包含任何外部文件引用或相对路径引用。

**验证需求：10.8**

## 错误处理

### 模块级错误处理

| 场景 | 处理策略 |
|------|----------|
| GMM 拟合失败（数据不足或分布异常） | 记录警告，使用数据的 0.5%/99.5% 百分位作为回退阈值 |
| `artifact_detector_v3` 检测失败 | 记录警告，跳过该样本/通道的伪影检测，保留所有数据点 |
| HDBSCAN 所有数据标记为噪声 | 使用默认 MCS=200，记录警告 |
| 轮廓系数计算失败（聚类数 < 2） | 跳过该 MCS 候选值，继续搜索 |
| 检查点文件损坏或格式不兼容 | 抛出明确异常，提示用户从更早的检查点重新运行 |
| QC Report YAML 解析失败 | 创建新的空 QC Report，记录警告 |
| Override 参数名称无效 | 抛出异常，列出目标模块的有效参数名称 |
| Override 参数值类型错误 | 抛出异常，提示期望的类型 |

### Web UI 错误处理

| 场景 | 处理策略 |
|------|----------|
| OME-TIFF/Zarr 文件不存在 | 返回 HTTP 404，前端显示错误提示 |
| GeoJSON 格式无效 | 返回 HTTP 422，前端显示验证错误 |
| FastAPI 服务器端口被占用 | 自动尝试下一个可用端口，记录实际端口号 |
| 图像文件过大导致内存不足 | 使用 Zarr/dask 延迟加载，仅加载请求的瓦片 |

### 管道级错误处理

| 场景 | 处理策略 |
|------|----------|
| 模块 compute 抛出异常 | 记录错误信息（包含模块名和异常详情），跳过该模块，继续执行后续模块 |
| 模块 apply 抛出异常 | 记录错误信息，不保存检查点，终止管道（apply 失败意味着数据状态不确定） |
| 报告生成失败 | 记录警告，继续管道执行（报告是可选输出） |
| 磁盘空间不足 | 在检查点保存时捕获 IOError，提示用户清理空间 |

## 测试策略

### 双重测试方法

本项目采用**单元测试 + 属性测试**的双重测试策略：

- **单元测试（pytest）**：验证具体示例、边界条件和错误处理
- **属性测试（Hypothesis）**：验证跨所有输入的通用属性

两者互补：单元测试捕获具体 bug，属性测试验证通用正确性。

### 属性测试配置

- **测试库**：[Hypothesis](https://hypothesis.readthedocs.io/)（Python 生态中最成熟的属性测试库）
- **最小迭代次数**：每个属性测试 100 次迭代
- **标签格式**：`Feature: cylinter-auto-mode, Property {number}: {property_text}`
- **每个正确性属性对应一个属性测试**

### 测试分层

#### 属性测试（Hypothesis）

| 属性 | 测试描述 | 生成器策略 |
|------|----------|-----------|
| 属性 1 | GMM 阈值有序性 | 生成随机正态/混合分布数据 |
| 属性 2 | compute 返回结构 | 生成随机样本名/通道名 + 随机数值 DataFrame |
| 属性 3 | QC Report YAML 往返 | 生成随机嵌套字典（字符串键、浮点/整数/字符串值） |
| 属性 4 | 参数覆盖优先级 | 生成随机默认参数 + 随机覆盖参数子集 |
| 属性 5 | pruneOutliers 缩放不变量 | 生成随机 DataFrame + 随机百分位对 |
| 属性 6 | GeoJSON 掩膜往返 | 生成随机二值掩膜（含连通区域） |
| 属性 7 | 聚类最优 MCS 选择 | 生成随机 MCS→score 映射 |
| 属性 8 | Checkpoint Parquet 往返 | 生成随机 DataFrame（混合类型列） |
| 属性 9 | HTML 报告自包含性 | 生成随机 matplotlib 图表集合 |

#### 单元测试（pytest）

| 模块 | 测试重点 |
|------|----------|
| intensityFilter | GMM 在已知分布上的阈值计算、QC Report 优先级 |
| areaFilter | GMM 在已知分布上的阈值计算 |
| cycleCorrelation | GMM 在已知分布上的阈值计算 |
| pruneOutliers | 默认百分位 [1.0, 99.0]、按通道顺序应用、MinMaxScaler 缩放 |
| metaQC | 默认 MCS=200、默认 reclass_tuple=(0.75, 0.75) |
| setContrast | 百分位计算、整数转换 |
| clustering | 候选 MCS 列表、全噪声回退、轮廓系数计算 |
| selectROIs | autoArtifactDetection=False 时保留所有数据 |
| gating | GMM/Otsu 门控计算、布尔向量生成 |
| ReportBuilder | base64 编码、HTML 模板渲染 |
| OverrideLoader | CLI 参数解析、YAML 加载、无效参数名错误 |
| GeoJSON 工具 | 空掩膜处理、多多边形处理 |
| CLI | 新参数解析、无效模块名错误 |
| Pipeline | 模块跳过（compute 失败）、检查点加载 |

#### 集成测试

| 测试场景 | 描述 |
|----------|------|
| 端到端管道运行 | 使用小型测试数据集运行完整管道，验证所有模块完成 |
| 自动→交互模式切换 | 自动模式运行到某模块，验证检查点可被后续模块加载 |
| Web UI 启动和 API | 启动 FastAPI 服务器，验证 API 端点响应 |
| Override 端到端 | 使用 --override 和 --override-file 运行管道，验证参数被正确应用 |
| --rerun 功能 | 创建检查点后使用 --rerun 重新执行，验证从正确位置开始 |
