import React, { useCallback } from 'react';

/**
 * 通道选择和对比度调整控件。
 *
 * 功能：
 * 1. 通道选择下拉菜单（从 API 获取通道列表）
 * 2. 对比度范围滑块（双滑块：min/max）
 * 3. 通道颜色选择器（预定义颜色）
 * 4. 多通道叠加开关（添加/移除通道）
 * 5. 通道可见性切换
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
 *
 * Validates: Requirements 4.1, 4.2, 4.3, 4.4, 4.5, 4.6
 */

// 预定义颜色列表，用于多通道叠加时的默认颜色分配
const PRESET_COLORS = [
  { name: 'White', rgb: [255, 255, 255] },
  { name: 'Red', rgb: [255, 0, 0] },
  { name: 'Green', rgb: [0, 255, 0] },
  { name: 'Blue', rgb: [0, 0, 255] },
  { name: 'Cyan', rgb: [0, 255, 255] },
  { name: 'Magenta', rgb: [255, 0, 255] },
  { name: 'Yellow', rgb: [255, 255, 0] },
  { name: 'Orange', rgb: [255, 165, 0] },
];

// 16-bit 图像默认对比度范围
const DEFAULT_CONTRAST_MIN = 0;
const DEFAULT_CONTRAST_MAX = 65535;

// 暗色主题样式
const styles = {
  panel: {
    backgroundColor: '#16213e',
    borderRadius: '6px',
    padding: '12px',
    display: 'flex',
    flexDirection: 'column',
    gap: '10px',
  },
  header: {
    display: 'flex',
    justifyContent: 'space-between',
    alignItems: 'center',
    marginBottom: '4px',
  },
  title: {
    color: '#e0e0e0',
    fontSize: '13px',
    fontWeight: '600',
    margin: 0,
  },
  addRow: {
    display: 'flex',
    gap: '6px',
    alignItems: 'center',
  },
  select: {
    flex: 1,
    backgroundColor: '#1a1a2e',
    color: '#e0e0e0',
    border: '1px solid #2a2a4a',
    borderRadius: '4px',
    padding: '5px 8px',
    fontSize: '12px',
    outline: 'none',
  },
  addButton: {
    backgroundColor: '#e94560',
    color: '#fff',
    border: 'none',
    borderRadius: '4px',
    padding: '5px 12px',
    fontSize: '12px',
    cursor: 'pointer',
    whiteSpace: 'nowrap',
  },
  channelItem: {
    backgroundColor: '#1a1a2e',
    borderRadius: '4px',
    padding: '8px 10px',
    display: 'flex',
    flexDirection: 'column',
    gap: '6px',
  },
  channelHeader: {
    display: 'flex',
    alignItems: 'center',
    gap: '8px',
    justifyContent: 'space-between',
  },
  channelHeaderLeft: {
    display: 'flex',
    alignItems: 'center',
    gap: '8px',
    flex: 1,
    minWidth: 0,
  },
  checkbox: {
    accentColor: '#e94560',
    cursor: 'pointer',
    width: '14px',
    height: '14px',
    flexShrink: 0,
  },
  channelName: {
    color: '#e0e0e0',
    fontSize: '12px',
    fontWeight: '500',
    overflow: 'hidden',
    textOverflow: 'ellipsis',
    whiteSpace: 'nowrap',
  },
  removeButton: {
    backgroundColor: 'transparent',
    color: '#888',
    border: 'none',
    cursor: 'pointer',
    fontSize: '14px',
    padding: '0 4px',
    lineHeight: 1,
    flexShrink: 0,
  },
  controlRow: {
    display: 'flex',
    alignItems: 'center',
    gap: '6px',
  },
  label: {
    color: '#999',
    fontSize: '11px',
    width: '28px',
    flexShrink: 0,
  },
  slider: {
    flex: 1,
    accentColor: '#e94560',
    height: '4px',
    cursor: 'pointer',
  },
  sliderValue: {
    color: '#e0e0e0',
    fontSize: '11px',
    width: '56px',
    textAlign: 'right',
    flexShrink: 0,
    backgroundColor: '#0f0f23',
    border: '1px solid #444',
    borderRadius: '3px',
    padding: '3px 5px',
    outline: 'none',
    fontFamily: 'monospace',
    boxSizing: 'border-box',
    WebkitAppearance: 'none',
    MozAppearance: 'textfield',
  },
  colorRow: {
    display: 'flex',
    alignItems: 'center',
    gap: '4px',
    flexWrap: 'wrap',
  },
  emptyText: {
    color: '#666',
    fontSize: '12px',
    textAlign: 'center',
    padding: '8px 0',
  },
};

/**
 * 创建颜色色块按钮的内联样式
 */
function colorSwatchStyle(rgb, isSelected) {
  return {
    width: '18px',
    height: '18px',
    borderRadius: '3px',
    border: isSelected ? '2px solid #e94560' : '2px solid transparent',
    backgroundColor: `rgb(${rgb[0]}, ${rgb[1]}, ${rgb[2]})`,
    cursor: 'pointer',
    padding: 0,
    outline: 'none',
  };
}

export default function ChannelControls({
  channels,
  selections,
  contrastLimits,
  channelColors,
  channelsVisible,
  onSelectionChange,
  onContrastChange,
  onColorChange,
  onVisibilityChange,
}) {
  // 获取当前已添加到显示列表中的通道索引集合
  const activeChannelIndexes = selections.map((s) => s.c);

  // 获取尚未添加到显示列表的可用通道
  const availableChannels = channels.filter(
    (_, idx) => !activeChannelIndexes.includes(idx)
  );

  /**
   * 添加通道到显示列表
   * 默认使用灰度颜色 [255, 255, 255]，对比度 [0, 65535]
   * 如果已有其他通道，则从预定义颜色列表中分配下一个颜色
   */
  const handleAddChannel = useCallback(
    (e) => {
      const channelIndex = parseInt(e.target.value, 10);
      if (isNaN(channelIndex)) return;

      // 为新通道分配颜色：第一个通道用白色，后续通道从预定义列表中选取
      const colorIndex = selections.length % PRESET_COLORS.length;
      const defaultColor =
        selections.length === 0
          ? [255, 255, 255]
          : PRESET_COLORS[colorIndex].rgb;

      onSelectionChange([...selections, { c: channelIndex, t: 0, z: 0 }]);
      onContrastChange([
        ...contrastLimits,
        [DEFAULT_CONTRAST_MIN, DEFAULT_CONTRAST_MAX],
      ]);
      onColorChange([...channelColors, defaultColor]);
      onVisibilityChange([...channelsVisible, true]);

      // 重置下拉菜单
      e.target.value = '';
    },
    [
      selections,
      contrastLimits,
      channelColors,
      channelsVisible,
      onSelectionChange,
      onContrastChange,
      onColorChange,
      onVisibilityChange,
    ]
  );

  /**
   * 从显示列表中移除通道
   */
  const handleRemoveChannel = useCallback(
    (displayIndex) => {
      onSelectionChange(selections.filter((_, i) => i !== displayIndex));
      onContrastChange(contrastLimits.filter((_, i) => i !== displayIndex));
      onColorChange(channelColors.filter((_, i) => i !== displayIndex));
      onVisibilityChange(channelsVisible.filter((_, i) => i !== displayIndex));
    },
    [
      selections,
      contrastLimits,
      channelColors,
      channelsVisible,
      onSelectionChange,
      onContrastChange,
      onColorChange,
      onVisibilityChange,
    ]
  );

  /**
   * 切换通道可见性
   */
  const handleVisibilityToggle = useCallback(
    (displayIndex) => {
      const updated = channelsVisible.map((v, i) =>
        i === displayIndex ? !v : v
      );
      onVisibilityChange(updated);
    },
    [channelsVisible, onVisibilityChange]
  );

  /**
   * 更新对比度最小值
   */
  const handleContrastMinChange = useCallback(
    (displayIndex, value) => {
      const updated = contrastLimits.map((limits, i) => {
        if (i !== displayIndex) return limits;
        const newMin = Math.min(value, limits[1]);
        return [newMin, limits[1]];
      });
      onContrastChange(updated);
    },
    [contrastLimits, onContrastChange]
  );

  /**
   * 更新对比度最大值
   */
  const handleContrastMaxChange = useCallback(
    (displayIndex, value) => {
      const updated = contrastLimits.map((limits, i) => {
        if (i !== displayIndex) return limits;
        const newMax = Math.max(value, limits[0]);
        return [limits[0], newMax];
      });
      onContrastChange(updated);
    },
    [contrastLimits, onContrastChange]
  );

  /**
   * 更新通道颜色
   */
  const handleColorChange = useCallback(
    (displayIndex, rgb) => {
      const updated = channelColors.map((c, i) =>
        i === displayIndex ? rgb : c
      );
      onColorChange(updated);
    },
    [channelColors, onColorChange]
  );

  return (
    <div style={styles.panel}>
      <div style={styles.header}>
        <h3 style={styles.title}>Channels</h3>
      </div>

      {/* 添加通道下拉菜单 */}
      <div style={styles.addRow}>
        <select
          style={styles.select}
          onChange={handleAddChannel}
          value=""
          disabled={availableChannels.length === 0}
          aria-label="Add channel"
        >
          <option value="" disabled>
            {availableChannels.length === 0
              ? 'All channels added'
              : 'Add channel...'}
          </option>
          {channels.map((name, idx) => {
            if (activeChannelIndexes.includes(idx)) return null;
            return (
              <option key={idx} value={idx}>
                {name}
              </option>
            );
          })}
        </select>
      </div>

      {/* 已添加的通道列表 */}
      {selections.length === 0 ? (
        <div style={styles.emptyText}>No channels selected</div>
      ) : (
        selections.map((sel, displayIndex) => {
          const channelName = channels[sel.c] || `Channel ${sel.c}`;
          const limits = contrastLimits[displayIndex] || [
            DEFAULT_CONTRAST_MIN,
            DEFAULT_CONTRAST_MAX,
          ];
          const color = channelColors[displayIndex] || [255, 255, 255];
          const visible =
            channelsVisible[displayIndex] !== undefined
              ? channelsVisible[displayIndex]
              : true;

          return (
            <div key={`${sel.c}-${displayIndex}`} style={styles.channelItem}>
              {/* 通道头部：可见性复选框 + 名称 + 移除按钮 */}
              <div style={styles.channelHeader}>
                <div style={styles.channelHeaderLeft}>
                  <input
                    type="checkbox"
                    checked={visible}
                    onChange={() => handleVisibilityToggle(displayIndex)}
                    style={styles.checkbox}
                    aria-label={`Toggle ${channelName} visibility`}
                    title={visible ? 'Hide channel' : 'Show channel'}
                  />
                  <span
                    style={{
                      ...styles.channelName,
                      opacity: visible ? 1 : 0.5,
                    }}
                  >
                    {channelName}
                  </span>
                </div>
                <button
                  style={styles.removeButton}
                  onClick={() => handleRemoveChannel(displayIndex)}
                  title={`Remove ${channelName}`}
                  aria-label={`Remove ${channelName}`}
                >
                  ✕
                </button>
              </div>

              {/* 对比度最小值滑块 */}
              <div style={styles.controlRow}>
                <span style={styles.label}>Min</span>
                <input
                  type="range"
                  min={DEFAULT_CONTRAST_MIN}
                  max={DEFAULT_CONTRAST_MAX}
                  value={limits[0]}
                  onChange={(e) =>
                    handleContrastMinChange(
                      displayIndex,
                      parseInt(e.target.value, 10)
                    )
                  }
                  style={styles.slider}
                  aria-label={`${channelName} contrast minimum`}
                />
                <input
                  type="text"
                  inputMode="numeric"
                  value={limits[0]}
                  onChange={(e) => {
                    const v = parseInt(e.target.value, 10);
                    if (!isNaN(v)) handleContrastMinChange(displayIndex, Math.max(DEFAULT_CONTRAST_MIN, Math.min(DEFAULT_CONTRAST_MAX, v)));
                  }}
                  onFocus={(e) => e.target.select()}
                  style={styles.sliderValue}
                  aria-label={`${channelName} contrast minimum value`}
                />
              </div>

              {/* 对比度最大值滑块 */}
              <div style={styles.controlRow}>
                <span style={styles.label}>Max</span>
                <input
                  type="range"
                  min={DEFAULT_CONTRAST_MIN}
                  max={DEFAULT_CONTRAST_MAX}
                  value={limits[1]}
                  onChange={(e) =>
                    handleContrastMaxChange(
                      displayIndex,
                      parseInt(e.target.value, 10)
                    )
                  }
                  style={styles.slider}
                  aria-label={`${channelName} contrast maximum`}
                />
                <input
                  type="text"
                  inputMode="numeric"
                  value={limits[1]}
                  onChange={(e) => {
                    const v = parseInt(e.target.value, 10);
                    if (!isNaN(v)) handleContrastMaxChange(displayIndex, Math.max(DEFAULT_CONTRAST_MIN, Math.min(DEFAULT_CONTRAST_MAX, v)));
                  }}
                  onFocus={(e) => e.target.select()}
                  style={styles.sliderValue}
                  aria-label={`${channelName} contrast maximum value`}
                />
              </div>

              {/* 颜色选择器 */}
              <div style={styles.controlRow}>
                <span style={styles.label}>Color</span>
                <div style={styles.colorRow}>
                  {PRESET_COLORS.map((preset) => {
                    const isSelected =
                      color[0] === preset.rgb[0] &&
                      color[1] === preset.rgb[1] &&
                      color[2] === preset.rgb[2];
                    return (
                      <button
                        key={preset.name}
                        style={colorSwatchStyle(preset.rgb, isSelected)}
                        onClick={() =>
                          handleColorChange(displayIndex, preset.rgb)
                        }
                        title={preset.name}
                        aria-label={`Set ${channelName} color to ${preset.name}`}
                      />
                    );
                  })}
                </div>
              </div>
            </div>
          );
        })
      )}
    </div>
  );
}
