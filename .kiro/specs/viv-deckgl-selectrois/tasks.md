# 实施计划：Viv + deck.gl selectROIs 前端重构

## 概述

将 CyLinter selectROIs Web 审查界面从 vanilla JS + Canvas 2D 占位符重构为 Viv 渲染 OME-TIFF 多通道图像 + deck.gl EditableGeoJsonLayer 编辑 GeoJSON ROI 多边形。实施分为后端端点新增、前端 Vite + React 项目搭建、核心组件实现、数据层集成和最终联调五个阶段，每个阶段递增构建在前一阶段之上。

## 任务

- [x] 1. 后端：新增 OME-TIFF 文件服务端点并更新静态文件挂载
  - [x] 1.1 在 `cylinter/cylinter/web/routes/selectROIs.py` 中新增 `GET /api/selectROIs/tiff/{sample}` 端点
    - 使用 Starlette `FileResponse` 返回 OME-TIFF 文件，自动支持 HTTP Range Requests（206 Partial Content）
    - 设置响应头：`Content-Type: image/tiff`、`Accept-Ranges: bytes`、`Cache-Control: public, max-age=3600`
    - 设置 CORS 头：`Access-Control-Allow-Origin: *`、`Access-Control-Expose-Headers: Content-Range, Content-Length, Accept-Ranges`
    - 验证样本名称存在于 `config.samplesForROISelection`，不存在返回 404
    - 验证 OME-TIFF 文件路径存在，不存在返回 404
    - _需求：2.1, 2.2, 2.3, 2.4, 2.5, 2.6_

  - [x] 1.2 更新 `cylinter/cylinter/web/app.py`，在 `create_app` 函数中挂载 `/static/dist/` 路径
    - 在现有 `/static/` 挂载之前，添加 `/static/dist` 的 `StaticFiles` 挂载（指向 `static/dist/` 目录）
    - 仅在 `dist/` 目录存在时挂载，避免目录不存在时启动报错
    - 确保现有的 `/static/` 挂载（index.html、gating.html、gating.js）不受影响
    - _需求：8.1, 8.3_

  - [ ]* 1.3 为 tiff 端点编写属性测试（Property 1: HTTP Range Request 响应正确性）
    - **属性 1：HTTP Range Request 响应正确性**
    - **验证：需求 2.2**
    - 使用 `hypothesis` 生成随机文件大小和有效的 Range 请求范围，验证 FileResponse 的 Range 处理逻辑

- [x] 2. 前端：搭建 Vite + React 项目结构
  - [x] 2.1 在 `cylinter/cylinter/web/frontend/` 目录下创建 Vite + React 项目
    - 创建 `package.json`，声明依赖：`@hms-dbmi/viv ^0.20.0`、`@deck.gl-community/editable-layers ^9.1.0`、`@deck.gl/core ~9.1.11`、`@deck.gl/react ~9.1.11`、`@deck.gl/layers ~9.1.11`、`react ^18.2.0`、`react-dom ^18.2.0`
    - 声明 devDependencies：`@vitejs/plugin-react ^4.2.1`、`vite ^6.2.0`
    - _需求：1.1, 1.2_

  - [x] 2.2 创建 `frontend/vite.config.js` Vite 配置文件
    - 设置 `base: '/static/dist/'`，确保构建产物资源路径与 FastAPI 挂载路径一致
    - 设置 `build.outDir: '../static/dist'`，将构建产物输出到 `cylinter/cylinter/web/static/dist/`
    - 配置 `server.proxy`：将 `/api` 代理到 `http://127.0.0.1:8765`（开发环境）
    - _需求：1.3, 1.4_

  - [x] 2.3 创建 `frontend/index.html` 和 `frontend/src/main.jsx` React 入口文件
    - `index.html` 包含 `<div id="root">` 挂载点
    - `main.jsx` 使用 `ReactDOM.createRoot` 渲染 `<App />` 组件
    - _需求：1.1_

  - [x] 2.4 运行 `npm install` 安装依赖
    - 确保所有 npm 包安装成功
    - _需求：1.2, 1.5_

- [x] 3. 前端：实现 API 客户端和自定义 Hooks
  - [x] 3.1 创建 `frontend/src/api.js` API 客户端模块
    - 实现 `fetchSamples()`：GET `/api/selectROIs/samples`
    - 实现 `fetchImageMetadata(sample, channel)`：GET `/api/selectROIs/image/{sample}/{channel}`
    - 实现 `fetchGeoJson(sample)`：GET `/api/selectROIs/geojson/{sample}`
    - 实现 `saveGeoJson(sample, geojson)`：POST `/api/selectROIs/geojson/{sample}`
    - 实现 `applyROIs()`：POST `/api/selectROIs/apply`
    - 实现 `getTiffUrl(sample)`：返回 OME-TIFF 文件 URL 供 Viv `loadOmeTiff` 使用
    - 所有函数包含错误处理，解析后端返回的 `detail` 错误信息
    - _需求：3.1, 6.1, 6.3, 6.4, 7.1_

  - [x] 3.2 创建 `frontend/src/hooks/useImageLoader.js` 图像加载 Hook
    - 封装 Viv 的 `loadOmeTiff(url)` 调用，管理 `loader`、`metadata`、`isLoading`、`error` 状态
    - 返回 `loadImage(url)` 函数，调用后解析 `{ data: PixelSource[], metadata }` 并更新状态
    - 加载失败时设置 `error` 状态，清空 `loader` 和 `metadata`
    - _需求：3.1, 3.4, 3.5_

  - [x] 3.3 创建 `frontend/src/hooks/useGeoJson.js` GeoJSON 管理 Hook
    - 封装 GeoJSON 的加载（`loadGeoJson`）、更新（`updateGeoJson`）、删除（`deleteFeature`）、保存（`saveGeoJsonToServer`）逻辑
    - 管理 `geojson`（FeatureCollection）、`isDirty`（未保存标志）、`isSaving` 状态
    - `updateGeoJson` 直接替换整个 FeatureCollection（由 EditableGeoJsonLayer 的 `onEdit` 回调触发）
    - `deleteFeature(index)` 从 `features` 数组中移除指定索引的 Feature
    - _需求：6.1, 6.2, 6.5, 9.1, 9.2_

- [x] 4. 检查点 — 确保后端端点和前端基础结构正常
  - 确保所有测试通过，如有问题请询问用户。

- [x] 5. 前端：实现核心 UI 组件
  - [x] 5.1 创建 `frontend/src/components/VivImageViewer.jsx` 核心渲染组件
    - 使用 `VivViewer` + `DetailView` + `DETAIL_VIEW_ID` 渲染 OME-TIFF 图像
    - 通过 `deckProps.layers` 叠加 `EditableGeoJsonLayer`，在图像上方渲染 GeoJSON ROI 多边形
    - 映射编辑模式：`'view'` → `ViewMode`、`'draw'` → `DrawPolygonMode`、`'edit'` → `ModifyMode`
    - 在 `onEdit` 回调中为新绘制的 Feature 自动注入 `properties.channel`、`properties.detection_method: 'web_ui'`
    - 设置 `deckProps.controller.doubleClickZoom: false` 防止与绘制冲突
    - 配置 ROI 多边形样式：选中红色半透明、未选中蓝色半透明
    - _需求：3.2, 3.3, 5.1, 5.2, 5.3, 5.4, 5.8, 6.6_

  - [x] 5.2 创建 `frontend/src/components/ChannelControls.jsx` 通道控制组件
    - 通道选择下拉菜单：列出所有可用通道名称（从 `fetchImageMetadata` 获取）
    - 对比度调整双滑块：min/max 控制点，实时更新 `contrastLimits`
    - 通道颜色选择器：为每个通道分配默认颜色，支持用户更改
    - 多通道叠加开关：支持同时显示多个通道，每个通道独立颜色和对比度
    - 通道可见性切换：控制 `channelsVisible` 数组
    - _需求：4.1, 4.2, 4.3, 4.4, 4.5, 4.6_

  - [x] 5.3 创建 `frontend/src/components/SampleSelector.jsx` 样本选择组件
    - 下拉菜单列出所有样本（从 `/api/selectROIs/samples` 获取），标记已有 GeoJSON 的样本
    - 切换样本时触发图像和 GeoJSON 重新加载
    - 切换前检查 `isDirty`，如有未保存编辑则弹出确认对话框
    - _需求：7.1, 7.2, 7.4_

  - [x] 5.4 创建 `frontend/src/components/ROISidebar.jsx` ROI 列表侧边栏组件
    - 显示当前样本所有 ROI 列表：ROI 编号、关联通道、检测方法（auto/web_ui）
    - 点击 ROI 项高亮选中，并将视图平移到该 ROI 的 bounding box 中心
    - 每个 ROI 项提供删除按钮
    - 空 FeatureCollection 时显示 "No ROIs" 提示
    - _需求：5.5, 5.6, 5.7, 9.4_

  - [x] 5.5 创建 `frontend/src/components/Toolbar.jsx` 编辑模式工具栏组件
    - 三个模式按钮：View（查看）、Draw（绘制）、Edit（编辑）
    - "删除选中" 按钮：删除当前选中的 ROI（支持 Delete 键快捷键）
    - "确认并应用" 按钮：保存 GeoJSON 并触发 apply，显示过滤结果
    - 按钮状态管理：`isDirty` 控制确认按钮可用性，`isSaving` 控制加载状态
    - _需求：5.2, 5.3, 5.4, 5.7, 6.3, 6.4_

- [x] 6. 前端：实现 App 顶层组件，集成所有子组件
  - [x] 6.1 创建 `frontend/src/App.jsx` 顶层状态管理组件
    - 管理全局状态：样本列表、当前样本、图像 loader/metadata、通道显示参数、GeoJSON、编辑模式、视口尺寸
    - 初始化时调用 `fetchSamples()` 加载样本列表
    - 样本切换流程：加载通道列表 → `loadOmeTiff` 加载图像 → `getDefaultInitialViewState` 计算初始视图 → 加载 GeoJSON
    - 图像加载期间显示加载指示器（spinner），加载失败显示错误信息和重试按钮
    - 使用 `AbortController` 支持取消进行中的图像加载（用户快速切换样本时）
    - 集成所有子组件：VivImageViewer、ChannelControls、SampleSelector、ROISidebar、Toolbar
    - 状态栏显示：当前样本名称、通道名称、图像尺寸、鼠标像素坐标、ROI 数量
    - _需求：3.1, 3.2, 3.3, 3.4, 3.5, 7.2, 7.3_

  - [x] 6.2 添加 App 级别的 CSS 样式
    - 复用现有 `selectROIs.html` 的暗色主题配色方案（`#1a1a2e` 背景、`#16213e` 面板、`#e94560` 强调色）
    - 布局：顶栏 + 控制栏 + 主区域（视口 + 侧边栏）+ 状态栏
    - 加载指示器样式、错误提示样式、toast 通知样式
    - _需求：3.4, 3.5_

- [x] 7. 检查点 — 确保前端组件渲染正常
  - 确保所有测试通过，如有问题请询问用户。

- [x] 8. 集成：更新 selectROIs.html 并执行构建
  - [x] 8.1 更新 `cylinter/cylinter/web/static/selectROIs.html`，引用 Vite 构建产物
    - 移除现有的 `<script src="/static/selectROIs.js">` 引用和内联 CSS 样式
    - 添加 `<div id="root">` 挂载点
    - 添加 `<script type="module" src="/static/dist/assets/index.js">` 引用（或重定向到 `/static/dist/index.html`）
    - _需求：8.2, 8.4_

  - [x] 8.2 执行 `npm run build` 生成构建产物到 `static/dist/`
    - 验证 `static/dist/` 目录包含 `index.html` 和 JS/CSS 资源文件
    - 验证构建产物中的资源路径以 `/static/dist/` 为前缀
    - _需求：1.3, 1.4_

- [x] 9. 前端：GeoJSON 保存与 Apply 流程集成
  - [x] 9.1 实现"确认并应用"完整流程
    - 点击按钮后：调用 `saveGeoJson(sample, geojson)` 保存 → 调用 `applyROIs()` 触发过滤 → 显示过滤结果（保留/移除细胞数量）
    - 保存失败时显示错误提示，保留编辑状态（`isDirty` 保持 `true`）
    - Apply 失败时显示错误提示，GeoJSON 已保存成功的状态不回滚
    - _需求：6.3, 6.4, 6.5_

  - [ ]* 9.2 编写属性测试（Property 2: GeoJSON 往返一致性）
    - **属性 2：GeoJSON 往返一致性**
    - **验证：需求 9.1, 9.2**
    - 使用 `fast-check` 生成随机 FeatureCollection，执行 JSON.stringify → JSON.parse 往返，验证坐标精度（≤1e-6）和 properties 完全保留

  - [ ]* 9.3 编写属性测试（Property 3: GeoJSON 状态操作不变量）
    - **属性 3：GeoJSON 状态操作不变量**
    - **验证：需求 5.5, 5.7, 6.2**
    - 使用 `fast-check` 生成随机初始 FeatureCollection 和操作序列（add/delete），验证 features.length 和内容一致性

  - [ ]* 9.4 编写属性测试（Property 4: 新 ROI 创建正确性）
    - **属性 4：新 ROI 创建正确性**
    - **验证：需求 5.8, 9.3**
    - 使用 `fast-check` 生成随机顶点序列和通道名称，验证生成的 GeoJSON Polygon 符合 RFC 7946（闭合环、正确 properties）

- [x] 10. 最终检查点 — 确保所有功能正常
  - 确保所有测试通过，如有问题请询问用户。

## 备注

- 标记 `*` 的任务为可选任务，可跳过以加速 MVP 交付
- 每个任务引用了具体的需求编号，确保可追溯性
- 检查点任务确保增量验证，及早发现问题
- 属性测试验证通用正确性属性，单元测试验证具体示例和边界条件
- 前端使用 JavaScript/JSX（非 TypeScript），与设计文档一致
