import React, { useCallback } from 'react';

/**
 * ROI 列表侧边栏组件。
 *
 * 显示当前样本的所有 ROI，支持选择、删除和定位。
 *
 * 功能：
 * 1. 列出所有 ROI：编号（1-indexed）、关联通道、检测方法（auto/web_ui）
 * 2. 点击 ROI 项选中并高亮
 * 3. 每个 ROI 提供删除按钮
 * 4. 每个 ROI 提供定位按钮（平移视图到 ROI bounding box 中心）
 * 5. 空 FeatureCollection 时显示 "No ROIs" 提示
 *
 * Props:
 * - geojson: GeoJSON FeatureCollection
 * - selectedFeatureIndexes: number[]
 * - onSelect: (indexes: number[]) => void
 * - onDelete: (index: number) => void
 * - onLocate: (index: number) => void
 *
 * Validates: Requirements 5.5, 5.6, 5.7, 9.4
 */

// 暗色主题样式（与 ChannelControls、SampleSelector 一致）
const styles = {
  panel: {
    backgroundColor: '#16213e',
    borderRadius: '6px',
    padding: '12px',
    display: 'flex',
    flexDirection: 'column',
    gap: '8px',
  },
  title: {
    color: '#e0e0e0',
    fontSize: '13px',
    fontWeight: '600',
    margin: 0,
  },
  list: {
    display: 'flex',
    flexDirection: 'column',
    gap: '4px',
    maxHeight: '400px',
    overflowY: 'auto',
  },
  item: {
    backgroundColor: '#1a1a2e',
    borderRadius: '4px',
    padding: '8px 10px',
    display: 'flex',
    alignItems: 'center',
    gap: '8px',
    cursor: 'pointer',
    border: '1px solid transparent',
    transition: 'background-color 0.15s, border-color 0.15s',
  },
  itemSelected: {
    backgroundColor: '#2a1a2e',
    border: '1px solid #e94560',
  },
  itemInfo: {
    flex: 1,
    minWidth: 0,
    display: 'flex',
    flexDirection: 'column',
    gap: '2px',
  },
  roiNumber: {
    color: '#e0e0e0',
    fontSize: '12px',
    fontWeight: '600',
  },
  roiDetail: {
    color: '#999',
    fontSize: '11px',
    overflow: 'hidden',
    textOverflow: 'ellipsis',
    whiteSpace: 'nowrap',
  },
  badge: {
    display: 'inline-block',
    fontSize: '10px',
    padding: '1px 5px',
    borderRadius: '3px',
    fontWeight: '500',
    marginLeft: '4px',
  },
  badgeAuto: {
    backgroundColor: '#1a3a5c',
    color: '#5dade2',
  },
  badgeWebUi: {
    backgroundColor: '#3a1a2e',
    color: '#e94560',
  },
  actions: {
    display: 'flex',
    gap: '4px',
    flexShrink: 0,
  },
  actionButton: {
    backgroundColor: 'transparent',
    color: '#888',
    border: 'none',
    cursor: 'pointer',
    fontSize: '14px',
    padding: '2px 4px',
    lineHeight: 1,
    borderRadius: '3px',
  },
  emptyText: {
    color: '#666',
    fontSize: '12px',
    textAlign: 'center',
    padding: '16px 0',
  },
};

/**
 * 计算 GeoJSON Polygon 的 bounding box 中心点 [cx, cy]。
 * 遍历外环坐标，取 x/y 的 min/max 后求中点。
 */
function getBoundingBoxCenter(feature) {
  const coords = feature?.geometry?.coordinates?.[0];
  if (!coords || coords.length === 0) return null;

  let minX = Infinity;
  let minY = Infinity;
  let maxX = -Infinity;
  let maxY = -Infinity;

  for (const [x, y] of coords) {
    if (x < minX) minX = x;
    if (x > maxX) maxX = x;
    if (y < minY) minY = y;
    if (y > maxY) maxY = y;
  }

  return [(minX + maxX) / 2, (minY + maxY) / 2];
}

/**
 * 获取检测方法的显示标签和样式
 */
function getMethodBadge(method) {
  if (method === 'auto') {
    return { label: 'auto', style: { ...styles.badge, ...styles.badgeAuto } };
  }
  return { label: 'web_ui', style: { ...styles.badge, ...styles.badgeWebUi } };
}

export default function ROISidebar({
  geojson,
  selectedFeatureIndexes,
  onSelect,
  onDelete,
  onLocate,
}) {
  const features = geojson?.features || [];

  /**
   * 点击 ROI 项：选中该 ROI 并调用 onLocate 平移视图到 bounding box 中心
   */
  const handleItemClick = useCallback(
    (index) => {
      onSelect([index]);
      onLocate(index);
    },
    [onSelect, onLocate]
  );

  /**
   * 删除按钮点击：阻止事件冒泡，调用 onDelete
   */
  const handleDelete = useCallback(
    (e, index) => {
      e.stopPropagation();
      onDelete(index);
    },
    [onDelete]
  );

  /**
   * 定位按钮点击：阻止事件冒泡，选中并定位
   */
  const handleLocate = useCallback(
    (e, index) => {
      e.stopPropagation();
      onSelect([index]);
      onLocate(index);
    },
    [onSelect, onLocate]
  );

  return (
    <div style={styles.panel} aria-label="ROI list sidebar">
      <h3 style={styles.title}>ROIs ({features.length})</h3>

      {features.length === 0 ? (
        <div style={styles.emptyText} aria-live="polite">
          No ROIs
        </div>
      ) : (
        <div style={styles.list} role="list" aria-label="ROI list">
          {features.map((feature, index) => {
            const isSelected = selectedFeatureIndexes.includes(index);
            const channel = feature.properties?.channel || '—';
            const method = feature.properties?.detection_method || 'web_ui';
            const { label: methodLabel, style: methodStyle } =
              getMethodBadge(method);

            return (
              <div
                key={index}
                role="listitem"
                style={{
                  ...styles.item,
                  ...(isSelected ? styles.itemSelected : {}),
                }}
                onClick={() => handleItemClick(index)}
                aria-label={`ROI ${index + 1}, channel ${channel}, method ${methodLabel}`}
                aria-selected={isSelected}
              >
                <div style={styles.itemInfo}>
                  <span style={styles.roiNumber}>
                    ROI {index + 1}
                    <span style={methodStyle}>{methodLabel}</span>
                  </span>
                  <span style={styles.roiDetail} title={channel}>
                    {channel}
                  </span>
                </div>

                <div style={styles.actions}>
                  <button
                    style={styles.actionButton}
                    onClick={(e) => handleLocate(e, index)}
                    title={`Locate ROI ${index + 1}`}
                    aria-label={`Locate ROI ${index + 1}`}
                  >
                    ⌖
                  </button>
                  <button
                    style={styles.actionButton}
                    onClick={(e) => handleDelete(e, index)}
                    title={`Delete ROI ${index + 1}`}
                    aria-label={`Delete ROI ${index + 1}`}
                  >
                    ✕
                  </button>
                </div>
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}

// 导出工具函数供外部使用（App.jsx 中 onLocate 回调需要计算中心点）
export { getBoundingBoxCenter };
