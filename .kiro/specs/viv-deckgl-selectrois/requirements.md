# 需求文档：Viv + deck.gl selectROIs 前端重构

## 简介

CyLinter 的 selectROIs Web 审查界面当前使用纯 vanilla JS + Canvas 2D 实现，仅渲染深色占位符矩形和网格线，无法显示实际的 OME-TIFF 多通道显微镜图像。ROI 多边形编辑功能虽然基本可用，但缺乏图像背景支撑，用户无法在真实图像上下文中判断伪影区域。

本需求文档定义了将 selectROIs 前端从 Canvas 2D 占位符重构为 Viv 库渲染 OME-TIFF 多通道图像 + deck.gl EditableGeoJsonLayer 编辑 GeoJSON ROI 多边形的功能需求。重构后，用户可在浏览器中直接查看全分辨率多通道显微镜图像，并在图像上绘制、编辑和删除 ROI 多边形。

## 术语表

- **Viv**: 基于 WebGL/deck.gl 的 JavaScript 库（哈佛医学院 DBMI 开发），支持在浏览器中直接渲染金字塔式 OME-TIFF 和 OME-NGFF (Zarr) 多通道图像，通过 HTTP Range Requests 按需加载瓦片
- **VivViewer**: Viv 提供的 React 组件，封装 DeckGL 实例，管理视图状态和图层渲染，通过 `deckProps.layers` 支持叠加自定义 deck.gl 图层
- **DetailView**: Viv 提供的视图类，生成 MultiscaleImageLayer 用于详细查看图像，使用 OrthographicView（正交视图，像素坐标系）
- **EditableGeoJsonLayer**: 来自 `@deck.gl-community/editable-layers` 包的 deck.gl 图层，支持 GeoJSON 多边形的交互式绘制、编辑和选择
- **OME-TIFF**: 开放显微镜环境 TIFF 格式，支持多通道、多分辨率金字塔存储的生物图像标准格式
- **HTTP_Range_Requests**: HTTP 协议的范围请求机制，允许客户端请求文件的特定字节范围，Viv 的 geotiff.js 通过此机制按需加载 OME-TIFF 瓦片而无需下载整个文件
- **GeoJSON**: 开放地理空间数据标准，deck.gl 原生支持，用于存储 ROI 多边形坐标，兼容 QuPath、FIJI 等第三方工具
- **Vite**: 现代前端构建工具，支持 ESM、React JSX 和 npm 依赖打包，Viv 的示例应用 Avivator 使用 Vite 构建
- **Channel_Selection**: 多通道图像中选择显示哪些通道的操作，通过 Viv 的 `selections` 属性控制
- **Contrast_Limits**: 图像显示的对比度范围 `[min, max]`，通过 Viv 的 `contrastLimits` 属性控制每个通道的亮度映射
- **FastAPI_Backend**: 已实现的 Python 后端，提供样本列表、图像元数据、GeoJSON CRUD 和 apply 触发等 API 端点
- **OME-TIFF_File_Endpoint**: 后端需要新增的文件服务端点，支持 HTTP Range Requests，让 Viv 的 geotiff.js 能通过 URL 直接访问 OME-TIFF 文件
- **React_Frontend**: 使用 React + Vite 构建的新前端应用，替换当前的 vanilla JS + Canvas 2D 实现
- **Pixel_Coordinate_System**: Viv 使用的正交像素坐标系，GeoJSON 中的多边形坐标直接使用图像像素坐标 `[x, y]`，与 Viv 的 OrthographicView 坐标系一致

## 需求

### 需求 1：Vite + React 构建环境搭建

**用户故事：** 作为一名开发者，我希望 selectROIs 前端使用 Vite + React 构建环境，以便能够使用 Viv（React 组件）和 deck.gl 的 npm 包。

#### 验收标准

1. THE React_Frontend SHALL 在 `cylinter/cylinter/web/frontend/` 目录下创建一个独立的 Vite + React 项目，包含 `package.json`、`vite.config.js` 和 `index.html` 入口文件
2. THE React_Frontend SHALL 将以下 npm 包声明为依赖：`@hms-dbmi/viv`（Viv 主包）、`@deck.gl-community/editable-layers`（EditableGeoJsonLayer）、`react`、`react-dom`、`@deck.gl/core`、`@deck.gl/react`、`@deck.gl/layers`
3. WHEN 执行 `npm run build` 时，THE React_Frontend SHALL 将构建产物输出到 `cylinter/cylinter/web/static/dist/` 目录，以便 FastAPI 的 StaticFiles 中间件直接提供服务
4. THE React_Frontend SHALL 配置 Vite 的 `base` 选项为 `/static/dist/`，确保构建产物中的资源路径与 FastAPI 静态文件挂载路径一致
5. IF 构建过程中 npm 依赖安装失败，THEN THE React_Frontend SHALL 在控制台输出清晰的错误信息，包含缺失的包名和建议的安装命令

### 需求 2：OME-TIFF 文件服务端点

**用户故事：** 作为一名开发者，我希望后端提供支持 HTTP Range Requests 的 OME-TIFF 文件服务端点，以便 Viv 的 geotiff.js 能通过 URL 按需加载图像瓦片。

#### 验收标准

1. THE FastAPI_Backend SHALL 新增一个 GET 端点 `/api/selectROIs/tiff/{sample}`，返回指定样本的 OME-TIFF 文件内容
2. THE OME-TIFF_File_Endpoint SHALL 支持 HTTP Range Requests（`Range` 请求头），返回 `206 Partial Content` 响应和正确的 `Content-Range` 响应头
3. WHEN 请求不包含 `Range` 头时，THE OME-TIFF_File_Endpoint SHALL 返回完整文件内容和 `Accept-Ranges: bytes` 响应头
4. THE OME-TIFF_File_Endpoint SHALL 设置正确的 CORS 响应头（`Access-Control-Allow-Origin`、`Access-Control-Allow-Headers`、`Access-Control-Expose-Headers` 包含 `Content-Range` 和 `Content-Length`），以便浏览器中的 geotiff.js 能正常发起跨域请求
5. IF 请求的样本名称不存在或对应的 OME-TIFF 文件不存在，THEN THE OME-TIFF_File_Endpoint SHALL 返回 HTTP 404 响应和描述性错误信息
6. THE OME-TIFF_File_Endpoint SHALL 设置 `Content-Type` 为 `image/tiff`，并设置 `Cache-Control` 头以允许浏览器缓存已加载的字节范围

### 需求 3：Viv 图像渲染集成

**用户故事：** 作为一名研究人员，我希望在浏览器中直接查看 OME-TIFF 多通道显微镜图像，以便在真实图像上下文中判断伪影区域和绘制 ROI。

#### 验收标准

1. WHEN 用户选择一个样本时，THE React_Frontend SHALL 使用 Viv 的 `loadOmeTiff` 函数通过 OME-TIFF_File_Endpoint 的 URL 加载该样本的 OME-TIFF 图像数据
2. THE React_Frontend SHALL 使用 VivViewer 组件和 DetailView 渲染加载的 OME-TIFF 图像，支持平移和缩放操作
3. THE React_Frontend SHALL 使用 Viv 的 `getDefaultInitialViewState` 函数计算初始视图状态，使图像居中显示在视口中
4. WHEN 图像正在加载时，THE React_Frontend SHALL 显示加载指示器（如旋转图标或进度条），告知用户图像数据正在通过 HTTP_Range_Requests 按需获取
5. IF 图像加载失败（网络错误、文件格式不支持等），THEN THE React_Frontend SHALL 显示描述性错误信息，包含失败原因和建议的排查步骤

### 需求 4：多通道切换与对比度调整

**用户故事：** 作为一名研究人员，我希望能在浏览器中切换显示不同的抗体通道并调整对比度，以便在不同通道下观察组织结构和伪影。

#### 验收标准

1. THE React_Frontend SHALL 提供通道选择下拉菜单，列出当前样本的所有可用抗体通道名称（从 `/api/selectROIs/image/{sample}/__list__` 端点获取）
2. WHEN 用户选择一个通道时，THE React_Frontend SHALL 更新 VivViewer 的 `selections` 属性，切换显示对应的通道数据
3. THE React_Frontend SHALL 为当前显示的通道提供对比度调整滑块，包含最小值和最大值两个控制点
4. WHEN 用户拖动对比度滑块时，THE React_Frontend SHALL 实时更新 VivViewer 的 `contrastLimits` 属性，调整图像亮度映射
5. THE React_Frontend SHALL 为每个通道分配一个默认颜色（如灰度或伪彩色），并允许用户通过颜色选择器更改通道显示颜色
6. THE React_Frontend SHALL 支持同时显示多个通道的叠加视图（多通道合成），每个通道使用独立的颜色和对比度设置

### 需求 5：EditableGeoJsonLayer ROI 编辑

**用户故事：** 作为一名研究人员，我希望能在 OME-TIFF 图像上绘制、编辑和删除多边形 ROI，以便标记伪影区域。

#### 验收标准

1. THE React_Frontend SHALL 使用 EditableGeoJsonLayer 作为 VivViewer 的叠加图层（通过 `deckProps.layers` 传入），在图像上方渲染 GeoJSON ROI 多边形
2. WHEN 用户切换到"绘制"模式时，THE React_Frontend SHALL 将 EditableGeoJsonLayer 的编辑模式设置为 `DrawPolygonMode`，允许用户通过点击添加顶点来绘制新的多边形
3. WHEN 用户切换到"编辑"模式时，THE React_Frontend SHALL 将 EditableGeoJsonLayer 的编辑模式设置为 `ModifyMode`，允许用户拖动已有多边形的顶点来修改形状
4. WHEN 用户切换到"查看"模式时，THE React_Frontend SHALL 将 EditableGeoJsonLayer 的编辑模式设置为 `ViewMode`，禁用编辑功能，仅允许平移和缩放图像
5. THE React_Frontend SHALL 在侧边栏中显示当前样本的所有 ROI 列表，包含 ROI 编号、关联通道和检测方法（自动/手动）
6. WHEN 用户在侧边栏中选择一个 ROI 时，THE React_Frontend SHALL 高亮显示该 ROI 多边形，并将视图平移到该 ROI 的中心位置
7. WHEN 用户点击"删除"按钮或按 Delete 键时，THE React_Frontend SHALL 删除当前选中的 ROI 多边形
8. THE React_Frontend SHALL 为新绘制的 ROI 自动设置 `properties.channel` 为当前选中的通道名称，`properties.detection_method` 为 `"web_ui"`

### 需求 6：GeoJSON 数据加载与保存

**用户故事：** 作为一名研究人员，我希望前端能加载后端已有的 GeoJSON ROI 数据，并在编辑后保存回后端，以便保持数据一致性。

#### 验收标准

1. WHEN 用户选择一个样本时，THE React_Frontend SHALL 从 `/api/selectROIs/geojson/{sample}` 端点加载该样本的 GeoJSON 数据，并在 EditableGeoJsonLayer 中渲染所有已有的 ROI 多边形
2. THE React_Frontend SHALL 将 EditableGeoJsonLayer 的编辑操作（添加、修改、删除多边形）实时同步到内存中的 GeoJSON FeatureCollection 状态
3. WHEN 用户点击"确认并应用"按钮时，THE React_Frontend SHALL 将当前的 GeoJSON 数据通过 POST 请求发送到 `/api/selectROIs/geojson/{sample}` 端点保存
4. WHEN GeoJSON 保存成功后，THE React_Frontend SHALL 自动调用 `/api/selectROIs/apply` 端点触发后端重新过滤数据，并显示过滤结果（保留/移除的细胞数量）
5. IF GeoJSON 保存或 apply 调用失败，THEN THE React_Frontend SHALL 显示错误提示，保留用户的编辑状态不丢失
6. THE React_Frontend SHALL 确保 GeoJSON 中的多边形坐标使用 Pixel_Coordinate_System（像素坐标 `[x, y]`），与 Viv 的 OrthographicView 坐标系一致，无需坐标转换

### 需求 7：样本导航与状态管理

**用户故事：** 作为一名研究人员，我希望能在多个样本之间快速切换，并看到每个样本的 ROI 编辑状态，以便高效完成所有样本的审查。

#### 验收标准

1. THE React_Frontend SHALL 提供样本选择下拉菜单，列出所有可用样本（从 `/api/selectROIs/samples` 端点获取），并标记已有 GeoJSON 数据的样本
2. WHEN 用户切换样本时，THE React_Frontend SHALL 加载新样本的 OME-TIFF 图像和 GeoJSON 数据，替换当前显示内容
3. THE React_Frontend SHALL 在状态栏中显示当前样本名称、通道名称、图像尺寸、鼠标位置的像素坐标和 ROI 数量
4. THE React_Frontend SHALL 在用户切换样本前检查是否有未保存的 ROI 编辑，如有则提示用户保存或放弃更改

### 需求 8：FastAPI 静态文件服务集成

**用户故事：** 作为一名开发者，我希望 React 前端的构建产物能通过 FastAPI 的现有静态文件服务直接提供，无需额外的前端开发服务器。

#### 验收标准

1. THE FastAPI_Backend SHALL 将 `cylinter/cylinter/web/static/dist/` 目录挂载为静态文件服务路径 `/static/dist/`
2. WHEN 用户访问 selectROIs 页面时，THE FastAPI_Backend SHALL 提供 React 前端的 `index.html` 入口文件和所有关联的 JS/CSS 资源
3. THE FastAPI_Backend SHALL 保留现有的 `/static/` 路径挂载，确保 `index.html`（首页）、`gating.html` 和 `gating.js` 等现有静态文件不受影响
4. THE React_Frontend SHALL 在 `selectROIs.html` 中通过 `<script>` 标签引用构建后的 JS bundle，替换当前的 `selectROIs.js` 引用

### 需求 9：GeoJSON 序列化/反序列化往返一致性

**用户故事：** 作为一名开发者，我希望 GeoJSON 数据在前端加载、编辑、保存的完整流程中保持数据一致性，以便确保 ROI 数据不会在传输过程中丢失或损坏。

#### 验收标准

1. FOR ALL 有效的 GeoJSON FeatureCollection 对象，从后端加载后在前端渲染，再保存回后端，THE React_Frontend SHALL 保证 `features` 数组中每个 Feature 的 `geometry.coordinates` 数值精度损失不超过 1e-6 像素（往返一致性）
2. FOR ALL 有效的 GeoJSON FeatureCollection 对象，THE React_Frontend SHALL 保证 `features` 数组中每个 Feature 的 `properties` 字段（包括 `channel`、`artifact_type`、`detection_method`）在往返过程中完全保留，不丢失任何属性
3. THE React_Frontend SHALL 确保新绘制的多边形生成的 GeoJSON Polygon 几何体符合 RFC 7946 规范：外环坐标首尾相同（闭合环），坐标为 `[x, y]` 数值数组
4. WHEN 后端返回空的 FeatureCollection（`features: []`）时，THE React_Frontend SHALL 正确处理并显示空的 ROI 列表，不产生渲染错误

