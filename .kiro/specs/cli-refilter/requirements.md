# Requirements Document

## Introduction

为 CyLinter 添加 `--refilter` CLI 命令，支持在完整 QC 流程跑完后，快速对任意 parquet 表格重新应用单个或多个过滤模块的 `apply` 函数，而无需重跑整个串行流程。该功能利用已有的重构模块（REFACTORED_MODULES）中独立的 `apply` 函数，结合 GeoJSON 文件和 QC Report 中保存的参数，直接对用户指定的输入表格执行过滤，并将结果保存到用户指定的独立输出文件中。

## Glossary

- **Refilter_Engine**: `--refilter` 命令的核心执行引擎，负责加载参数、调用模块 `apply` 函数、保存输出
- **CLI_Parser**: CyLinter 的命令行参数解析器（`cylinter.py` 中的 `argparse` 配置）
- **Apply_Function**: 重构模块中独立的 `apply(data, params, self, config)` 函数，可脱离 `compute` 独立执行过滤
- **QC_Report**: 保存在 `outDir/cylinter_report.yml` 中的质控报告文件，记录各模块的运行参数
- **GeoJSON_Store**: 保存在 `outDir/geojson/` 目录中的 GeoJSON ROI 文件集合
- **Checkpoint**: 保存在 `outDir/checkpoints/` 目录中的 parquet 中间结果文件
- **Config**: CyLinter 配置对象，从 `config.yml` 加载，包含 `inDir`、`outDir` 等路径和模块参数
- **QC_Instance**: `components.QC` 类的实例，封装了所有模块参数，作为 `self` 参数传递给 `apply` 函数
- **REFACTORED_MODULES**: 已重构的模块集合（selectROIs, intensityFilter, areaFilter, cycleCorrelation, pruneOutliers, metaQC, gating, setContrast, clustering），内部实现了 compute → apply → generate_report 流程
- **Module_Name**: 模块的字符串标识符，与 `components.pipeline_module_names` 中的名称一致

## Requirements

### Requirement 1: CLI 参数注册

**User Story:** 作为 CyLinter 用户，我想通过 `--refilter` 命令行参数指定要重新应用的模块，以便快速重新过滤数据而不重跑整个流程。

#### Acceptance Criteria

1. THE CLI_Parser SHALL 注册 `--refilter` 参数，接受逗号分隔的模块名称字符串
2. THE CLI_Parser SHALL 注册 `--input-parquet`（别名 `--inpar`）参数，接受输入 parquet 文件的路径
3. THE CLI_Parser SHALL 注册 `--output-parquet`（别名 `--outpar`）参数，接受输出 parquet 文件的路径
4. WHEN `--refilter` 被指定时，THE CLI_Parser SHALL 要求同时提供 `--input-parquet` 和 `--output-parquet` 参数
5. WHEN `--refilter` 与 `--module`、`--web-review` 或 `--rerun` 同时指定时，THE CLI_Parser SHALL 报告互斥错误并退出

### Requirement 2: 输入验证

**User Story:** 作为 CyLinter 用户，我想在执行前得到清晰的错误提示，以便快速修正无效的输入。

#### Acceptance Criteria

1. WHEN `--refilter` 指定的模块名称不在 REFACTORED_MODULES 集合中时，THE Refilter_Engine SHALL 输出错误信息，列出该模块名称和所有合法的模块名称，并以非零退出码退出
2. WHEN `--refilter` 指定了多个模块名称时，THE Refilter_Engine SHALL 逐一验证每个名称，并在发现第一个无效名称时立即报错退出
3. WHEN `--input-parquet` 指定的文件路径存在且为有效的 parquet 文件时，THE Refilter_Engine SHALL 使用 pandas 将其加载为 DataFrame
4. IF `--input-parquet` 指定的文件路径不存在，THEN THE Refilter_Engine SHALL 输出包含文件路径的错误信息并以非零退出码退出
5. IF `--input-parquet` 指定的文件不是有效的 parquet 格式，THEN THE Refilter_Engine SHALL 输出格式错误信息并以非零退出码退出
6. WHEN 加载的 DataFrame 缺少目标模块 Apply_Function 所需的关键列（如 selectROIs 需要 `X_centroid`、`Y_centroid`、`CellID`、`Sample`）时，THE Refilter_Engine SHALL 输出缺失列名的错误信息并以非零退出码退出
7. WHEN 重新应用 selectROIs 模块时，THE Refilter_Engine SHALL 从 GeoJSON_Store 中加载每个样本的 GeoJSON 文件，并按通道分组构建 `params` 字典
8. WHEN 重新应用 intensityFilter、areaFilter、cycleCorrelation、pruneOutliers 或 metaQC 模块时，THE Refilter_Engine SHALL 从 QC_Report 中加载对应模块的参数
9. IF 所需的参数文件（GeoJSON 文件或 QC_Report）不存在，THEN THE Refilter_Engine SHALL 输出错误信息，指明缺失的参数来源，并以非零退出码退出

### Requirement 3: Apply 函数调用

**User Story:** 作为 CyLinter 用户，我想让 refilter 正确调用模块的 apply 函数，以便获得与完整流程一致的过滤结果。

#### Acceptance Criteria

1. THE Refilter_Engine SHALL 复用现有的 Config 加载和 QC_Instance 创建逻辑（与 `run_pipeline` 一致），确保 Apply_Function 所需的 `self`（QC 实例）和 `config` 属性完整可用
2. WHEN 调用 Apply_Function 时，THE Refilter_Engine SHALL 传递加载的 DataFrame、构建的 params、QC_Instance 和 Config 作为参数
3. WHEN `--refilter` 指定了多个模块时，THE Refilter_Engine SHALL 按照用户指定的顺序依次调用每个模块的 Apply_Function，将前一个模块的输出作为下一个模块的输入
4. IF Apply_Function 执行过程中抛出异常，THEN THE Refilter_Engine SHALL 输出包含模块名称和异常信息的错误消息，并以非零退出码退出

### Requirement 4: 输出数据保存

**User Story:** 作为 CyLinter 用户，我想将重新过滤后的数据保存到独立文件中，以便不覆盖原始 checkpoint。

#### Acceptance Criteria

1. WHEN Apply_Function 成功执行后，THE Refilter_Engine SHALL 将结果 DataFrame 保存为 parquet 格式到 `--output-parquet` 指定的路径
2. THE Refilter_Engine SHALL 使用 `pyarrow.Table.from_pandas` 写入 parquet 文件（与现有 `save_checkpoint` 一致），以兼容 MultiIndex 列
3. WHEN 输出路径的父目录不存在时，THE Refilter_Engine SHALL 自动创建所需的目录结构
4. THE Refilter_Engine SHALL 在保存完成后输出包含输入行数、输出行数和被过滤行数的摘要信息

### Requirement 5: 日志与用户反馈

**User Story:** 作为 CyLinter 用户，我想在 refilter 执行过程中看到清晰的进度信息，以便了解当前状态。

#### Acceptance Criteria

1. WHEN refilter 开始执行时，THE Refilter_Engine SHALL 输出包含模块名称列表、输入文件路径和输出文件路径的启动信息
2. WHEN 每个模块的 Apply_Function 开始执行时，THE Refilter_Engine SHALL 输出包含模块名称的进度信息
3. WHEN 每个模块的 Apply_Function 执行完成时，THE Refilter_Engine SHALL 输出该模块过滤前后的行数变化
