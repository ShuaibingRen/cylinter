# 需求文档：CyLinter 自动化模式与 Web 界面重构

## 简介

CyLinter 是一款用于多重免疫荧光显微镜图像的交互式质量控制软件，包含 15 个顺序执行的管道模块。当前实现存在两个核心痛点：(1) 基于 Napari/Qt 的 GUI 依赖显示服务器（X11/VNC），在无头 Linux 服务器上不可用；(2) 每个交互模块都会阻塞管道等待用户输入，即使统计/ML 默认值已经足够。本需求文档定义了"CLI 自动模式 + 选择性 Web UI"方案的功能需求，使管道能在无头服务器上全自动运行，并在需要人工判断的模块提供轻量级 Web 审查界面。

## 术语表

- **Pipeline（管道）**: CyLinter 中 15 个顺序执行的数据处理模块的集合
- **Module（模块）**: 管道中的单个处理步骤，如 `intensityFilter`、`selectROIs` 等
- **Auto_Mode（自动模式）**: 管道的默认运行模式，在无 GUI 环境下使用统计/ML 默认参数全自动执行，需要人工交互时通过 Web_UI 提供
- **QC_Report（QC 报告）**: 存储在 `cylinter_report.yml` 中的 YAML 文件，记录每个模块的参数和阈值
- **Checkpoint（检查点）**: 每个模块执行后保存的 Parquet 文件，用于断点续跑
- **GMM（高斯混合模型）**: 用于自动计算 intensityFilter、areaFilter、cycleCorrelation 阈值的统计方法
- **Review_Report（审查报告）**: 每个模块执行后生成的静态 HTML 文件，包含可视化和自动选择的参数
- **Web_UI（Web 界面）**: 基于 FastAPI 后端 + Viv/deck.gl 前端的浏览器交互界面，用于 selectROIs 和 gating 模块。前端使用 [Viv](https://github.com/hms-dbmi/viv)（哈佛医学院 DBMI 开发）直接在浏览器中渲染 OME-TIFF/Zarr 多通道图像，使用 deck.gl EditableGeoJsonLayer 实现多边形 ROI 绘制和编辑。后端负责文件路径管理、QC Report 读写和 `apply` 函数调用
- **Viv**: 基于 WebGL/deck.gl 的 JavaScript 库，支持在浏览器中直接渲染金字塔式 OME-TIFF 和 OME-NGFF (Zarr) 多通道图像，通过 HTTP Range Requests 按需加载瓦片，无需后端瓦片服务器预处理
- **Override_Config（覆盖配置）**: 用户通过 CLI 参数或 YAML 文件指定的参数覆盖，用于调整自动选择的默认值
- **MCS（最小聚类大小）**: HDBSCAN 聚类算法的 `min_cluster_size` 参数
- **IQR（四分位距）**: 用于 pruneOutliers 自动百分位截断的统计方法
- **MAD（中位绝对偏差）**: 用于 pruneOutliers 自动百分位截断的替代统计方法
- **Silhouette_Score（轮廓系数）**: 用于自动搜索最优 `min_cluster_size` 的聚类质量指标
- **Module_Refactor（模块重构）**: 将交互模块拆分为 `compute`（纯计算）+ `get_state`（返回审查数据）+ `apply`（接受用户决策）三个函数的架构模式

## 需求

### 需求 1：管道运行模式

**用户故事：** 作为一名在无头 Linux 服务器上工作的生物信息学家，我希望管道能在无 GUI 环境下全自动运行，以便在批处理作业中完成质量控制。

#### 验收标准

1. WHEN 用户启动管道时，THE Pipeline SHALL 在不启动任何 Napari 窗口或 Qt 组件的情况下完成全部 15 个模块的执行
2. THE Pipeline SHALL 对每个模块使用统计或 ML 方法计算的默认参数自动执行
3. THE Pipeline SHALL 将所有自动选择的参数写入 QC_Report
4. THE Pipeline SHALL 为每个已执行的模块生成一份 Review_Report
5. IF 自动模式下某个模块的默认参数计算失败，THEN THE Pipeline SHALL 记录错误信息并跳过该模块，继续执行后续模块
6. THE Pipeline SHALL 移除对 Napari/Qt GUI 的依赖，自动模式为默认运行模式，需要人工交互时通过 Web_UI 提供

### 需求 2：模块架构重构

**用户故事：** 作为一名开发者，我希望交互模块被拆分为计算、状态获取和应用三个独立函数，以便自动模式和交互模式能共享核心计算逻辑。

#### 验收标准

1. THE Module_Refactor SHALL 将每个交互模块拆分为两个函数：`compute`（执行纯计算并返回默认参数）和 `apply`（接受最终参数并过滤数据），以及一个可选的 `get_review_data`（返回用于生成 HTML 审查报告的数据）
2. WHEN 模块运行时，THE Module_Refactor SHALL 依次调用 `compute` 和 `apply`，自动完成处理
3. WHEN 用户通过 Web_UI 审查并修改参数后，THE Module_Refactor SHALL 使用修改后的参数重新调用 `apply`
4. THE Module_Refactor SHALL 确保重构后的模块产生与当前实现相同的 Checkpoint 文件格式
5. THE Module_Refactor SHALL 对以下模块执行重构：intensityFilter、areaFilter、cycleCorrelation、pruneOutliers、metaQC、setContrast、clustering、selectROIs、gating
6. THE Module_Refactor SHALL 移除所有模块中对 Napari、Qt、magicgui 的直接依赖

### 需求 3：GMM 自动阈值模块（intensityFilter、areaFilter、cycleCorrelation）

**用户故事：** 作为一名研究人员，我希望 intensityFilter、areaFilter 和 cycleCorrelation 模块能使用 GMM 自动计算阈值，以便在无人值守的情况下完成数据过滤。

#### 验收标准

1. WHEN intensityFilter 以自动模式运行时，THE intensityFilter SHALL 对每个样本使用 GMM 计算 DNA 强度的上下阈值，并使用这些阈值过滤数据
2. WHEN areaFilter 以自动模式运行时，THE areaFilter SHALL 对每个样本使用 GMM 计算细胞面积的上下阈值，并使用这些阈值过滤数据
3. WHEN cycleCorrelation 以自动模式运行时，THE cycleCorrelation SHALL 对每个样本使用 GMM 计算 DNA 周期比率的上下阈值，并使用这些阈值过滤数据
4. THE intensityFilter、areaFilter 和 cycleCorrelation 的 `compute` 函数 SHALL 返回一个字典，键为样本名称，值为 `[lowerCutoff, upperCutoff]` 浮点数对
5. WHEN QC_Report 中已存在某样本的阈值时，THE 模块 SHALL 优先使用 QC_Report 中的值而非重新计算

### 需求 4：pruneOutliers 自动百分位截断

**用户故事：** 作为一名研究人员，我希望 pruneOutliers 模块能使用统计方法自动确定每个标记通道的百分位截断值，以便无需手动调整滑块。

#### 验收标准

1. WHEN pruneOutliers 运行时，THE pruneOutliers SHALL 对每个抗体通道使用固定百分位截断，默认值为 `[1.0, 99.0]`（即移除每个样本中信号强度最低 1% 和最高 1% 的细胞）
2. THE pruneOutliers 的 `compute` 函数 SHALL 返回一个字典，键为通道名称，值为 `[lower_percentile, upper_percentile]` 浮点数对
3. THE pruneOutliers SHALL 支持通过 Override_Config 为每个通道指定自定义百分位截断值，以适应信号稀疏或分布偏斜的标记通道
4. THE pruneOutliers SHALL 按通道顺序依次应用截断，每个通道截断后重新缩放残余信号强度至 [0, 1]，与当前交互模式的行为一致

### 需求 5：metaQC 自动重分类

**用户故事：** 作为一名研究人员，我希望 metaQC 模块能使用默认参数自动完成 UMAP/HDBSCAN 聚类和 clean/noisy 重分类，以便无需手动调整 MCS 和重分类阈值。

#### 验收标准

1. WHEN metaQC 以自动模式运行时，THE metaQC SHALL 使用 QC 类中定义的 `default_mcs`（默认值 200）作为 HDBSCAN 的 `min_cluster_size`
2. WHEN metaQC 以自动模式运行时，THE metaQC SHALL 使用 QC 类中定义的 `default_reclass_tuple`（默认值 `0.75, 0.75`）作为 clean 和 noisy 的重分类阈值
3. THE metaQC SHALL 对所有数据块（chunk）自动执行嵌入、聚类和重分类，无需用户交互
4. THE metaQC SHALL 将最终的 MCS 和重分类阈值写入 QC_Report

### 需求 6：setContrast 自动对比度

**用户故事：** 作为一名研究人员，我希望 setContrast 模块能使用百分位方法自动计算每个通道的对比度范围，以便无需在 Napari 中手动调整。

#### 验收标准

1. WHEN setContrast 以自动模式运行时，THE setContrast SHALL 对每个抗体通道使用第 1 百分位和第 99 百分位计算对比度下限和上限
2. THE setContrast 的 `compute` 函数 SHALL 返回一个字典，键为通道名称，值为 `[contrast_min, contrast_max]` 整数对
3. THE setContrast SHALL 将自动计算的对比度值写入 QC_Report 的 `setContrast` 部分

### 需求 7：clustering 自动聚类

**用户故事：** 作为一名研究人员，我希望 clustering 模块能自动搜索最优的 `min_cluster_size` 参数，以便无需手动尝试不同的 MCS 值。

#### 验收标准

1. WHEN clustering 以自动模式运行时，THE clustering SHALL 在一组候选 MCS 值上执行 HDBSCAN 聚类，并使用 Silhouette_Score 选择最优 MCS
2. THE clustering SHALL 搜索的候选 MCS 范围为 [50, 100, 200, 300, 500, 1000]，或用户通过 Override_Config 指定的自定义范围
3. THE clustering SHALL 选择产生最高平均 Silhouette_Score 的 MCS 值，并将该值写入 QC_Report
4. IF 所有候选 MCS 值产生的聚类结果中所有数据点均被标记为噪声（cluster = -1），THEN THE clustering SHALL 使用默认 MCS 值 200 并记录警告

### 需求 8：selectROIs 自动模式与 Web 审查界面

**用户故事：** 作为一名研究人员，我希望 selectROIs 模块能自动检测组织伪影，并通过浏览器界面审查和修正检测结果，以便在无头服务器上完成 ROI 选择。

#### 验收标准

1. WHEN selectROIs 运行且 `autoArtifactDetection` 为 True 时，THE selectROIs SHALL 使用经典形态学方法（`artifact_detector_v3`）对每个抗体通道自动检测伪影区域并生成 ROI 掩膜。
2. WHEN selectROIs 运行且 `autoArtifactDetection` 为 False 时，THE selectROIs SHALL 选择所有数据点（不排除任何 ROI）
3. THE selectROIs SHALL 生成一份 Review_Report，包含每个样本的每个抗体通道缩略图，并在检测到伪影的通道上叠加显示伪影掩膜（mask），以便用户判断自动检测结果是否合理
4. THE selectROIs SHALL 将自动检测的 ROI 多边形导出为 GeoJSON 格式文件（每个样本一个文件），存储在输出目录中，以便 Web_UI 直接加载和编辑，同时兼容 QuPath、FIJI 等第三方工具
5. WHEN 用户通过 CLI 指定 `--web-review selectROIs` 时，THE Web_UI SHALL 启动一个 FastAPI 服务器，前端使用 Viv 库直接在浏览器中渲染 OME-TIFF/Zarr 多通道图像，并加载对应的 GeoJSON 文件通过 deck.gl EditableGeoJsonLayer 提供多边形 ROI 查看、绘制和编辑功能
6. THE Web_UI SHALL 允许用户在浏览器中绘制、编辑和删除多边形 ROI，支持多通道切换和对比度调整
7. WHEN 用户在 Web_UI 中确认 ROI 选择后，THE Web_UI SHALL 将更新的 ROI 数据同时写入 GeoJSON 文件和 QC_Report，并触发 `apply` 函数重新过滤数据
8. THE Web_UI SHALL 通过 HTTP Range Requests 从 OME-TIFF/Zarr 文件按需加载图像瓦片，无需后端预处理或瓦片缓存

### 需求 9：gating Web 审查界面

**用户故事：** 作为一名研究人员，我希望 gating 模块能通过浏览器界面设置每个标记/样本组合的门控阈值，以便在无头服务器上完成表型分类。

#### 验收标准

1. WHEN gating 以自动模式运行时，THE gating SHALL 对每个标记/样本组合使用 GMM 或 Otsu 方法计算默认门控阈值
2. THE gating SHALL 生成一份 Review_Report，包含每个标记/样本组合的散点图和自动选择的门控线
3. WHEN 用户通过 CLI 指定 `--web-review gating` 时，THE Web_UI SHALL 启动一个 FastAPI 服务器，提供交互式门控阈值调整界面
4. THE Web_UI SHALL 为每个标记/样本组合显示信号强度 vs 细胞面积的散点图，并允许用户通过拖动滑块调整门控阈值
5. WHEN 用户在 Web_UI 中确认所有门控阈值后，THE Web_UI SHALL 将更新的阈值写入 QC_Report 并触发 `apply` 函数重新计算布尔向量和细胞分类

### 需求 10：静态 HTML 审查报告

**用户故事：** 作为一名研究人员，我希望每个模块执行后都能生成一份静态 HTML 审查报告，以便在浏览器中查看自动选择的参数和可视化结果。

#### 验收标准

1. WHEN 任何模块以自动模式完成执行后，THE Review_Report SHALL 生成一个独立的 HTML 文件，包含该模块的所有可视化图表和参数摘要
2. THE Review_Report SHALL 对 intensityFilter、areaFilter、cycleCorrelation 模块包含每个样本的直方图、GMM 拟合曲线和选定的阈值线
3. THE Review_Report SHALL 对 pruneOutliers 模块包含每个通道/样本的信号强度分布直方图（标注上下百分位截断线）、截断前后的细胞保留/移除数量和比例，以及信号强度 vs 面积散点图作为补充参考
4. THE Review_Report SHALL 对 metaQC 模块包含 UMAP 嵌入图（按聚类、QC 状态和重分类状态着色）
5. THE Review_Report SHALL 对 clustering 模块包含 UMAP 嵌入图（按聚类着色）和轮廓系数图
6. THE Review_Report SHALL 对 selectROIs 模块包含每个样本的每个抗体通道缩略图，并在检测到伪影的通道上叠加显示伪影掩膜和 ROI 多边形
7. THE Review_Report SHALL 对 gating 模块包含每个标记/样本组合的散点图和门控线
8. THE Review_Report SHALL 在 HTML 文件中嵌入所有图像（使用 base64 编码），使其成为完全独立的文件

### 需求 11：参数覆盖机制

**用户故事：** 作为一名研究人员，我希望能通过 CLI 参数或 YAML 配置文件覆盖自动选择的默认参数，以便在审查报告后微调特定模块的行为。

#### 验收标准

1. WHEN 用户通过 CLI 指定 `--override <module_name> <param_name>=<value>` 时，THE Pipeline SHALL 使用指定的值替代自动计算的默认值
2. WHEN 用户通过 CLI 指定 `--override-file <path_to_yaml>` 时，THE Pipeline SHALL 从 YAML 文件中读取覆盖参数
3. THE Override_Config YAML 文件 SHALL 支持按模块名和样本名指定参数覆盖
4. WHEN 用户指定 `--rerun <module_name>` 时，THE Pipeline SHALL 从该模块的前一个检查点重新开始执行，使用覆盖的参数
5. IF 用户指定的覆盖参数名称不存在于目标模块中，THEN THE Pipeline SHALL 报告错误并列出该模块的有效参数名称

### 需求 12：CLI 接口扩展

**用户故事：** 作为一名研究人员，我希望 CyLinter 的 CLI 接口支持自动模式、Web 审查和参数覆盖等新功能，以便通过命令行完成所有操作。

#### 验收标准

1. THE CLI SHALL 默认以自动模式运行管道，无需指定额外标志
2. THE CLI SHALL 支持 `--web-review <module_name>` 参数以启动指定模块的 Web 审查界面
3. THE CLI SHALL 支持 `--override <module_name> <param>=<value>` 参数以覆盖特定模块的参数
4. THE CLI SHALL 支持 `--override-file <path>` 参数以从 YAML 文件加载覆盖参数
5. THE CLI SHALL 支持 `--rerun <module_name>` 参数以从指定模块重新执行管道
6. THE CLI SHALL 支持 `--report-dir <path>` 参数以指定 Review_Report 的输出目录（默认为 `<outDir>/reports/`）
7. WHEN 用户指定 `--module` 时，THE CLI SHALL 从指定模块开始执行管道

### 需求 13：检查点与数据兼容性

**用户故事：** 作为一名研究人员，我希望自动模式生成的检查点文件与交互模式完全兼容，以便在两种模式之间自由切换。

#### 验收标准

1. THE Pipeline SHALL 确保自动模式生成的 Checkpoint Parquet 文件与交互模式生成的文件具有相同的列结构和数据类型
2. WHEN 用户先以自动模式运行管道到某个模块，然后以交互模式从下一个模块继续时，THE Pipeline SHALL 正确加载自动模式的检查点并继续执行
3. WHEN 用户先以交互模式运行管道到某个模块，然后以自动模式从下一个模块继续时，THE Pipeline SHALL 正确加载交互模式的检查点并继续执行
4. THE QC_Report SHALL 记录每个模块的运行模式（auto 或 interactive），以便用户追溯参数来源
