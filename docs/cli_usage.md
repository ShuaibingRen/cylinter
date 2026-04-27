# CyLinter 命令行用例

## 基本语法

```
cylinter <config.yml> [选项]
```

**必需参数：**
- `<config.yml>` — CyLinter 配置文件路径

**可选参数：**

| 参数 | 说明 |
|------|------|
| `--module MODULE` | 从指定模块开始执行管道（别名 `--rerun`） |
| `--override MODULE PARAM=VALUE` | 覆盖模块参数（可多次指定） |
| `--override-file PATH` | 从 YAML 文件加载覆盖参数 |
| `--web-review MODULE` | 启动 Web 审查界面（selectROIs \| gating） |
| `--report-dir PATH` | 审查报告输出目录（默认 `<outDir>/reports/`） |
| `--refilter MODULES` | 重新应用指定模块的过滤（逗号分隔，不重跑整个流程） |
| `--input-parquet PATH` | refilter 输入 parquet 文件路径（别名 `--inpar`） |
| `--output-parquet PATH` | refilter 输出 parquet 文件路径（别名 `--outpar`） |

**管道模块执行顺序：**

```
aggregateData → selectROIs → intensityFilter → areaFilter →
cycleCorrelation → logTransform → pruneOutliers → metaQC →
PCA → setContrast → gating → clustering → clustermap →
frequencyStats → curateThumbnails
```

---

## 1. 全自动运行完整管道

默认以自动模式运行，无需额外标志。所有模块使用统计/ML 默认参数自动执行。

```bash
cylinter /path/to/cylinter_config.yml
```

每个模块执行后会：
- 保存 Parquet 检查点文件
- 将参数写入 `cylinter_report.yml`
- 生成 HTML 审查报告到 `<outDir>/reports/`

---

## 2. 从指定模块开始执行

从指定模块开始，跳过前面的模块（需要前一个模块的检查点文件存在）。`--module`（别名 `--rerun`）会从该模块的前一个检查点加载数据，重新执行 compute → apply → report，然后继续后续所有模块。

```bash
# 从 intensityFilter 开始
cylinter /path/to/cylinter_config.yml --module intensityFilter

# 从 gating 开始
cylinter /path/to/cylinter_config.yml --module gating

# 配合 --override 调整参数后重新运行
cylinter /path/to/cylinter_config.yml \
    --module intensityFilter \
    --override intensityFilter sample_001=[0.6,7.5]

# --rerun 是 --module 的别名，效果完全一样
cylinter /path/to/cylinter_config.yml \
    --rerun pruneOutliers \
    --override pruneOutliers CD3=[2.0,98.0]
```

---

## 3. 覆盖模块参数（CLI 方式）

> **注意：** `--override` 功能的 CLI 解析和参数加载已实现，但各模块尚未集成读取覆盖参数的逻辑。以下示例展示的是计划中的用法，当前版本暂不生效。如需调整参数，请使用 `--web-review` 在 Web 界面中修改，或直接编辑 `cylinter_report.yml`。

通过 `--override` 在命令行直接指定参数覆盖，格式为 `--override <模块名> <参数名>=<值>`。

### 覆盖单个参数

```bash
# 覆盖 intensityFilter 中 sample_001 的阈值
cylinter /path/to/cylinter_config.yml \
    --override intensityFilter sample_001=[0.5,8.0]
```

### 覆盖多个参数（同一模块）

```bash
# 覆盖 pruneOutliers 中多个通道的百分位截断
cylinter /path/to/cylinter_config.yml \
    --override pruneOutliers CD3=[2.0,98.0] \
    --override pruneOutliers CD8=[0.5,99.5] \
    --override pruneOutliers Ki67=[3.0,97.0]
```

### 覆盖多个模块的参数

```bash
# 同时覆盖 intensityFilter 和 areaFilter 的阈值
cylinter /path/to/cylinter_config.yml \
    --override intensityFilter sample_001=[0.6,7.5] \
    --override areaFilter sample_001=[4.5,8.5]
```

### 覆盖 clustering 的 MCS 候选值

```bash
cylinter /path/to/cylinter_config.yml \
    --override clustering mcs_candidates=[100,200,500]
```

### 覆盖 gating 的门控阈值

```bash
cylinter /path/to/cylinter_config.yml \
    --override gating "CD3, sample_001, condition_A, 1"=0.40
```

---

## 4. 覆盖模块参数（YAML 文件方式）

> **注意：** 同上，`--override-file` 的加载逻辑已实现，但各模块尚未集成。以下为计划中的用法。

将覆盖参数写入 YAML 文件，适合批量调整。

### 创建覆盖文件

```yaml
# overrides.yml

intensityFilter:
  sample_001: [0.6, 7.5]
  sample_002: [0.4, 8.0]

areaFilter:
  sample_001: [4.5, 8.5]

pruneOutliers:
  CD3: [2.0, 98.0]
  CD8: [0.5, 99.5]
  Ki67: [3.0, 97.0]

clustering:
  mcs_candidates: [100, 200, 500]

gating:
  "CD3, sample_001, condition_A, 1": 0.40
  "CD8, sample_001, condition_A, 1": 0.35
```

### 使用覆盖文件

```bash
cylinter /path/to/cylinter_config.yml --override-file overrides.yml
```

### CLI 和 YAML 文件混合使用

CLI 参数优先于 YAML 文件中的同名参数。

```bash
# YAML 文件中 sample_001=[0.6,7.5]，CLI 覆盖为 [0.7,7.0]
# 最终使用 CLI 的值 [0.7,7.0]
cylinter /path/to/cylinter_config.yml \
    --override-file overrides.yml \
    --override intensityFilter sample_001=[0.7,7.0]
```

---

## 5. 启动 Web 审查界面

对需要空间/图像上下文的模块（selectROIs、gating），可以启动浏览器交互界面。

### 审查 selectROIs（ROI 选择）

```bash
cylinter /path/to/cylinter_config.yml --web-review selectROIs
```

启动后在浏览器中打开显示的 URL，可以：
- 查看每个样本的多通道 OME-TIFF 图像（Viv 渲染，支持缩放/平移）
- 查看自动检测的伪影 ROI（GeoJSON 多边形）
- 绘制、编辑、删除 ROI 多边形
- 切换通道、调整对比度、隐藏/显示 ROI
- 点击 Save 保存 GeoJSON 到 `outDir/geojson/`

### 审查 gating（门控阈值）

```bash
cylinter /path/to/cylinter_config.yml --web-review gating
```

启动后可以：
- 查看每个标记/样本的信号强度 vs 细胞面积密度散点图
- 通过滑块或直接输入调整门控阈值
- 实时预览门控线位置和细胞计数
- 点击 Save 保存阈值到 `outDir/cylinter_report.yml`
- 点击 Reset 恢复到上次保存的阈值

> 端口默认 8765，被占用时自动递增。

---

## 6. 自定义报告输出目录

```bash
# 将审查报告输出到指定目录
cylinter /path/to/cylinter_config.yml --report-dir /path/to/custom/reports

# 结合其他参数使用
cylinter /path/to/cylinter_config.yml \
    --module intensityFilter \
    --report-dir ~/cylinter_reports/experiment_001
```

---

## 7. 快速重新过滤（--refilter）

在完整流程跑完后，如果只修改了某个模块的参数（如 Web 审查中调整了 ROI 或门控阈值），可以用 `--refilter` 直接对任意 parquet 表格重新应用过滤，无需重跑整个串行流程。

**基本语法：**

```bash
cylinter <config.yml> --refilter <模块名> --inpar <输入.parquet> --outpar <输出.parquet>
```

**支持的模块：** selectROIs, intensityFilter, areaFilter, cycleCorrelation, pruneOutliers, metaQC, gating, setContrast, clustering

### 单模块重新过滤

```bash
# 修改了 ROI 后，对最终表格重新应用 selectROIs 过滤
cylinter /path/to/cylinter_config.yml \
    --refilter selectROIs \
    --inpar /path/to/checkpoints/setContrast.parquet \
    --outpar /path/to/refiltered_output.parquet
```

### 链式多模块重新过滤

多个模块用逗号分隔，按指定顺序依次执行。前一个模块的输出作为下一个模块的输入。

```bash
# 依次应用 selectROIs 和 intensityFilter
cylinter /path/to/cylinter_config.yml \
    --refilter selectROIs,intensityFilter \
    --inpar /path/to/checkpoints/setContrast.parquet \
    --outpar /path/to/refiltered_output.parquet
```

### 参数来源

| 模块 | 参数来源 |
|------|---------|
| selectROIs | `outDir/geojson/*.geojson` 文件（Web 审查中保存的 ROI 多边形） |
| gating | `outDir/cylinter_report.yml` 中的 `gating` 字段（Web 审查中保存的阈值） |
| 其他模块 | `outDir/cylinter_report.yml` 中对应模块的字段 |

### 注意事项

- `--refilter` 不会修改原始 checkpoint 文件，结果保存到 `--outpar` 指定的独立文件
- `--refilter` 与 `--module`、`--web-review` 互斥
- 必须同时提供 `--inpar` 和 `--outpar`
- 模块的过滤参数必须已存在（先运行完整流程或通过 Web 审查设置参数）
- 由于跳过了中间模块的 compute 步骤，过滤参数（阈值等）不会重新计算，适合微调场景

---

## 8. 典型工作流示例

### 工作流 A：首次全自动运行 → 审查 → 微调

```bash
# 第 1 步：全自动运行完整管道
cylinter /path/to/cylinter_config.yml

# 第 2 步：查看 HTML 审查报告
#   打开 <outDir>/reports/ 目录下的 HTML 文件
#   检查每个模块的自动参数是否合理

# 第 3 步：如需调整参数，编辑 outDir/cylinter_report.yml 中对应模块的值，
#   然后从该模块重新运行
cylinter /path/to/cylinter_config.yml --module intensityFilter
```

### 工作流 B：全自动运行 + Web 审查微调 + 快速重新过滤

```bash
# 第 1 步：全自动运行完整管道
cylinter /path/to/cylinter_config.yml

# 第 2 步：启动 Web 界面审查和修正 ROI
cylinter /path/to/cylinter_config.yml --web-review selectROIs
# 在浏览器中编辑 ROI，点击 Save 保存 GeoJSON

# 第 3 步：用新的 ROI 对最终表格快速重新过滤
cylinter /path/to/cylinter_config.yml \
    --refilter selectROIs \
    --inpar <outDir>/checkpoints/setContrast.parquet \
    --outpar <outDir>/refiltered_rois.parquet

# 第 4 步（可选）：同理修改 gating 阈值后链式重新过滤
cylinter /path/to/cylinter_config.yml --web-review gating
# 在浏览器中调整阈值，点击 Save

cylinter /path/to/cylinter_config.yml \
    --refilter selectROIs,gating \
    --inpar <outDir>/checkpoints/setContrast.parquet \
    --outpar <outDir>/refiltered_final.parquet

# 或者，如果需要精确结果（中间模块参数会重新计算），从 selectROIs 重跑整个流程：
# cylinter /path/to/cylinter_config.yml --module selectROIs
```

### 工作流 C：批量参数覆盖

```bash
# 准备覆盖文件（基于审查报告的调整）
cat > my_overrides.yml << 'EOF'
intensityFilter:
  sample_001: [0.6, 7.5]
  sample_002: [0.4, 8.0]
  sample_003: [0.8, 7.0]

areaFilter:
  sample_001: [4.5, 8.5]

pruneOutliers:
  CD3: [2.0, 98.0]
  CD8: [0.5, 99.5]
EOF

# 使用覆盖文件重新运行
cylinter /path/to/cylinter_config.yml --override-file my_overrides.yml
```

### 工作流 D：无头服务器批处理

```bash
# 在 HPC/云服务器上提交批处理作业
# 无需 X11/VNC，全自动运行
sbatch <<'EOF'
#!/bin/bash
#SBATCH --job-name=cylinter
#SBATCH --output=cylinter_%j.log
#SBATCH --cpus-per-task=8
#SBATCH --mem=32G

conda activate cylinter-dev
cylinter /data/experiment_001/cylinter_config.yml \
    --report-dir /data/experiment_001/reports
EOF
```

---

## 9. 帮助信息

```bash
# 查看完整帮助
cylinter --help

# 输出示例：
# usage: cylinter [-h] [--module MODULE] [--web-review MODULE]
#                 [--override OVERRIDE [OVERRIDE ...]]
#                 [--override-file OVERRIDE_FILE]
#                 [--report-dir REPORT_DIR] [--refilter MODULES]
#                 [--input-parquet PATH] [--output-parquet PATH]
#                 config
#
# Perform CyLinter analysis on a data file.
#
# positional arguments:
#   config                Path to the configuration YAML file
#
# options:
#   --module MODULE, --rerun MODULE
#                         Pipeline module at which to begin processing
#   --web-review MODULE   启动指定模块的 Web 审查界面 (selectROIs|gating)
#   --override OVERRIDE [OVERRIDE ...]
#                         覆盖模块参数: --override <module> <param>=<value>
#   --override-file OVERRIDE_FILE
#                         从 YAML 文件加载覆盖参数
#   --report-dir REPORT_DIR
#                         审查报告输出目录（默认 <outDir>/reports/）
#   --refilter MODULES    重新应用指定模块的 apply 函数（逗号分隔）
#   --input-parquet PATH, --inpar PATH
#                         refilter 输入 parquet 文件路径
#   --output-parquet PATH, --outpar PATH
#                         refilter 输出 parquet 文件路径
#
# Pipeline modules:
#     aggregateData
#     selectROIs
#     intensityFilter
#     areaFilter
#     cycleCorrelation
#     logTransform
#     pruneOutliers
#     metaQC
#     PCA
#     setContrast
#     gating
#     clustering
#     clustermap
#     frequencyStats
#     curateThumbnails
```
