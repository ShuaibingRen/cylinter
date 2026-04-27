import React, { useState, useCallback, useEffect, useRef } from 'react';
import { getDefaultInitialViewState } from '@hms-dbmi/viv';
import VivImageViewer from './components/VivImageViewer';
import ChannelControls from './components/ChannelControls';
import SampleSelector from './components/SampleSelector';
import ROISidebar, { getBoundingBoxCenter } from './components/ROISidebar';
import Toolbar from './components/Toolbar';
import { useImageLoader } from './hooks/useImageLoader';
import { useGeoJson } from './hooks/useGeoJson';
import { fetchSamples, fetchImageMetadata, getTiffUrl, saveGeoJson } from './api';
import './App.css';

/**
 * App 顶层状态管理组件。
 *
 * 管理全局状态：样本列表、当前样本、图像 loader/metadata、通道显示参数、
 * GeoJSON、编辑模式、视口尺寸。
 *
 * 集成所有子组件：VivImageViewer、ChannelControls、SampleSelector、ROISidebar、Toolbar
 *
 * Validates: Requirements 3.1, 3.2, 3.3, 3.4, 3.5, 7.2, 7.3
 */

// 暗色主题样式
const styles = {
  root: {
    display: 'flex',
    flexDirection: 'column',
    height: '100vh',
    width: '100vw',
    backgroundColor: '#1a1a2e',
    color: '#e0e0e0',
    fontFamily: '-apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif',
    overflow: 'hidden',
  },
  topBar: {
    display: 'flex',
    alignItems: 'center',
    gap: '12px',
    padding: '8px 12px',
    backgroundColor: '#16213e',
    borderBottom: '1px solid #2a2a4a',
    flexShrink: 0,
  },
  topBarTitle: {
    color: '#e94560',
    fontSize: '14px',
    fontWeight: '700',
    margin: 0,
    whiteSpace: 'nowrap',
  },
  topBarSampleSelector: {
    flex: 1,
    maxWidth: '320px',
  },
  mainArea: {
    display: 'flex',
    flex: 1,
    overflow: 'hidden',
  },
  leftSidebar: {
    width: '260px',
    flexShrink: 0,
    display: 'flex',
    flexDirection: 'column',
    gap: '8px',
    padding: '8px',
    overflowY: 'auto',
    borderRight: '1px solid #2a2a4a',
  },
  viewportContainer: {
    flex: 1,
    position: 'relative',
    overflow: 'hidden',
  },
  rightSidebar: {
    width: '240px',
    flexShrink: 0,
    display: 'flex',
    flexDirection: 'column',
    gap: '8px',
    padding: '8px',
    overflowY: 'auto',
    borderLeft: '1px solid #2a2a4a',
  },
  statusBar: {
    display: 'flex',
    alignItems: 'center',
    gap: '16px',
    padding: '4px 12px',
    backgroundColor: '#16213e',
    borderTop: '1px solid #2a2a4a',
    fontSize: '11px',
    color: '#999',
    flexShrink: 0,
  },
  statusItem: {
    whiteSpace: 'nowrap',
  },
  // 加载指示器
  loadingOverlay: {
    position: 'absolute',
    top: 0,
    left: 0,
    right: 0,
    bottom: 0,
    display: 'flex',
    flexDirection: 'column',
    alignItems: 'center',
    justifyContent: 'center',
    backgroundColor: 'rgba(26, 26, 46, 0.85)',
    zIndex: 10,
  },
  spinner: {
    width: '40px',
    height: '40px',
    border: '3px solid #2a2a4a',
    borderTopColor: '#e94560',
    borderRadius: '50%',
    animation: 'spin 0.8s linear infinite',
  },
  loadingText: {
    marginTop: '12px',
    color: '#e0e0e0',
    fontSize: '13px',
  },
  // 错误提示
  errorOverlay: {
    position: 'absolute',
    top: 0,
    left: 0,
    right: 0,
    bottom: 0,
    display: 'flex',
    flexDirection: 'column',
    alignItems: 'center',
    justifyContent: 'center',
    backgroundColor: 'rgba(26, 26, 46, 0.9)',
    zIndex: 10,
  },
  errorIcon: {
    fontSize: '36px',
    marginBottom: '12px',
  },
  errorMessage: {
    color: '#e94560',
    fontSize: '14px',
    maxWidth: '400px',
    textAlign: 'center',
    marginBottom: '16px',
    lineHeight: 1.5,
  },
  retryButton: {
    backgroundColor: '#e94560',
    color: '#fff',
    border: 'none',
    borderRadius: '4px',
    padding: '8px 20px',
    fontSize: '13px',
    cursor: 'pointer',
  },
  // 空状态
  emptyViewport: {
    position: 'absolute',
    top: 0,
    left: 0,
    right: 0,
    bottom: 0,
    display: 'flex',
    alignItems: 'center',
    justifyContent: 'center',
    color: '#666',
    fontSize: '14px',
  },
  // Toast 通知
  toast: {
    position: 'fixed',
    bottom: '40px',
    left: '50%',
    transform: 'translateX(-50%)',
    padding: '10px 20px',
    borderRadius: '6px',
    fontSize: '13px',
    zIndex: 100,
    maxWidth: '500px',
    textAlign: 'center',
  },
  toastSuccess: {
    backgroundColor: '#1a3a2e',
    color: '#4caf50',
    border: '1px solid #4caf50',
  },
  toastError: {
    backgroundColor: '#3a1a1e',
    color: '#e94560',
    border: '1px solid #e94560',
  },
};

export default function App() {
  // ── 样本状态 ──
  const [samples, setSamples] = useState([]);
  const [currentSample, setCurrentSample] = useState(null);

  // ── 图像加载（通过 useImageLoader hook）──
  const { loader, metadata, isLoading, error: loadError, loadingProgress, loadImage } = useImageLoader();

  // ── 通道信息 ──
  const [channels, setChannels] = useState([]);

  // ── 视图状态 ──
  const [viewState, setViewState] = useState(null);

  // ── 通道显示状态 ──
  const [selections, setSelections] = useState([]);
  const [contrastLimits, setContrastLimits] = useState([]);
  const [channelColors, setChannelColors] = useState([]);
  const [channelsVisible, setChannelsVisible] = useState([]);

  // ── GeoJSON 状态（通过 useGeoJson hook）──
  const {
    geojson, isDirty, isSaving,
    loadGeoJson, updateGeoJson, deleteFeature, saveGeoJsonToServer,
  } = useGeoJson();

  // ── 选中的 ROI ──
  const [selectedFeatureIndexes, setSelectedFeatureIndexes] = useState([]);

  // ── 编辑模式 ──
  const [editMode, setEditMode] = useState('view');

  // ── ROI 可见性 ──
  const [roiVisible, setRoiVisible] = useState(true);

  // ── 视口尺寸 ──
  const [viewSize, setViewSize] = useState({ width: 800, height: 600 });
  const viewportRef = useRef(null);

  // ── 鼠标像素坐标 ──
  const [mousePosition, setMousePosition] = useState(null);

  // ── Toast 通知 ──
  const [toast, setToast] = useState(null);
  const toastTimerRef = useRef(null);

  // ── AbortController 用于取消进行中的加载 ──
  const abortControllerRef = useRef(null);

  // ── 显示 toast 通知 ──
  const showToast = useCallback((message, type = 'success') => {
    if (toastTimerRef.current) clearTimeout(toastTimerRef.current);
    setToast({ message, type });
    toastTimerRef.current = setTimeout(() => setToast(null), 4000);
  }, []);

  // ── 初始化：加载样本列表 ──
  useEffect(() => {
    let cancelled = false;
    fetchSamples()
      .then((data) => {
        if (cancelled) return;
        // API 返回 { samples: [...] }，需要解包
        const sampleList = data.samples || data || [];
        console.log('[App] fetchSamples result:', data);
        console.log('[App] sampleList:', sampleList);
        setSamples(sampleList);
        // 自动选择第一个样本
        if (sampleList.length > 0) {
          handleSampleChange(sampleList[0].name);
        }
      })
      .catch((err) => {
        if (!cancelled) showToast(`Failed to load samples: ${err.message}`, 'error');
      });
    return () => { cancelled = true; };
  }, [showToast]); // eslint-disable-line react-hooks/exhaustive-deps

  // ── 视口尺寸监听（ResizeObserver）──
  useEffect(() => {
    const el = viewportRef.current;
    if (!el) return;

    const observer = new ResizeObserver((entries) => {
      for (const entry of entries) {
        const { width, height } = entry.contentRect;
        if (width > 0 && height > 0) {
          setViewSize({ width: Math.floor(width), height: Math.floor(height) });
        }
      }
    });
    observer.observe(el);
    return () => observer.disconnect();
  }, []);

  // ── 样本切换流程 ──
  const handleSampleChange = useCallback(async (sampleName) => {
    // 取消进行中的加载
    if (abortControllerRef.current) {
      abortControllerRef.current.abort();
    }
    const controller = new AbortController();
    abortControllerRef.current = controller;

    setCurrentSample(sampleName);
    setSelectedFeatureIndexes([]);
    setEditMode('view');
    setMousePosition(null);

    try {
      // 1. 加载通道列表
      const meta = await fetchImageMetadata(sampleName);
      if (controller.signal.aborted) return;
      const channelNames = meta.all_channels || meta.channels || [];
      console.log('[App] fetchImageMetadata result:', meta);
      console.log('[App] channelNames:', channelNames);
      setChannels(channelNames);

      // 2. loadOmeTiff 加载图像
      const tiffUrl = getTiffUrl(sampleName);
      console.log('[App] loading TIFF from:', tiffUrl);
      const { data: loaderData } = await loadImage(tiffUrl);
      if (controller.signal.aborted) return;
      console.log('[App] loadImage success, loaderData levels:', loaderData?.length);

      // 3. getDefaultInitialViewState 计算初始视图
      const initialViewState = getDefaultInitialViewState(
        loaderData,
        viewSize,
      );
      console.log('[App] initialViewState:', initialViewState);
      setViewState(initialViewState);

      // 4. 设置默认通道显示（第一个通道，灰度）
      if (channelNames.length > 0) {
        console.log('[App] Setting selections for channel 0, channelNames.length:', channelNames.length);
        setSelections([{ c: 0, t: 0, z: 0 }]);
        setContrastLimits([[0, 65535]]);
        setChannelColors([[255, 255, 255]]);
        setChannelsVisible([true]);
      } else {
        console.warn('[App] No channels found! selections will be empty.');
        setSelections([]);
        setContrastLimits([]);
        setChannelColors([]);
        setChannelsVisible([]);
      }

      // 5. 加载 GeoJSON
      try {
        await loadGeoJson(sampleName);
      } catch {
        // GeoJSON 加载失败不阻塞图像显示，显示空 ROI 列表
        if (!controller.signal.aborted) {
          showToast('No existing GeoJSON found, starting with empty ROIs', 'success');
        }
      }
    } catch (err) {
      if (!controller.signal.aborted) {
        // loadImage 内部已设置 loadError 状态
        showToast(`Failed to load sample: ${err.message}`, 'error');
      }
    }
  }, [loadImage, loadGeoJson, viewSize, showToast]);

  // ── 重试加载当前样本 ──
  const handleRetry = useCallback(() => {
    if (currentSample) {
      handleSampleChange(currentSample);
    }
  }, [currentSample, handleSampleChange]);

  // ── 视图状态变更 ──
  const handleViewStateChange = useCallback(({ viewState: newViewState }) => {
    setViewState(newViewState);
  }, []);

  // ── GeoJSON 编辑回调（来自 VivImageViewer 的 EditableGeoJsonLayer）──
  const handleEdit = useCallback((updatedData) => {
    updateGeoJson(updatedData);
  }, [updateGeoJson]);

  // ── 删除选中的 ROI ──
  const handleDeleteSelected = useCallback(() => {
    if (selectedFeatureIndexes.length > 0) {
      // 从最大索引开始删除，避免索引偏移
      const sorted = [...selectedFeatureIndexes].sort((a, b) => b - a);
      for (const idx of sorted) {
        deleteFeature(idx);
      }
      setSelectedFeatureIndexes([]);
    }
  }, [selectedFeatureIndexes, deleteFeature]);

  // ── 定位 ROI（平移视图到 bounding box 中心）──
  const handleLocateROI = useCallback((index) => {
    const feature = geojson?.features?.[index];
    if (!feature) return;

    const center = getBoundingBoxCenter(feature);
    if (center) {
      setViewState((prev) => ({
        ...prev,
        target: [center[0], center[1], 0],
      }));
    }
  }, [geojson]);

  // ── 保存 GeoJSON ──
  const handleSave = useCallback(async () => {
    if (!currentSample || !isDirty) return;

    try {
      await saveGeoJsonToServer(currentSample);
      showToast('GeoJSON saved successfully', 'success');
    } catch (saveErr) {
      showToast(`Failed to save GeoJSON: ${saveErr.message}`, 'error');
    }
  }, [currentSample, isDirty, saveGeoJsonToServer, showToast]);

  // ── 鼠标移动追踪像素坐标 ──
  const handleMouseMove = useCallback((e) => {
    const el = viewportRef.current;
    if (!el || !viewState) return;

    const rect = el.getBoundingClientRect();
    const screenX = e.clientX - rect.left;
    const screenY = e.clientY - rect.top;

    // 将屏幕坐标转换为像素坐标
    const zoom = viewState.zoom || 0;
    const scale = Math.pow(2, zoom);
    const target = viewState.target || [0, 0, 0];

    const pixelX = (screenX - viewSize.width / 2) / scale + target[0];
    const pixelY = (screenY - viewSize.height / 2) / scale + target[1];

    setMousePosition({ x: Math.round(pixelX), y: Math.round(pixelY) });
  }, [viewState, viewSize]);

  const handleMouseLeave = useCallback(() => {
    setMousePosition(null);
  }, []);

  // ── 获取当前通道名称（用于新 ROI 的 properties.channel）──
  const currentChannelName = selections.length > 0 && channels.length > 0
    ? channels[selections[0].c] || ''
    : '';

  // ── 获取图像尺寸信息 ──
  const imageDimensions = loader
    ? (() => {
        const shape = loader[0]?.shape;
        if (shape && shape.length >= 2) {
          const h = shape[shape.length - 2];
          const w = shape[shape.length - 1];
          return `${w}×${h}`;
        }
        return null;
      })()
    : null;

  return (
    <div style={styles.root}>
      {/* ── 顶栏 ── */}
      <div style={styles.topBar}>
        <h1 style={styles.topBarTitle}>CyLinter — selectROIs</h1>
        <div style={styles.topBarSampleSelector}>
          <SampleSelector
            samples={samples}
            currentSample={currentSample}
            isDirty={isDirty}
            onSampleChange={handleSampleChange}
          />
        </div>
      </div>

      {/* ── 主区域 ── */}
      <div style={styles.mainArea}>
        {/* 左侧边栏：通道控制 + 工具栏 */}
        <div style={styles.leftSidebar}>
          <ChannelControls
            channels={channels}
            selections={selections}
            contrastLimits={contrastLimits}
            channelColors={channelColors}
            channelsVisible={channelsVisible}
            onSelectionChange={setSelections}
            onContrastChange={setContrastLimits}
            onColorChange={setChannelColors}
            onVisibilityChange={setChannelsVisible}
          />
          <Toolbar
            editMode={editMode}
            onModeChange={setEditMode}
            onDeleteSelected={handleDeleteSelected}
            onSave={handleSave}
            hasSelection={selectedFeatureIndexes.length > 0}
            isDirty={isDirty}
            isSaving={isSaving}
            roiVisible={roiVisible}
            onToggleRoiVisible={() => setRoiVisible(v => !v)}
          />
        </div>

        {/* 主视口区域 */}
        <div
          ref={viewportRef}
          style={styles.viewportContainer}
          onMouseMove={handleMouseMove}
          onMouseLeave={handleMouseLeave}
        >
          {/* Viv 图像渲染 */}
          {loader && viewState && (
            <VivImageViewer
              loader={loader}
              selections={selections}
              contrastLimits={contrastLimits}
              channelColors={channelColors}
              channelsVisible={channelsVisible}
              viewSize={viewSize}
              viewState={viewState}
              onViewStateChange={handleViewStateChange}
              geojson={geojson}
              editMode={editMode}
              selectedFeatureIndexes={selectedFeatureIndexes}
              onEdit={handleEdit}
              currentChannel={currentChannelName}
              roiVisible={roiVisible}
            />
          )}

          {/* 空状态提示 */}
          {!loader && !isLoading && !loadError && (
            <div style={styles.emptyViewport}>
              Select a sample to begin
            </div>
          )}

          {/* 加载指示器 */}
          {isLoading && (
            <div style={styles.loadingOverlay}>
              <div style={styles.spinner} />
              <div style={styles.loadingText}>
                {loadingProgress || 'Loading image...'}
              </div>
            </div>
          )}

          {/* 错误提示 + 重试按钮 */}
          {loadError && !isLoading && (
            <div style={styles.errorOverlay}>
              <div style={styles.errorIcon}>⚠</div>
              <div style={styles.errorMessage}>{loadError}</div>
              <button style={styles.retryButton} onClick={handleRetry}>
                Retry
              </button>
            </div>
          )}
        </div>

        {/* 右侧边栏：ROI 列表 */}
        <div style={styles.rightSidebar}>
          <ROISidebar
            geojson={geojson}
            selectedFeatureIndexes={selectedFeatureIndexes}
            onSelect={setSelectedFeatureIndexes}
            onDelete={deleteFeature}
            onLocate={handleLocateROI}
          />
        </div>
      </div>

      {/* ── 状态栏 ── */}
      <div style={styles.statusBar}>
        <span style={styles.statusItem}>
          Sample: {currentSample || '—'}
        </span>
        <span style={styles.statusItem}>
          Channel: {currentChannelName || '—'}
        </span>
        {imageDimensions && (
          <span style={styles.statusItem}>
            Size: {imageDimensions}
          </span>
        )}
        <span style={styles.statusItem}>
          Pos: {mousePosition ? `${mousePosition.x}, ${mousePosition.y}` : '—, —'}
        </span>
        <span style={styles.statusItem}>
          ROIs: {geojson?.features?.length || 0}
        </span>
      </div>

      {/* ── Toast 通知 ── */}
      {toast && (
        <div
          style={{
            ...styles.toast,
            ...(toast.type === 'error' ? styles.toastError : styles.toastSuccess),
          }}
          role="alert"
        >
          {toast.message}
        </div>
      )}
    </div>
  );
}
