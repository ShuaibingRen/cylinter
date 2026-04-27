import React, { useCallback } from 'react';

/**
 * 样本选择下拉菜单组件。
 *
 * 功能：
 * 1. 下拉菜单列出所有样本，标记已有 GeoJSON 的样本（● 指示符）
 * 2. 切换样本时触发图像和 GeoJSON 重新加载
 * 3. 切换前检查 isDirty，如有未保存编辑则弹出确认对话框
 *
 * Props:
 * - samples: Array<{ name: string; has_geojson: boolean }> — 样本列表
 * - currentSample: string | null — 当前选中的样本
 * - isDirty: boolean — 是否有未保存的编辑
 * - onSampleChange: (sampleName: string) => void — 样本切换回调
 *
 * Validates: Requirements 7.1, 7.2, 7.4
 */

// 暗色主题样式（与 ChannelControls 一致）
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
  select: {
    width: '100%',
    backgroundColor: '#1a1a2e',
    color: '#e0e0e0',
    border: '1px solid #2a2a4a',
    borderRadius: '4px',
    padding: '6px 8px',
    fontSize: '12px',
    outline: 'none',
    cursor: 'pointer',
    boxSizing: 'border-box',
  },
  emptyText: {
    color: '#666',
    fontSize: '12px',
    textAlign: 'center',
    padding: '4px 0',
  },
};

export default function SampleSelector({
  samples,
  currentSample,
  isDirty,
  onSampleChange,
}) {
  /**
   * 处理样本切换。
   * 如果有未保存的编辑（isDirty），弹出确认对话框。
   * 用户确认后才触发 onSampleChange 回调。
   */
  const handleChange = useCallback(
    (e) => {
      const newSample = e.target.value;
      if (newSample === currentSample) return;

      if (isDirty) {
        const confirmed = window.confirm(
          'You have unsaved ROI edits. Switching samples will discard your changes. Continue?'
        );
        if (!confirmed) {
          // 用户取消切换，将 select 值恢复为当前样本
          e.target.value = currentSample || '';
          return;
        }
      }

      onSampleChange(newSample);
    },
    [currentSample, isDirty, onSampleChange]
  );

  const hasSamples = samples && samples.length > 0;

  return (
    <div style={styles.panel}>
      <h3 style={styles.title}>Sample</h3>

      {hasSamples ? (
        <select
          style={styles.select}
          value={currentSample || ''}
          onChange={handleChange}
          aria-label="Select sample"
        >
          <option value="" disabled>
            Select a sample...
          </option>
          {samples.map((sample) => (
            <option key={sample.name} value={sample.name}>
              {sample.has_geojson ? '● ' : ''}{sample.name}
            </option>
          ))}
        </select>
      ) : (
        <div style={styles.emptyText}>No samples available</div>
      )}
    </div>
  );
}
