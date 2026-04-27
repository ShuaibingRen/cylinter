# 设计文档：Viv + deck.gl selectROIs 前端重构

## 概述

本设计文档描述了将 CyLinter selectROIs Web 审查界面从纯 vanilla JS + Canvas 2D 占位符重构为 **Viv 库渲染 OME-TIFF 多通道图像 + deck.gl EditableGeoJsonLayer 编辑 GeoJSON ROI 多边形** 的技术方案。

### 设计目标

1. **真实图像渲染**：使用 Viv 的 `loadOmeTiff` + `VivViewer` + `DetailView` 在浏览器中直接渲染 OME-TIFF 多通道显微镜图像，通过 HTTP Range Requests 按需加载瓦片
2. **ROI 多边形编辑**：使用 `@deck.gl-community/editable-layers` 的 `EditableGeoJsonLayer` 在图像上方叠加 GeoJSON ROI 多边形，支持绘制、编辑、删除
3. **多通道切换与对比度调整**：支持通道选择、对比度滑块、通道颜色和多通道叠加
4. **GeoJSON 数据往返一致性**：确保 GeoJSON 数据在前端加载、编辑、保存的完整流程中保持数据一致性
5. **与现有后端无缝集成**：复用已有的 FastAPI 路由，仅新增 OME-TIFF 文件服务端点

### 设计决策与理由

| 决策 | 理由 |
|------|------|
| 使用 Vite + React 独立项目而非嵌入现有 HTML | Viv 是 React 组件库，需要 JSX 编译和 npm 依赖管理；Vite 是 Viv 官方示例 Avivator 使用的构建工具 |
| 使用 `@hms-dbmi/viv` 主包而非单独引用子包 | 主包统一导出所有功能（`loadOmeTiff`、`VivViewer`、`DetailView`、`getDefaultInitialViewState`），简化依赖管理 |
| 使用 `VivViewer` + `DetailView` 而非直接使用 DeckGL | `VivViewer` 封装了视图状态管理、图层过滤和悬停处理；`DetailView` 自动创建 `MultiscaleImageLayer`，支持金字塔瓦片加载 |
| 通过 `deckProps.layers` 叠加 EditableGeoJsonLayer | `VivViewer` 的 `deckProps.layers` 属性允许在 Viv 图层之上叠加自定义 deck.gl 图层，无需修改 Viv 源码 |
| 使用 `OrthographicView` 像素坐标系 | `DetailView` 默认使用 `OrthographicView`，GeoJSON 坐标直接使用像素坐标 `[x, y]`，与 Viv 坐标系一致，无需坐标转换 |
| 新增 `/api/selectROIs/tiff/{sample}` 文件服务端点 | Viv 的 `loadOmeTiff(url)` 内部使用 geotiff.js 的 `fromUrl()`，需要支持 HTTP Range Requests 的 URL；FastAPI 的 `FileResponse` 原生支持 Range Requests |
| 使用 zustand 管理前端状态 | Avivator 使用 zustand 管理通道、对比度等状态，轻量且与 React hooks 集成良好；但本项目规模较小，使用 React useState/useReducer 即可满足需求，避免额外依赖 |
| 构建产物输出到 `static/dist/` | 复用 FastAPI 现有的 `StaticFiles` 挂载，无需修改后端路由配置 |
| deck.gl 版本锁定为 ~9.1.x | 与 Viv 工作区的 `pnpm-workspace.yaml` 中声明的 `@deck.gl/core: ~9.1.11` 保持一致，避免版本冲突 |
| `@deck.gl-community/editable-layers` 使用 9.x 版本 | 该包的 v9.x 系列与 deck.gl 9.x 兼容 |

## 架构

### 系统架构图

```mermaid
graph TB
    subgraph Browser["浏览器"]
        subgraph ReactApp["React 前端 (Vite 构建)"]
            App["App.jsx<br/>顶层状态管理"]
            VIV["VivImageViewer.jsx<br/>Viv 图像渲染"]
            ROI["ROIEditor.jsx<br/>EditableGeoJsonLayer"]
            CC["ChannelControls.jsx<br/>通道选择 + 对比度"]
            SS["SampleSelector.jsx<br/>样本导航"]
            SB["ROISidebar.jsx<br/>ROI 列表"]
            TB["Toolbar.jsx<br/>编辑模式切换"]
        end
        subgraph Hooks["自定义 Hooks"]
            UIL["useImageLoader.js<br/>loadOmeTiff + 状态"]
            UGJ["useGeoJson.js<br/>GeoJSON CRUD"]
        end
        subgraph API["API 客户端"]
            APIJS["api.js<br/>fetch 封装"]
        end
    end

    subgraph FastAPI["FastAPI 后端"]
        TIFF_EP["/api/selectROIs/tiff/{sample}<br/>OME-TIFF 文件服务<br/>HTTP Range Requests"]
        SAMPLES_EP["/api/selectROIs/samples"]
        IMAGE_EP["/api/selectROIs/image/{sample}/{channel}"]
        GEO_GET["/api/selectROIs/geojson/{sample}<br/>GET"]
        GEO_POST["/api/selectROIs/geojson/{sample}<br/>POST"]
        APPLY_EP["/api/selectROIs/apply<br/>POST"]
        STATIC["/static/dist/<br/>Vite 构建产物"]
    end

    subgraph FileSystem["文件系统"]
        OMETIFF["OME-TIFF 文件<br/>(金字塔多通道)"]
        GEOJSON["GeoJSON 文件<br/>(ROI 多边形)"]
    end

    App --> VIV
    App --> ROI
    App --> CC
    App --> SS
    App --> SB
    App --> TB
    App --> UIL
    App --> UGJ
    UIL --> APIJS
    UGJ --> APIJS

    APIJS --> TIFF_EP
    APIJS --> SAMPLES_EP
    APIJS --> IMAGE_EP
    APIJS --> GEO_GET
    APIJS --> GEO_POST
    APIJS --> APPLY_EP

    VIV -->|"loadOmeTiff(url)<br/>HTTP Range Requests"| TIFF_EP
    TIFF_EP --> OMETIFF
    GEO_GET --> GEOJSON
    GEO_POST --> GEOJSON
    STATIC -->|"index.html + JS/CSS"| Browser
```

### 数据流序列图

```mermaid
sequenceDiagram
    participant U as 用户
    participant FE as React 前端
    participant Viv as Viv (geotiff.js)
    participant API as FastAPI 后端
    participant FS as 文件系统

    U->>FE: 打开 selectROIs 页面
    FE->>API: GET /api/selectROIs/samples
    API-->>FE: 样本列表 [{name, has_geojson}]

    U->>FE: 选择样本
    FE->>API: GET /api/selectROIs/image/{sample}/__list__
    API-->>FE: 通道列表 + 图像元数据

    FE->>Viv: loadOmeTiff("/api/selectROIs/tiff/{sample}")
    Viv->>API: GET /api/selectROIs/tiff/{sample} (Range: bytes=0-...)
    API->>FS: 读取 OME-TIFF 文件字节范围
    FS-->>API: 字节数据
    API-->>Viv: 206 Partial Content
    Viv-->>FE: loader (PixelSource[])

    FE->>API: GET /api/selectROIs/geojson/{sample}
    API->>FS: 读取 GeoJSON 文件
    FS-->>API: GeoJSON 数据
    API-->>FE: FeatureCollection

    FE->>FE: 渲染 VivViewer + EditableGeoJsonLayer

    U->>FE: 绘制/编辑 ROI 多边形
    FE->>FE: 更新内存中 GeoJSON 状态

    U->>FE: 点击"确认并应用"
    FE->>API: POST /api/selectROIs/geojson/{sample}
    API->>FS: 保存 GeoJSON 文件
    API-->>FE: 保存成功

    FE->>API: POST /api/selectROIs/apply
    API->>API: 重新过滤数据
    API-->>FE: {filtered_cell_count, dropped_cell_count}
    FE->>U: 显示过滤结果
```

### 目录结构

```
cylinter/cylinter/web/
├── frontend/                    # 新增：Vite + React 项目
│   ├── package.json             # npm 依赖声明
│   ├── vite.config.js           # Vite 配置（base: /static/dist/）
│   ├── index.html               # Vite 入口 HTML
│   └── src/
│       ├── main.jsx             # React 入口（ReactDOM.createRoot）
│       ├── App.jsx              # 顶层组件 + 状态管理
│       ├── api.js               # API 客户端（fetch 封装）
│       ├── components/
│       │   ├── VivImageViewer.jsx   # Viv 图像渲染组件
│       │   ├── ROIEditor.jsx        # EditableGeoJsonLayer 封装
│       │   ├── ChannelControls.jsx  # 通道选择 + 对比度滑块
│       │   ├── SampleSelector.jsx   # 样本下拉菜单
│       │   ├── ROISidebar.jsx       # ROI 列表侧边栏
│       │   └── Toolbar.jsx          # 编辑模式切换按钮
│       └── hooks/
│           ├── useImageLoader.js    # loadOmeTiff + 加载状态
│           └── useGeoJson.js        # GeoJSON 加载/保存/编辑
├── routes/
│   └── selectROIs.py            # 更新：新增 tiff/{sample} 端点
├── app.py                       # 更新：挂载 /static/dist/
└── static/
    ├── dist/                    # 新增：Vite 构建产物输出
    ├── selectROIs.html          # 更新：引用 dist/ 中的 JS bundle
    ├── index.html               # 不变
    ├── gating.html              # 不变
    └── gating.js                # 不变
```


## 组件与接口

### 1. 后端：OME-TIFF 文件服务端点

新增 `GET /api/selectROIs/tiff/{sample}` 端点，支持 HTTP Range Requests，让 Viv 的 geotiff.js 能通过 URL 直接访问 OME-TIFF 文件。

```python
# routes/selectROIs.py — 新增端点

from fastapi import Request, Response
from fastapi.responses import FileResponse

@router.get("/tiff/{sample}")
async def serve_tiff(sample: str, request: Request):
    """提供 OME-TIFF 文件服务，支持 HTTP Range Requests。

    Viv 的 geotiff.js 通过 fromUrl() 发起 Range Requests，
    按需加载 OME-TIFF 文件的特定字节范围（IFD 头、瓦片数据等）。

    响应头：
    - Content-Type: image/tiff
    - Accept-Ranges: bytes
    - Access-Control-Expose-Headers: Content-Range, Content-Length
    - Cache-Control: public, max-age=3600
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
        raise HTTPException(status_code=404, detail=f"TIFF file does not exist")

    # 使用 FileResponse 处理 Range Requests
    # Starlette 的 FileResponse 原生支持 Range Requests（206 Partial Content）
    response = FileResponse(
        path=str(file_path),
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
```

**关键设计点：**
- Starlette 的 `FileResponse` 内置支持 HTTP Range Requests，会自动解析 `Range` 请求头并返回 `206 Partial Content`
- CORS 头中必须包含 `Access-Control-Expose-Headers: Content-Range, Content-Length`，否则浏览器中的 geotiff.js 无法读取这些响应头
- `Cache-Control: public, max-age=3600` 允许浏览器缓存已加载的字节范围，减少重复请求

### 2. 后端：CORS 中间件（可选）

如果前端开发时使用 Vite dev server（端口不同于 FastAPI），需要在 FastAPI 中添加 CORS 中间件。生产环境中前端通过 FastAPI 的 StaticFiles 提供服务，同源无需 CORS。

```python
# app.py — 可选 CORS 中间件（开发环境）
from fastapi.middleware.cors import CORSMiddleware

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173"],  # Vite dev server
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["Content-Range", "Content-Length", "Accept-Ranges"],
)
```

### 3. 后端：静态文件服务更新

```python
# app.py — 更新 create_app 函数

def create_app(module_name, config=None, overrides=None, report_dir=None):
    app = FastAPI(title="CyLinter Web Review")
    # ... 现有代码 ...

    # 挂载 Vite 构建产物（优先级高于通用 /static/）
    dist_dir = _STATIC_DIR / "dist"
    if dist_dir.exists():
        app.mount("/static/dist", StaticFiles(directory=str(dist_dir)), name="dist")

    # 保留现有静态文件挂载
    app.mount("/static", StaticFiles(directory=str(_STATIC_DIR)), name="static")

    # ... 路由注册 ...
```

### 4. 前端：Vite 配置

```javascript
// frontend/vite.config.js
import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

export default defineConfig({
  plugins: [react()],
  base: '/static/dist/',
  build: {
    outDir: '../static/dist',
    emptyDirFirst: true,
  },
  server: {
    // 开发时代理 API 请求到 FastAPI
    proxy: {
      '/api': {
        target: 'http://127.0.0.1:8765',
        changeOrigin: true,
      },
    },
  },
});
```

### 5. 前端：npm 依赖

```json
{
  "name": "cylinter-selectrois-frontend",
  "private": true,
  "type": "module",
  "scripts": {
    "dev": "vite",
    "build": "vite build",
    "preview": "vite preview"
  },
  "dependencies": {
    "@hms-dbmi/viv": "^0.20.0",
    "@deck.gl-community/editable-layers": "^9.1.0",
    "@deck.gl/core": "~9.1.11",
    "@deck.gl/react": "~9.1.11",
    "@deck.gl/layers": "~9.1.11",
    "react": "^18.2.0",
    "react-dom": "^18.2.0"
  },
  "devDependencies": {
    "@vitejs/plugin-react": "^4.2.1",
    "vite": "^6.2.0"
  }
}
```

**版本选择理由：**
- `@hms-dbmi/viv: ^0.20.0` — 与本地 Viv 工作区版本一致（packages 版本为 0.20.0）
- `@deck.gl/core: ~9.1.11` — 与 Viv 的 `pnpm-workspace.yaml` catalog 中声明的版本一致
- `@deck.gl-community/editable-layers: ^9.1.0` — v9.x 系列与 deck.gl 9.x 兼容
- `react: ^18.2.0` — 与 Avivator 使用的 React 版本一致

### 6. 前端：React 入口

```jsx
// frontend/src/main.jsx
import React from 'react';
import ReactDOM from 'react-dom/client';
import App from './App';

ReactDOM.createRoot(document.getElementById('root')).render(
  <React.StrictMode>
    <App />
  </React.StrictMode>
);
```

### 7. 前端：App 顶层组件

`App.jsx` 是顶层状态管理中心，使用 React `useState` 和 `useCallback` 管理全局状态，通过 props 向下传递给子组件。

```jsx
// frontend/src/App.jsx
import React, { useState, useCallback, useEffect, useRef } from 'react';
import { loadOmeTiff, getDefaultInitialViewState } from '@hms-dbmi/viv';
import VivImageViewer from './components/VivImageViewer';
import ChannelControls from './components/ChannelControls';
import SampleSelector from './components/SampleSelector';
import ROISidebar from './components/ROISidebar';
import Toolbar from './components/Toolbar';
import { fetchSamples, fetchImageMetadata, fetchGeoJson, saveGeoJson, applyROIs } from './api';

export default function App() {
  // ── 样本状态 ──
  const [samples, setSamples] = useState([]);
  const [currentSample, setCurrentSample] = useState(null);

  // ── 图像状态 ──
  const [loader, setLoader] = useState(null);         // PixelSource[]
  const [metadata, setMetadata] = useState(null);      // OME-XML metadata
  const [channels, setChannels] = useState([]);        // 通道名称列表
  const [viewState, setViewState] = useState(null);    // deck.gl 视图状态
  const [isLoading, setIsLoading] = useState(false);
  const [loadError, setLoadError] = useState(null);

  // ── 通道显示状态 ──
  const [selections, setSelections] = useState([]);        // [{c, t:0, z:0}]
  const [contrastLimits, setContrastLimits] = useState([]); // [[min, max], ...]
  const [channelColors, setChannelColors] = useState([]);   // [[r,g,b], ...]
  const [channelsVisible, setChannelsVisible] = useState([]); // [bool, ...]

  // ── GeoJSON 状态 ──
  const [geojson, setGeojson] = useState({ type: 'FeatureCollection', features: [] });
  const [selectedFeatureIndexes, setSelectedFeatureIndexes] = useState([]);
  const [isDirty, setIsDirty] = useState(false);  // 是否有未保存的编辑

  // ── 编辑模式 ──
  const [editMode, setEditMode] = useState('view'); // 'view' | 'draw' | 'edit'

  // ── 视口尺寸 ──
  const [viewSize, setViewSize] = useState({ width: 800, height: 600 });

  // ... 事件处理函数和副作用 ...
}
```

**状态管理策略：**
- 使用 React `useState` 而非 zustand，因为本项目组件数量有限（~6 个），props drilling 深度可控
- `isDirty` 标志追踪未保存的编辑，用于样本切换时的确认提示
- `loader` 存储 Viv 的 `PixelSource[]`，由 `loadOmeTiff` 返回
- `selections`、`contrastLimits`、`channelColors`、`channelsVisible` 是 Viv 图层的核心 props，以数组形式管理多通道状态

### 8. 前端：useImageLoader Hook

```javascript
// frontend/src/hooks/useImageLoader.js
import { useState, useCallback } from 'react';
import { loadOmeTiff, getDefaultInitialViewState } from '@hms-dbmi/viv';

/**
 * 封装 Viv 的 loadOmeTiff 加载流程。
 *
 * 返回 { loader, metadata, isLoading, error, loadImage }
 *
 * loadImage(url) 调用 loadOmeTiff(url)，解析返回的 { data, metadata }，
 * 其中 data 是 PixelSource[]（多分辨率金字塔），metadata 是 OME-XML 元数据。
 */
export function useImageLoader() {
  const [loader, setLoader] = useState(null);
  const [metadata, setMetadata] = useState(null);
  const [isLoading, setIsLoading] = useState(false);
  const [error, setError] = useState(null);

  const loadImage = useCallback(async (url) => {
    setIsLoading(true);
    setError(null);
    try {
      const { data, metadata: meta } = await loadOmeTiff(url);
      setLoader(data);
      setMetadata(meta);
      return { data, metadata: meta };
    } catch (err) {
      setError(err.message || 'Failed to load image');
      setLoader(null);
      setMetadata(null);
      throw err;
    } finally {
      setIsLoading(false);
    }
  }, []);

  return { loader, metadata, isLoading, error, loadImage };
}
```

### 9. 前端：useGeoJson Hook

```javascript
// frontend/src/hooks/useGeoJson.js
import { useState, useCallback } from 'react';
import { fetchGeoJson, saveGeoJson as apiSaveGeoJson } from '../api';

/**
 * 封装 GeoJSON 的加载、编辑和保存逻辑。
 *
 * 核心不变量：
 * - geojson 始终是有效的 GeoJSON FeatureCollection
 * - 每次编辑操作（onEdit 回调）直接替换整个 FeatureCollection
 * - isDirty 标志追踪是否有未保存的编辑
 */
export function useGeoJson() {
  const [geojson, setGeojson] = useState({
    type: 'FeatureCollection',
    features: [],
  });
  const [isDirty, setIsDirty] = useState(false);
  const [isSaving, setIsSaving] = useState(false);

  const loadGeoJson = useCallback(async (sample) => {
    const data = await fetchGeoJson(sample);
    setGeojson(data);
    setIsDirty(false);
    return data;
  }, []);

  const updateGeoJson = useCallback((updatedData) => {
    setGeojson(updatedData);
    setIsDirty(true);
  }, []);

  const deleteFeature = useCallback((index) => {
    setGeojson(prev => ({
      ...prev,
      features: prev.features.filter((_, i) => i !== index),
    }));
    setIsDirty(true);
  }, []);

  const saveGeoJsonToServer = useCallback(async (sample) => {
    setIsSaving(true);
    try {
      await apiSaveGeoJson(sample, geojson);
      setIsDirty(false);
    } finally {
      setIsSaving(false);
    }
  }, [geojson]);

  return {
    geojson, isDirty, isSaving,
    loadGeoJson, updateGeoJson, deleteFeature, saveGeoJsonToServer,
  };
}
```

### 10. 前端：VivImageViewer 组件

```jsx
// frontend/src/components/VivImageViewer.jsx
import React, { useMemo } from 'react';
import { VivViewer, DetailView, DETAIL_VIEW_ID, getDefaultInitialViewState } from '@hms-dbmi/viv';
import {
  EditableGeoJsonLayer,
  DrawPolygonMode,
  ModifyMode,
  ViewMode,
} from '@deck.gl-community/editable-layers';

/**
 * 核心渲染组件：Viv 图像 + EditableGeoJsonLayer ROI 叠加。
 *
 * Props:
 * - loader: PixelSource[] (from loadOmeTiff)
 * - selections: [{c, t, z}, ...]
 * - contrastLimits: [[min, max], ...]
 * - channelColors: [[r, g, b], ...]
 * - channelsVisible: [bool, ...]
 * - viewSize: { width, height }
 * - viewState: deck.gl 视图状态对象
 * - onViewStateChange: 视图状态变更回调
 * - geojson: GeoJSON FeatureCollection
 * - editMode: 'view' | 'draw' | 'edit'
 * - selectedFeatureIndexes: number[]
 * - onEdit: EditableGeoJsonLayer onEdit 回调
 * - currentChannel: 当前通道名称（用于新 ROI 的 properties）
 */
export default function VivImageViewer({
  loader, selections, contrastLimits, channelColors, channelsVisible,
  viewSize, viewState, onViewStateChange,
  geojson, editMode, selectedFeatureIndexes, onEdit, currentChannel,
}) {
  // 映射编辑模式到 EditableGeoJsonLayer 的 mode 对象
  const mode = useMemo(() => {
    switch (editMode) {
      case 'draw': return DrawPolygonMode;
      case 'edit': return ModifyMode;
      default: return ViewMode;
    }
  }, [editMode]);

  // 创建 EditableGeoJsonLayer 实例
  const editableLayer = useMemo(() => new EditableGeoJsonLayer({
    id: 'roi-editable-layer',
    data: geojson,
    mode,
    selectedFeatureIndexes,
    onEdit: ({ updatedData, editType, editContext }) => {
      // 为新添加的 feature 设置 properties
      if (editType === 'addFeature' && editContext?.featureIndexes) {
        const newData = { ...updatedData };
        newData.features = updatedData.features.map((f, i) => {
          if (editContext.featureIndexes.includes(i) && !f.properties?.channel) {
            return {
              ...f,
              properties: {
                ...f.properties,
                channel: currentChannel || '',
                artifact_type: 'manual',
                detection_method: 'web_ui',
              },
            };
          }
          return f;
        });
        onEdit(newData);
      } else {
        onEdit(updatedData);
      }
    },
    // 样式配置
    getFillColor: (feature, { index }) =>
      selectedFeatureIndexes.includes(index)
        ? [233, 69, 96, 40]   // 选中：红色半透明
        : [52, 152, 219, 25], // 未选中：蓝色半透明
    getLineColor: (feature, { index }) =>
      selectedFeatureIndexes.includes(index)
        ? [233, 69, 96, 200]
        : [52, 152, 219, 180],
    getLineWidth: 2,
    editHandlePointRadiusScale: 6,
    editHandlePointRadiusMinPixels: 4,
    editHandlePointRadiusMaxPixels: 8,
  }), [geojson, mode, selectedFeatureIndexes, onEdit, currentChannel]);

  // 创建 DetailView
  const detailView = useMemo(() => new DetailView({
    id: DETAIL_VIEW_ID,
    height: viewSize.height,
    width: viewSize.width,
  }), [viewSize]);

  if (!loader) return null;

  return (
    <VivViewer
      views={[detailView]}
      layerProps={[{
        loader,
        selections,
        contrastLimits,
        colors: channelColors,
        channelsVisible,
      }]}
      viewStates={[{
        ...viewState,
        id: DETAIL_VIEW_ID,
      }]}
      onViewStateChange={onViewStateChange}
      deckProps={{
        layers: [editableLayer],
        controller: { doubleClickZoom: false },
      }}
    />
  );
}
```

**关键设计点：**
- `EditableGeoJsonLayer` 通过 `deckProps.layers` 传入 `VivViewer`，叠加在 Viv 的 `MultiscaleImageLayer` 之上
- `VivViewer` 内部的 `DeckGL` 组件会将 `deckProps.layers` 追加到自身渲染的图层列表末尾（参见 `VivViewer.jsx` 第 200 行的 `[...this._renderLayers(), ...deckProps.layers]`）
- `doubleClickZoom: false` 防止双击缩放与双击完成绘制冲突
- 新绘制的 feature 在 `onEdit` 回调中自动注入 `properties.channel`、`properties.detection_method` 等字段

### 11. 前端：ChannelControls 组件

```jsx
// frontend/src/components/ChannelControls.jsx

/**
 * 通道选择和对比度调整控件。
 *
 * 功能：
 * 1. 通道选择下拉菜单（从 API 获取通道列表）
 * 2. 对比度范围滑块（双滑块：min/max）
 * 3. 通道颜色选择器
 * 4. 多通道叠加开关
 *
 * Props:
 * - channels: string[] 通道名称列表
 * - selections: [{c, t, z}] 当前选中的通道
 * - contrastLimits: [[min, max]] 对比度范围
 * - channelColors: [[r, g, b]] 通道颜色
 * - channelsVisible: [bool] 通道可见性
 * - onSelectionChange: (selections) => void
 * - onContrastChange: (contrastLimits) => void
 * - onColorChange: (channelColors) => void
 * - onVisibilityChange: (channelsVisible) => void
 */
```

**通道管理策略：**
- 初始状态：加载样本时默认显示第一个通道，灰度颜色 `[255, 255, 255]`
- 多通道叠加：用户可添加多个通道到显示列表，每个通道独立的颜色和对比度
- 对比度范围：默认使用 `[0, 65535]`（16-bit 图像），用户可通过滑块调整
- 通道索引映射：通道名称通过 `/api/selectROIs/image/{sample}/__list__` 获取，通道索引 `c` 对应 OME-TIFF 中的通道维度

### 12. 前端：ROISidebar 组件

```jsx
// frontend/src/components/ROISidebar.jsx

/**
 * ROI 列表侧边栏。
 *
 * 显示当前样本的所有 ROI，支持选择、删除和定位。
 *
 * Props:
 * - geojson: GeoJSON FeatureCollection
 * - selectedFeatureIndexes: number[]
 * - onSelect: (indexes: number[]) => void
 * - onDelete: (index: number) => void
 * - onLocate: (index: number) => void  // 平移视图到 ROI 中心
 */
```

**ROI 定位逻辑：**
- 计算选中 ROI 的 bounding box 中心点 `[cx, cy]`
- 更新 `viewState.target` 为 `[cx, cy, 0]`，保持当前 zoom 不变

### 13. 前端：API 客户端

```javascript
// frontend/src/api.js

const API_BASE = '/api/selectROIs';

export async function fetchSamples() {
  const resp = await fetch(`${API_BASE}/samples`);
  if (!resp.ok) throw new Error(await getErrorDetail(resp));
  return resp.json();
}

export async function fetchImageMetadata(sample, channel = '__list__') {
  const resp = await fetch(`${API_BASE}/image/${encodeURIComponent(sample)}/${encodeURIComponent(channel)}`);
  if (!resp.ok) throw new Error(await getErrorDetail(resp));
  return resp.json();
}

export async function fetchGeoJson(sample) {
  const resp = await fetch(`${API_BASE}/geojson/${encodeURIComponent(sample)}`);
  if (!resp.ok) throw new Error(await getErrorDetail(resp));
  return resp.json();
}

export async function saveGeoJson(sample, geojson) {
  const resp = await fetch(`${API_BASE}/geojson/${encodeURIComponent(sample)}`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(geojson),
  });
  if (!resp.ok) throw new Error(await getErrorDetail(resp));
  return resp.json();
}

export async function applyROIs() {
  const resp = await fetch(`${API_BASE}/apply`, { method: 'POST' });
  if (!resp.ok) throw new Error(await getErrorDetail(resp));
  return resp.json();
}

/**
 * 构造 Viv loadOmeTiff 使用的 OME-TIFF URL。
 * Viv 的 geotiff.js 会对此 URL 发起 Range Requests。
 */
export function getTiffUrl(sample) {
  return `${API_BASE}/tiff/${encodeURIComponent(sample)}`;
}

async function getErrorDetail(resp) {
  try {
    const body = await resp.json();
    return body.detail || resp.statusText;
  } catch {
    return resp.statusText;
  }
}
```

### 14. 前端：Toolbar 组件

```jsx
// frontend/src/components/Toolbar.jsx

/**
 * 编辑模式切换工具栏。
 *
 * 三种模式：
 * - View (ViewMode): 仅查看，支持平移缩放
 * - Draw (DrawPolygonMode): 点击添加顶点绘制多边形
 * - Edit (ModifyMode): 拖动顶点修改已有多边形
 *
 * Props:
 * - editMode: 'view' | 'draw' | 'edit'
 * - onModeChange: (mode: string) => void
 * - onDeleteSelected: () => void
 * - onConfirmApply: () => void
 * - hasSelection: boolean
 * - isDirty: boolean
 * - isSaving: boolean
 */
```

### 15. 前端：selectROIs.html 更新

```html
<!-- static/selectROIs.html — 更新后 -->
<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>CyLinter — selectROIs Review</title>
</head>
<body>
    <div id="root"></div>
    <script type="module" src="/static/dist/assets/index.js"></script>
</body>
</html>
```

**注意：** 实际的 JS 文件名由 Vite 构建时生成（包含 hash），`selectROIs.html` 可以直接重定向到 `/static/dist/index.html`，或者在 Vite 配置中使用固定文件名。推荐方案是让 FastAPI 在 selectROIs 路由中直接返回 `dist/index.html` 的内容。


## 数据模型

### GeoJSON FeatureCollection 格式

前端和后端之间传输的 GeoJSON 数据遵循 RFC 7946 规范，使用像素坐标系：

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
        "coordinates": [
          [[100.5, 200.3], [300.1, 200.3], [300.1, 400.7], [100.5, 400.7], [100.5, 200.3]]
        ]
      }
    },
    {
      "type": "Feature",
      "properties": {
        "channel": "CD8",
        "artifact_type": "manual",
        "detection_method": "web_ui"
      },
      "geometry": {
        "type": "Polygon",
        "coordinates": [
          [[500.0, 100.0], [700.0, 150.0], [650.0, 350.0], [480.0, 300.0], [500.0, 100.0]]
        ]
      }
    }
  ]
}
```

**数据约束：**
- `type` 必须为 `"FeatureCollection"`
- 每个 Feature 的 `geometry.type` 必须为 `"Polygon"`
- 多边形坐标为 `[x, y]` 像素坐标数组，外环首尾相同（闭合环）
- `properties.channel` 为通道名称字符串
- `properties.detection_method` 为 `"auto"` 或 `"web_ui"`
- `properties.artifact_type` 为伪影类型描述字符串

### 前端状态模型

```typescript
// 类型定义（仅用于文档说明，实际代码使用 JSX 无 TypeScript）

interface AppState {
  // 样本
  samples: Array<{ name: string; has_geojson: boolean }>;
  currentSample: string | null;

  // 图像
  loader: PixelSource[] | null;  // Viv loadOmeTiff 返回的多分辨率数据源
  metadata: OmeXml | null;       // OME-XML 元数据
  channels: string[];            // 通道名称列表
  viewState: {                   // deck.gl OrthographicView 视图状态
    target: [number, number, number];  // [x, y, 0] 像素坐标
    zoom: number;                      // 缩放级别（负数表示缩小）
  } | null;
  isLoading: boolean;
  loadError: string | null;

  // 通道显示（数组索引对应显示列表中的通道）
  selections: Array<{ c: number; t: number; z: number }>;
  contrastLimits: Array<[number, number]>;
  channelColors: Array<[number, number, number]>;
  channelsVisible: boolean[];

  // GeoJSON ROI
  geojson: GeoJSON.FeatureCollection;
  selectedFeatureIndexes: number[];
  isDirty: boolean;

  // 编辑模式
  editMode: 'view' | 'draw' | 'edit';

  // 视口
  viewSize: { width: number; height: number };
}
```

### Viv 图层 Props 映射

| 前端状态 | Viv layerProps | 说明 |
|----------|---------------|------|
| `loader` | `loader` | `PixelSource[]`，多分辨率金字塔数据源 |
| `selections` | `selections` | `[{c, t, z}]`，选择哪些通道/时间点/z 层 |
| `contrastLimits` | `contrastLimits` | `[[min, max], ...]`，每个通道的对比度范围 |
| `channelColors` | `colors` | `[[r, g, b], ...]`，每个通道的显示颜色 |
| `channelsVisible` | `channelsVisible` | `[bool, ...]`，每个通道是否可见 |

### 图像加载流程

1. 用户选择样本 → 调用 `fetchImageMetadata(sample, '__list__')` 获取通道列表
2. 调用 `loadOmeTiff(getTiffUrl(sample))` → geotiff.js 发起 Range Requests 加载 OME-TIFF 头部
3. 返回 `{ data: PixelSource[], metadata: OmeXml }` → 存入 `loader` 和 `metadata`
4. 调用 `getDefaultInitialViewState(loader, viewSize)` → 计算初始 `viewState`（居中 + 适配缩放）
5. 设置默认通道：`selections: [{c: 0, t: 0, z: 0}]`，`contrastLimits: [[0, 65535]]`，`channelColors: [[255, 255, 255]]`
6. `VivViewer` 渲染 `DetailView` → `MultiscaleImageLayer` 按需加载瓦片

## 正确性属性

*属性（Property）是系统在所有有效执行中都应保持为真的特征或行为——本质上是对系统应做什么的形式化陈述。属性是人类可读规范与机器可验证正确性保证之间的桥梁。*

### 属性 1：HTTP Range Request 响应正确性

*对于任意*有效的文件大小 `N` 和有效的 Range 请求 `bytes=start-end`（其中 `0 <= start <= end < N`），OME-TIFF 文件服务端点返回的响应应满足：(a) 状态码为 206，(b) `Content-Range` 头为 `bytes start-end/N`，(c) 响应体长度为 `end - start + 1` 字节。

**验证需求：2.2**

### 属性 2：GeoJSON 往返一致性

*对于任意*有效的 GeoJSON FeatureCollection（包含任意数量的 Polygon Feature，每个 Feature 包含任意 `properties` 字段），经过 JSON 序列化→HTTP 传输→JSON 反序列化的往返流程后，(a) `features` 数组中每个 Feature 的 `geometry.coordinates` 数值精度损失不超过 1e-6，(b) 每个 Feature 的 `properties` 字段（包括 `channel`、`artifact_type`、`detection_method`）完全保留。

**验证需求：9.1, 9.2**

### 属性 3：GeoJSON 状态操作不变量

*对于任意*初始 GeoJSON FeatureCollection 和任意操作序列（添加 Feature、删除 Feature），执行操作后的 `features.length` 应等于初始长度加上添加次数减去删除次数，且每个被添加的 Feature 应存在于结果中，每个被删除的 Feature 应不存在于结果中。

**验证需求：5.5, 5.7, 6.2**

### 属性 4：新 ROI 创建正确性

*对于任意*有效的多边形顶点序列（至少 3 个不同的 `[x, y]` 坐标点）和任意通道名称，创建的 GeoJSON Feature 应满足：(a) `geometry.type` 为 `"Polygon"`，(b) `geometry.coordinates[0]` 的首尾坐标相同（闭合环），(c) `properties.channel` 等于传入的通道名称，(d) `properties.detection_method` 为 `"web_ui"`。

**验证需求：5.8, 9.3**

## 错误处理

### 后端错误处理

| 场景 | HTTP 状态码 | 处理策略 |
|------|------------|----------|
| 请求的样本名称不存在 | 404 | 返回 `{"detail": "Sample 'xxx' not found"}` |
| OME-TIFF 文件不存在 | 404 | 返回 `{"detail": "TIFF file not found: ..."}` |
| Range 请求超出文件范围 | 416 | Starlette FileResponse 自动处理，返回 `416 Range Not Satisfiable` |
| GeoJSON 格式无效 | 422 | 返回 `{"detail": "GeoJSON type must be 'FeatureCollection'"}` |
| apply 过滤失败 | 500 | 返回 `{"detail": "Failed to apply ROI filtering: ..."}` |
| 图像元数据读取失败 | 500 | 返回 `{"detail": "Failed to read image metadata: ..."}` |

### 前端错误处理

| 场景 | 处理策略 |
|------|----------|
| `loadOmeTiff` 加载失败（网络错误、格式不支持） | 显示错误提示面板，包含错误信息和建议（检查网络连接、确认文件格式） |
| API 请求失败（4xx/5xx） | 显示 toast 通知，包含后端返回的 `detail` 信息 |
| GeoJSON 保存失败 | 显示错误 toast，保留用户的编辑状态不丢失（`isDirty` 保持 `true`） |
| apply 调用失败 | 显示错误 toast，GeoJSON 已保存成功的状态不回滚 |
| 图像加载中用户切换样本 | 取消当前加载（通过 AbortController），开始新样本的加载 |
| 用户切换样本时有未保存的编辑 | 弹出确认对话框："有未保存的 ROI 编辑，是否保存？"（保存/放弃/取消） |
| 空 FeatureCollection | 正常处理，侧边栏显示"No ROIs"，EditableGeoJsonLayer 渲染空数据 |
| 浏览器不支持 WebGL | 显示降级提示，建议使用 Chrome/Firefox 最新版本 |

### 加载状态管理

```
初始状态 → 加载样本列表 → 选择样本 → 加载图像（显示 spinner）
                                    ↓
                              加载 GeoJSON
                                    ↓
                              渲染完成（隐藏 spinner）
```

- 图像加载期间显示全屏 spinner 覆盖层
- API 请求使用 `AbortController` 支持取消
- 错误状态显示在视口中央，包含"重试"按钮

## 测试策略

### 双重测试方法

本项目采用**单元测试 + 属性测试**的双重测试策略：

- **单元测试（Vitest）**：验证具体示例、边界条件和错误处理
- **属性测试（fast-check）**：验证跨所有输入的通用属性

两者互补：单元测试捕获具体 bug，属性测试验证通用正确性。

### 属性测试配置

- **测试库**：[fast-check](https://github.com/dubzzz/fast-check)（JavaScript/TypeScript 生态中最成熟的属性测试库）
- **测试运行器**：[Vitest](https://vitest.dev/)（与 Vite 生态一致）
- **最小迭代次数**：每个属性测试 100 次迭代
- **标签格式**：`Feature: viv-deckgl-selectrois, Property {number}: {property_text}`
- **每个正确性属性对应一个属性测试**

### 属性测试

| 属性 | 测试描述 | 生成器策略 |
|------|----------|-----------|
| 属性 1 | Range Request 响应正确性 | 生成随机文件大小 N 和有效的 (start, end) 对，验证 FileResponse 的 Range 处理逻辑 |
| 属性 2 | GeoJSON 往返一致性 | 生成随机 FeatureCollection（随机坐标、随机 properties），执行 JSON.stringify → JSON.parse 往返，验证坐标精度和 properties 保留 |
| 属性 3 | GeoJSON 状态操作不变量 | 生成随机初始 FeatureCollection 和随机操作序列（add/delete），执行操作后验证 features.length 和内容一致性 |
| 属性 4 | 新 ROI 创建正确性 | 生成随机顶点序列和通道名称，调用 ROI 创建函数，验证 RFC 7946 合规性和 properties 设置 |

### 单元测试

| 模块/组件 | 测试重点 |
|-----------|----------|
| `/api/selectROIs/tiff/{sample}` | 有效样本返回 200/206、无效样本返回 404、CORS 头正确、Content-Type 正确 |
| `/api/selectROIs/geojson/{sample}` POST | 有效 GeoJSON 保存成功、无效格式返回 422、不存在的样本返回 404 |
| `useImageLoader` hook | 加载成功设置 loader/metadata、加载失败设置 error、isLoading 状态正确 |
| `useGeoJson` hook | 加载/更新/删除操作、isDirty 标志、空 FeatureCollection 处理 |
| `VivImageViewer` | 编辑模式映射（view→ViewMode, draw→DrawPolygonMode, edit→ModifyMode） |
| `ROISidebar` | ROI 列表渲染数量与 features.length 一致、选择/删除回调 |
| `ChannelControls` | 通道切换更新 selections、对比度滑块更新 contrastLimits |
| `api.js` | URL 编码、错误处理、getTiffUrl 格式 |

### 集成测试

| 测试场景 | 描述 |
|----------|------|
| 端到端样本加载 | 启动 FastAPI → 访问 selectROIs 页面 → 选择样本 → 验证图像渲染和 GeoJSON 加载 |
| ROI 编辑保存流程 | 绘制 ROI → 保存 → 验证后端 GeoJSON 文件内容 → apply → 验证过滤结果 |
| 样本切换 | 切换样本 → 验证图像和 GeoJSON 正确更新 → 验证未保存编辑提示 |
| Vite 构建产物 | 执行 `npm run build` → 验证 `static/dist/` 目录包含 index.html 和 JS/CSS 资源 |

### 后端测试（pytest）

属性 1（Range Request 响应正确性）使用 Python 的 `hypothesis` 库测试：

```python
# 测试 Range Request 处理逻辑
from hypothesis import given, strategies as st

@given(
    file_size=st.integers(min_value=1, max_value=10_000_000),
    start=st.integers(min_value=0),
)
def test_range_request_correctness(file_size, start):
    """Feature: viv-deckgl-selectrois, Property 1: Range Request 响应正确性"""
    end = min(start + st.integers(min_value=0, max_value=file_size).example(), file_size - 1)
    # ... 验证 Content-Range 计算 ...
```

### 前端测试（Vitest + fast-check）

属性 2-4 使用 JavaScript 的 `fast-check` 库测试：

```javascript
// 测试 GeoJSON 往返一致性
import fc from 'fast-check';

test('Feature: viv-deckgl-selectrois, Property 2: GeoJSON 往返一致性', () => {
  fc.assert(
    fc.property(
      arbitraryFeatureCollection(),
      (geojson) => {
        const serialized = JSON.stringify(geojson);
        const deserialized = JSON.parse(serialized);
        // 验证坐标精度和 properties 保留
        // ...
      }
    ),
    { numRuns: 100 }
  );
});
```
