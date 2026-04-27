# 实施计划：CyLinter 自动化模式与 Web 界面重构

## 概述

本实施计划将 CyLinter 从基于 Napari/Qt 的交互式 GUI 重构为"CLI 自动模式 + 选择性 Web UI"架构。实施顺序为：先构建共享基础设施（ModuleResult、ReportBuilder、OverrideLoader、GeoJSON 工具），再按复杂度从低到高重构 9 个模块，然后更新管道运行器和 CLI，最后添加 Web UI 和集成测试。

## 任务

- [x] 1. 搭建共享基础设施和核心接口
  - [x] 1.1 创建 `ModuleResult` 数据类和模块接口规范
    - 在 `cylinter/utils.py` 中新增 `ModuleResult` dataclass，包含 `params`、`review_data`、`metadata` 字段
    - 移除 `utils.py` 中对 `napari`、`matplotlib.widgets.LassoSelector`、`napari.utils.notifications` 的导入依赖
    - 保留 `compute_gmm`、`artifact_detector_v3`、`sort_qc_report`、`read_markers`、`input_check` 等纯计算/IO 工具函数
    - 重构 `compute_gmm` 函数，使其不再接受 `ax` 参数（绘图逻辑移至报告生成），返回 `(lower_cutoff, upper_cutoff, gmm_model)` 元组
    - _需求：2.1, 2.6_

  - [x] 1.2 创建 `ReportBuilder` HTML 报告生成工具类
    - 新建 `cylinter/report_builder.py`
    - 实现 `ReportBuilder` 类：`__init__(report_dir, module_name)`、`add_section(title, content, figures)`、`add_parameter_table(params)`、`figure_to_base64(fig)`、`build()` 方法
    - HTML 模板使用内联 CSS，所有图像通过 base64 编码嵌入，生成完全独立的单文件报告
    - _需求：10.1, 10.8_

  - [x]* 1.3 为 ReportBuilder 编写单元测试
    - 测试 `figure_to_base64` 正确生成 base64 字符串
    - 测试 `build()` 生成的 HTML 文件中所有 `<img>` 标签使用 `data:image/png;base64,...` 格式
    - 测试空报告和多章节报告的生成
    - _需求：10.8_

  - [x]* 1.4 编写属性测试：HTML 报告自包含性（属性 9）
    - **属性 9：HTML 报告自包含性**
    - **验证：需求 10.8**
    - 使用 Hypothesis 生成随机 matplotlib 图表集合，验证生成的 HTML 中所有 `<img src=...>` 均为 base64 格式

  - [x] 1.5 创建 `OverrideLoader` 参数覆盖加载器
    - 新建 `cylinter/override_loader.py`
    - 实现 `OverrideLoader` 类：`__init__(cli_overrides, override_file)`、`get_module_overrides(module_name)`、`validate(module_name, valid_params)` 方法
    - 支持 CLI `--override module param=value` 格式解析
    - 支持 YAML 文件加载（按模块名和样本名组织的嵌套字典）
    - 无效参数名抛出异常并列出有效参数
    - _需求：11.1, 11.2, 11.3, 11.5_

  - [x]* 1.6 为 OverrideLoader 编写单元测试
    - 测试 CLI 参数解析（单个和多个覆盖）
    - 测试 YAML 文件加载
    - 测试无效参数名报错
    - 测试覆盖参数与默认参数的合并逻辑
    - _需求：11.1, 11.2, 11.5_

  - [x]* 1.7 编写属性测试：参数覆盖优先级（属性 4）
    - **属性 4：参数覆盖优先级**
    - **验证：需求 3.5, 4.3, 11.1**
    - 使用 Hypothesis 生成随机默认参数 + 随机覆盖参数子集，验证合并后覆盖键使用覆盖值、其余键保留默认值

  - [x] 1.8 创建 GeoJSON 导出/导入工具
    - 新建 `cylinter/geojson_utils.py`
    - 实现 `mask_to_geojson(mask, sample_name, channel_name)`：使用 `cv2.findContours` 提取多边形轮廓，转换为 GeoJSON FeatureCollection
    - 实现 `geojson_to_mask(geojson, shape)`：将 GeoJSON 转换回二值掩膜
    - 实现 `save_geojson(features, output_path)` 和 `load_geojson(path)`
    - _需求：8.4_

  - [x]* 1.9 为 GeoJSON 工具编写单元测试
    - 测试空掩膜处理（返回空 FeatureCollection）
    - 测试多多边形掩膜的转换
    - 测试 save/load 往返一致性
    - _需求：8.4_

  - [x]* 1.10 编写属性测试：GeoJSON 掩膜往返一致性（属性 6）
    - **属性 6：GeoJSON 掩膜往返一致性**
    - **验证：需求 8.4**
    - 使用 Hypothesis 生成随机二值掩膜（含连通区域），验证 mask→GeoJSON→mask 往返后像素级差异在可接受范围内

- [x] 2. 检查点 - 确保所有基础设施测试通过
  - 确保所有测试通过，如有问题请向用户确认。

- [x] 3. 重构 setContrast 模块（最简单 — 数据直通）
  - [x] 3.1 将 `setContrast` 重构为 `compute` + `apply` 模式
    - 在 `cylinter/modules/setContrast.py` 中移除所有 Napari/Qt/magicgui 导入和交互代码
    - 实现 `compute(data, qc, config) -> ModuleResult`：对每个抗体通道使用第 1/99 百分位计算对比度范围，返回 `{channel_name: [contrast_min, contrast_max], ...}`
    - 实现 `apply(data, params, qc, config) -> pd.DataFrame`：将对比度参数写入 QC Report，数据本身不变（直通返回）
    - 实现 `generate_report(review_data, params, report_dir, report_builder)`：生成包含参数摘要表格的 HTML 报告
    - 保留顶层 `setContrast(data, self, args)` 入口函数，内部调用 `compute → apply → generate_report`
    - _需求：2.1, 2.2, 2.6, 6.1, 6.2, 6.3, 10.1_

  - [ ]* 3.2 为 setContrast 编写单元测试
    - 测试 `compute` 返回的百分位值正确性（已知数据分布）
    - 测试 `apply` 返回的 DataFrame 与输入完全相同（直通）
    - 测试对比度值为整数类型
    - _需求：6.1, 6.2_

- [x] 4. 重构 intensityFilter 模块（GMM 阈值 + 过滤）
  - [x] 4.1 将 `intensityFilter` 重构为 `compute` + `apply` 模式
    - 移除所有 Napari/Qt/magicgui 导入和交互代码（viewer、slider、callback 等）
    - 实现 `compute(data, qc, config) -> ModuleResult`：对每个样本使用 `compute_gmm` 计算 DNA 强度的上下阈值；若 QC Report 中已存在该样本阈值则优先使用
    - 实现 `apply(data, params, qc, config) -> pd.DataFrame`：使用阈值过滤每个样本数据，移除 DNA 强度超出范围的细胞
    - 实现 `generate_report`：生成包含每个样本直方图、GMM 拟合曲线和阈值线的 HTML 报告
    - 保留顶层 `intensityFilter(data, self, args)` 入口函数
    - _需求：2.1, 2.2, 2.6, 3.1, 3.4, 3.5, 10.1, 10.2_

  - [ ]* 4.2 为 intensityFilter 编写单元测试
    - 测试 GMM 在已知双峰分布上的阈值计算
    - 测试 QC Report 优先级（已有阈值不重新计算）
    - 测试 `apply` 正确过滤超出范围的细胞
    - _需求：3.1, 3.4, 3.5_

  - [x]* 4.3 编写属性测试：GMM 阈值有序性（属性 1）
    - **属性 1：GMM/统计阈值有序性**
    - **验证：需求 3.1, 3.2, 3.3, 6.1, 9.1**
    - 使用 Hypothesis 生成随机正态/混合分布数据，验证 `compute_gmm` 返回的 `[lower, upper]` 满足 `lower < upper`

  - [ ]* 4.4 编写属性测试：compute 函数返回结构不变量（属性 2）
    - **属性 2：compute 函数返回结构不变量**
    - **验证：需求 3.4, 4.2, 6.2**
    - 使用 Hypothesis 生成随机样本名 + 随机数值 DataFrame，验证 `compute` 返回的 `params` 键集合与输入样本名集合匹配，每个值为 `[lower, upper]` 且 `lower < upper`

- [x] 5. 重构 areaFilter 模块（与 intensityFilter 相同模式）
  - [x] 5.1 将 `areaFilter` 重构为 `compute` + `apply` 模式
    - 移除所有 Napari/Qt/magicgui 导入和交互代码
    - 实现 `compute`：对每个样本使用 GMM 计算细胞面积的上下阈值
    - 实现 `apply`：使用阈值过滤每个样本数据
    - 实现 `generate_report`：生成包含直方图、GMM 曲线和阈值线的 HTML 报告
    - _需求：2.1, 2.2, 2.6, 3.2, 3.4, 3.5, 10.1, 10.2_

  - [ ]* 5.2 为 areaFilter 编写单元测试
    - 测试 GMM 阈值计算和数据过滤逻辑
    - _需求：3.2, 3.4_

- [x] 6. 重构 cycleCorrelation 模块（与 intensityFilter 相同模式 + 比率计算）
  - [x] 6.1 将 `cycleCorrelation` 重构为 `compute` + `apply` 模式
    - 移除所有 Napari/Qt/magicgui 导入和交互代码
    - 实现 `compute`：对每个样本计算 DNA 周期比率，使用 GMM 计算上下阈值
    - 实现 `apply`：使用阈值过滤每个样本数据
    - 实现 `generate_report`：生成包含直方图、GMM 曲线和阈值线的 HTML 报告
    - _需求：2.1, 2.2, 2.6, 3.3, 3.4, 3.5, 10.1, 10.2_

  - [ ]* 6.2 为 cycleCorrelation 编写单元测试
    - 测试 DNA 周期比率计算和 GMM 阈值
    - _需求：3.3, 3.4_

- [x] 7. 重构 pruneOutliers 模块（固定百分位 + 顺序通道处理）
  - [x] 7.1 将 `pruneOutliers` 重构为 `compute` + `apply` 模式
    - 移除所有 Napari/Qt/magicgui 导入和交互代码
    - 实现 `compute`：对每个抗体通道使用固定百分位截断 `[1.0, 99.0]`，支持通过 Override_Config 自定义
    - 实现 `apply`：按通道顺序依次应用百分位截断，每个通道截断后使用 MinMaxScaler 重新缩放残余信号至 `[0, 1]`
    - 实现 `generate_report`：生成包含每个通道/样本的信号强度分布直方图（标注截断线）、截断前后细胞数量和比例、信号强度 vs 面积散点图的 HTML 报告
    - _需求：2.1, 2.2, 2.6, 4.1, 4.2, 4.3, 4.4, 10.1, 10.3_

  - [ ]* 7.2 为 pruneOutliers 编写单元测试
    - 测试默认百分位 `[1.0, 99.0]` 的应用
    - 测试按通道顺序依次截断和缩放
    - 测试 Override 自定义百分位值
    - _需求：4.1, 4.2, 4.3, 4.4_

  - [x]* 7.3 编写属性测试：pruneOutliers 信号缩放不变量（属性 5）
    - **属性 5：pruneOutliers 信号缩放不变量**
    - **验证：需求 4.4**
    - 使用 Hypothesis 生成随机 DataFrame + 随机百分位对，验证 `apply` 后每个通道在每个样本中的信号值全部落在 `[0.0, 1.0]` 范围内

- [x] 8. 检查点 - 确保简单模块重构测试通过
  - 确保所有测试通过，如有问题请向用户确认。

- [x] 9. 重构 metaQC 模块（UMAP/HDBSCAN + 分块处理）
  - [x] 9.1 将 `metaQC` 重构为 `compute` + `apply` 模式
    - 移除所有 Napari/Qt/magicgui 导入和交互代码
    - 实现 `compute`：使用默认 `MCS=200` 和 `reclass_tuple=(0.75, 0.75)` 对所有数据块执行 UMAP 嵌入、HDBSCAN 聚类和 clean/noisy 重分类
    - 实现 `apply`：根据重分类结果标记 clean/noisy 细胞，过滤 noisy 细胞
    - 实现 `generate_report`：生成包含 UMAP 嵌入图（按聚类、QC 状态和重分类状态着色）的 HTML 报告
    - 将最终 MCS 和重分类阈值写入 QC Report
    - _需求：2.1, 2.2, 2.6, 5.1, 5.2, 5.3, 5.4, 10.1, 10.4_

  - [ ]* 9.2 为 metaQC 编写单元测试
    - 测试默认 MCS=200 和 reclass_tuple=(0.75, 0.75) 的使用
    - 测试分块处理逻辑
    - 测试 QC Report 写入
    - _需求：5.1, 5.2, 5.4_

- [x] 10. 重构 clustering 模块（MCS 搜索 + 轮廓系数）
  - [x] 10.1 将 `clustering` 重构为 `compute` + `apply` 模式
    - 移除所有 Napari/Qt/magicgui 导入和交互代码
    - 实现 `compute`：在候选 MCS 值 `[50, 100, 200, 300, 500, 1000]` 上执行 HDBSCAN 聚类，使用 Silhouette Score 选择最优 MCS；支持通过 Override 自定义候选范围
    - 实现全噪声回退逻辑：所有候选 MCS 均产生全噪声结果时使用默认 MCS=200 并记录警告
    - 实现 `apply`：使用最优 MCS 执行最终聚类，将聚类标签添加到数据中
    - 实现 `generate_report`：生成包含 UMAP 嵌入图（按聚类着色）和轮廓系数图的 HTML 报告
    - _需求：2.1, 2.2, 2.6, 7.1, 7.2, 7.3, 7.4, 10.1, 10.5_

  - [ ]* 10.2 为 clustering 编写单元测试
    - 测试候选 MCS 列表搜索
    - 测试全噪声回退到默认 MCS=200
    - 测试轮廓系数计算和最优选择
    - _需求：7.1, 7.2, 7.3, 7.4_

  - [x]* 10.3 编写属性测试：聚类最优 MCS 选择（属性 7）
    - **属性 7：聚类最优 MCS 选择**
    - **验证：需求 7.1, 7.3**
    - 使用 Hypothesis 生成随机 MCS→score 映射（至少一个非噪声结果），验证选择的 MCS 是产生最高平均轮廓系数的值

- [x] 11. 重构 selectROIs 模块（伪影检测 + GeoJSON 导出）
  - [x] 11.1 将 `selectROIs` 重构为 `compute` + `apply` 模式
    - 移除所有 Napari/Qt/magicgui 导入和交互代码
    - 实现 `compute`：当 `autoArtifactDetection=True` 时使用 `artifact_detector_v3` 对每个样本/通道自动检测伪影并生成 ROI 掩膜；当 `autoArtifactDetection=False` 时选择所有数据点
    - 将检测到的 ROI 多边形通过 `geojson_utils.mask_to_geojson` 导出为 GeoJSON 文件（每个样本一个文件）
    - 实现 `apply`：根据 ROI 多边形过滤位于伪影区域内的细胞
    - 实现 `generate_report`：生成包含每个样本每个通道缩略图（叠加伪影掩膜和 ROI 多边形）的 HTML 报告
    - _需求：2.1, 2.2, 2.6, 8.1, 8.2, 8.3, 8.4, 10.1, 10.6_

  - [ ]* 11.2 为 selectROIs 编写单元测试
    - 测试 `autoArtifactDetection=False` 时保留所有数据
    - 测试 GeoJSON 文件正确生成
    - 测试 `apply` 正确过滤伪影区域内的细胞
    - _需求：8.1, 8.2, 8.4_

- [x] 12. 重构 gating 模块（GMM 门控 + 布尔向量 + 细胞分类）
  - [x] 12.1 将 `gating` 重构为 `compute` + `apply` 模式
    - 移除所有 Napari/Qt/magicgui 导入和交互代码
    - 实现 `compute`：对每个标记/样本组合使用 GMM 或 Otsu 方法计算默认门控阈值
    - 实现 `apply`：使用门控阈值减去信号、二值化，计算布尔向量和细胞分类
    - 实现 `generate_report`：生成包含每个标记/样本组合的散点图和门控线的 HTML 报告
    - _需求：2.1, 2.2, 2.6, 9.1, 9.2, 10.1, 10.7_

  - [ ]* 12.2 为 gating 编写单元测试
    - 测试 GMM/Otsu 门控阈值计算
    - 测试布尔向量生成和细胞分类逻辑
    - _需求：9.1, 9.2_

- [x] 13. 检查点 - 确保所有模块重构测试通过
  - 确保所有测试通过，如有问题请向用户确认。

- [x] 14. 更新管道运行器和 QC Report 机制
  - [x] 14.1 重构 `pipeline.py` 管道运行器
    - 修改 `run_pipeline` 函数签名，新增 `overrides`（OverrideLoader 实例）和 `report_dir` 参数
    - 对重构模块实现 `compute → merge_overrides → apply → generate_report` 调用流程
    - 对直通模块（aggregateData、logTransform、PCA、clustermap、frequencyStats、curateThumbnails）保持原有调用方式
    - 实现模块级错误处理：`compute` 异常时记录错误并跳过该模块继续执行；`apply` 异常时终止管道
    - 报告生成失败时记录警告但继续管道执行
    - 在 QC Report 中记录每个模块的运行模式（`mode: auto`）
    - _需求：1.1, 1.2, 1.3, 1.4, 1.5, 1.6, 13.4_

  - [x] 14.2 更新 `components.py` 移除 GUI 依赖
    - 移除 `components.py` 中对 `matplotlib.pyplot`、`seaborn` 的全局初始化代码（颜色映射设置）
    - 保留 `QC` 类和 `pipeline_modules` 注册机制
    - 确保模块注册顺序不变
    - _需求：1.6, 2.6_

  - [x]* 14.3 编写属性测试：QC Report YAML 往返一致性（属性 3）
    - **属性 3：QC Report YAML 往返一致性**
    - **验证：需求 1.3, 11.2**
    - 使用 Hypothesis 生成随机嵌套字典（字符串键、浮点/整数/字符串值），验证写入 YAML 后读取回来与原始值等价

  - [x]* 14.4 编写属性测试：Checkpoint Parquet 往返一致性（属性 8）
    - **属性 8：Checkpoint Parquet 往返一致性**
    - **验证：需求 2.4, 13.1, 13.2, 13.3**
    - 使用 Hypothesis 生成随机 DataFrame（混合类型列），验证 `save_checkpoint` → `pd.read_parquet` 往返后列名、数据类型和数据值一致

  - [ ]* 14.5 为管道运行器编写单元测试
    - 测试模块跳过逻辑（compute 失败时跳过并继续）
    - 测试检查点加载和保存
    - 测试 QC Report 运行模式记录
    - _需求：1.5, 13.1, 13.2, 13.3, 13.4_

- [x] 15. 扩展 CLI 接口
  - [x] 15.1 扩展 `cylinter.py` CLI 参数
    - 新增 `--web-review <module_name>` 参数（支持 `selectROIs` 和 `gating`）
    - 新增 `--override <module_name> <param>=<value>` 参数（支持多次指定）
    - 新增 `--override-file <path>` 参数
    - 新增 `--rerun <module_name>` 参数（从该模块的前一个检查点重新执行）
    - 新增 `--report-dir <path>` 参数（默认 `<outDir>/reports/`）
    - 保留已有的 `--module` 参数
    - 将 OverrideLoader 实例传递给 `run_pipeline`
    - 默认以自动模式运行管道，无需额外标志
    - _需求：12.1, 12.2, 12.3, 12.4, 12.5, 12.6, 12.7_

  - [x]* 15.2 为 CLI 编写单元测试
    - 测试新参数解析（--web-review、--override、--override-file、--rerun、--report-dir）
    - 测试无效模块名错误提示
    - 测试 --rerun 从正确检查点开始
    - _需求：12.1, 12.2, 12.3, 12.4, 12.5, 12.6, 12.7_

- [x] 16. 检查点 - 确保管道和 CLI 测试通过
  - 确保所有测试通过，如有问题请向用户确认。

- [x] 17. 实现 Web UI 层（FastAPI + Viv/deck.gl）
  - [x] 17.1 搭建 FastAPI 应用框架
    - 新建 `cylinter/web/` 目录结构：`__init__.py`、`app.py`、`routes/`、`static/`
    - 在 `app.py` 中创建 FastAPI 应用，挂载静态文件服务
    - 实现端口自动检测（被占用时尝试下一个可用端口）
    - _需求：8.5, 9.3_

  - [x] 17.2 实现 selectROIs Web 审查路由
    - 新建 `cylinter/web/routes/selectROIs.py`
    - 实现 API 端点：`GET /api/selectROIs/samples`（列出样本）、`GET /api/selectROIs/image/{sample}/{channel}`（图像元数据）、`GET /api/selectROIs/geojson/{sample}`（获取 GeoJSON）、`POST /api/selectROIs/geojson/{sample}`（保存 GeoJSON）、`POST /api/selectROIs/apply`（触发 apply 重新过滤）
    - 通过 HTTP Range Requests 支持 OME-TIFF/Zarr 按需加载
    - 保存时同时更新 GeoJSON 文件和 QC Report
    - _需求：8.5, 8.6, 8.7, 8.8_

  - [x] 17.3 实现 selectROIs 前端页面
    - 新建 `cylinter/web/static/index.html` 和 `cylinter/web/static/selectROIs.js`
    - 使用 Viv 库渲染 OME-TIFF/Zarr 多通道图像
    - 使用 deck.gl `EditableGeoJsonLayer` 实现多边形 ROI 查看、绘制、编辑和删除
    - 支持多通道切换和对比度调整
    - 提供"确认"按钮触发 apply
    - _需求：8.5, 8.6, 8.7, 8.8_

  - [x] 17.4 实现 gating Web 审查路由
    - 新建 `cylinter/web/routes/gating.py`
    - 实现 API 端点：`GET /api/gating/markers`（列出标记）、`GET /api/gating/scatter/{marker}/{sample}`（散点数据）、`POST /api/gating/threshold`（更新阈值）、`POST /api/gating/apply`（触发 apply 重新计算）
    - 保存时更新 QC Report 并触发 apply
    - _需求：9.3, 9.4, 9.5_

  - [x] 17.5 实现 gating 前端页面
    - 新建 `cylinter/web/static/gating.js`
    - 为每个标记/样本组合显示信号强度 vs 细胞面积的散点图
    - 提供滑块调整门控阈值，实时更新门控线显示
    - 提供"确认所有"按钮触发 apply
    - _需求：9.3, 9.4, 9.5_

  - [ ]* 17.6 为 Web UI API 编写单元测试
    - 使用 FastAPI TestClient 测试所有 API 端点的响应状态码和数据格式
    - 测试 GeoJSON 保存和加载
    - 测试门控阈值更新
    - _需求：8.5, 8.7, 9.3, 9.5_

- [ ] 18. 集成测试和最终验证
  - [ ]* 18.1 编写端到端管道集成测试
    - 使用小型测试数据集运行完整管道（自动模式），验证所有模块完成且生成检查点和报告
    - _需求：1.1, 1.2, 1.3, 1.4_

  - [ ]* 18.2 编写 Override 端到端测试
    - 使用 `--override` 和 `--override-file` 运行管道，验证参数被正确应用到目标模块
    - _需求：11.1, 11.2, 11.3, 11.4_

  - [ ]* 18.3 编写 --rerun 功能测试
    - 创建检查点后使用 `--rerun` 重新执行指定模块，验证从正确位置开始
    - _需求：11.4, 12.5_

  - [ ]* 18.4 编写检查点兼容性测试
    - 验证自动模式生成的 Checkpoint Parquet 文件列结构和数据类型与现有格式一致
    - _需求：13.1, 13.2, 13.3_

- [x] 19. 最终检查点 - 确保所有测试通过
  - 确保所有测试通过，如有问题请向用户确认。

## 备注

- 标记 `*` 的任务为可选任务，可跳过以加速 MVP 开发
- 每个任务引用了具体的需求编号以确保可追溯性
- 检查点任务确保增量验证
- 属性测试验证通用正确性属性（使用 Hypothesis 库）
- 单元测试验证具体示例和边界条件（使用 pytest）
- 模块重构顺序按复杂度从低到高排列：setContrast → intensityFilter → areaFilter → cycleCorrelation → pruneOutliers → metaQC → clustering → selectROIs → gating
