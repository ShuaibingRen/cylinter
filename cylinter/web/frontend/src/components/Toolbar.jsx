import React, { useEffect, useCallback } from 'react';

/**
 * 编辑模式切换工具栏组件。
 *
 * 功能：
 * 1. 三个模式按钮：View（ViewMode）、Draw（DrawPolygonMode）、Edit（ModifyMode）— 当前模式高亮
 * 2. "删除选中" 按钮 — hasSelection 为 false 时禁用
 * 3. "确认并应用" 按钮 — isDirty 为 false 时禁用，isSaving 为 true 时显示 "Saving..."
 * 4. useEffect 监听 Delete/Backspace 键事件，hasSelection 为 true 时触发 onDeleteSelected
 *
 * Props:
 * - editMode: 'view' | 'draw' | 'edit'
 * - onModeChange: (mode: string) => void
 * - onDeleteSelected: () => void
 * - onConfirmApply: () => void
 * - hasSelection: boolean
 * - isDirty: boolean
 * - isSaving: boolean
 *
 * Validates: Requirements 5.2, 5.3, 5.4, 5.7, 6.3, 6.4
 */

// 暗色主题样式（与 SampleSelector、ROISidebar、ChannelControls 一致）
const styles = {
  panel: {
    backgroundColor: '#16213e',
    borderRadius: '6px',
    padding: '12px',
    display: 'flex',
    flexDirection: 'column',
    gap: '10px',
  },
  title: {
    color: '#e0e0e0',
    fontSize: '13px',
    fontWeight: '600',
    margin: 0,
  },
  modeGroup: {
    display: 'flex',
    gap: '4px',
  },
  modeButton: {
    flex: 1,
    backgroundColor: '#1a1a2e',
    color: '#e0e0e0',
    border: '1px solid #2a2a4a',
    borderRadius: '4px',
    padding: '6px 8px',
    fontSize: '12px',
    cursor: 'pointer',
    transition: 'background-color 0.15s, border-color 0.15s',
    textAlign: 'center',
  },
  modeButtonActive: {
    backgroundColor: '#e94560',
    color: '#ffffff',
    borderColor: '#e94560',
  },
  actionGroup: {
    display: 'flex',
    flexDirection: 'column',
    gap: '6px',
  },
  deleteButton: {
    backgroundColor: '#1a1a2e',
    color: '#e94560',
    border: '1px solid #2a2a4a',
    borderRadius: '4px',
    padding: '6px 8px',
    fontSize: '12px',
    cursor: 'pointer',
    transition: 'background-color 0.15s, opacity 0.15s',
    width: '100%',
  },
  deleteButtonDisabled: {
    opacity: 0.4,
    cursor: 'not-allowed',
  },
  confirmButton: {
    backgroundColor: '#e94560',
    color: '#ffffff',
    border: 'none',
    borderRadius: '4px',
    padding: '8px 10px',
    fontSize: '12px',
    fontWeight: '600',
    cursor: 'pointer',
    transition: 'background-color 0.15s, opacity 0.15s',
    width: '100%',
  },
  confirmButtonDisabled: {
    opacity: 0.4,
    cursor: 'not-allowed',
  },
};

const MODE_BUTTONS = [
  { mode: 'view', label: 'View', ariaLabel: 'Switch to view mode' },
  { mode: 'draw', label: 'Draw', ariaLabel: 'Switch to draw mode' },
  { mode: 'edit', label: 'Edit', ariaLabel: 'Switch to edit mode' },
];

export default function Toolbar({
  editMode,
  onModeChange,
  onDeleteSelected,
  onSave,
  hasSelection,
  isDirty,
  isSaving,
  roiVisible,
  onToggleRoiVisible,
}) {
  /**
   * 监听 Delete/Backspace 键事件。
   * 当 hasSelection 为 true 时，按下 Delete 或 Backspace 触发 onDeleteSelected。
   */
  useEffect(() => {
    const handleKeyDown = (e) => {
      if ((e.key === 'Delete' || e.key === 'Backspace') && hasSelection) {
        // 避免在输入框中触发删除
        const tag = e.target.tagName;
        if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') return;

        e.preventDefault();
        onDeleteSelected();
      }
    };

    window.addEventListener('keydown', handleKeyDown);
    return () => window.removeEventListener('keydown', handleKeyDown);
  }, [hasSelection, onDeleteSelected]);

  const handleDeleteClick = useCallback(() => {
    if (hasSelection) {
      onDeleteSelected();
    }
  }, [hasSelection, onDeleteSelected]);

  const handleSaveClick = useCallback(() => {
    if (isDirty && !isSaving) {
      onSave();
    }
  }, [isDirty, isSaving, onSave]);

  return (
    <div style={styles.panel} aria-label="Editing toolbar">
      <h3 style={styles.title}>Mode</h3>

      {/* 模式切换按钮组 */}
      <div style={styles.modeGroup} role="group" aria-label="Edit mode selection">
        {MODE_BUTTONS.map(({ mode, label, ariaLabel }) => {
          const isActive = editMode === mode;
          return (
            <button
              key={mode}
              style={{
                ...styles.modeButton,
                ...(isActive ? styles.modeButtonActive : {}),
              }}
              onClick={() => onModeChange(mode)}
              aria-label={ariaLabel}
              aria-pressed={isActive}
            >
              {label}
            </button>
          );
        })}
      </div>

      {/* 操作按钮组 */}
      <div style={styles.actionGroup}>
        <button
          style={{
            ...styles.deleteButton,
            backgroundColor: roiVisible ? '#1a1a2e' : '#2a1a2e',
            color: roiVisible ? '#e0e0e0' : '#e94560',
          }}
          onClick={onToggleRoiVisible}
          aria-label={roiVisible ? 'Hide ROI overlays' : 'Show ROI overlays'}
        >
          {roiVisible ? '👁 Hide ROIs' : '👁‍🗨 Show ROIs'}
        </button>

        <button
          style={{
            ...styles.deleteButton,
            ...(!hasSelection ? styles.deleteButtonDisabled : {}),
          }}
          onClick={handleDeleteClick}
          disabled={!hasSelection}
          aria-label="Delete selected ROI"
        >
          Delete Selected
        </button>

        <button
          style={{
            ...styles.confirmButton,
            ...(!isDirty || isSaving ? styles.confirmButtonDisabled : {}),
          }}
          onClick={handleSaveClick}
          disabled={!isDirty || isSaving}
          aria-label="Save ROI changes"
        >
          {isSaving ? 'Saving...' : 'Save'}
        </button>
      </div>
    </div>
  );
}
