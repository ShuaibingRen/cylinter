import React from 'react';
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent } from '@testing-library/react';
import Toolbar from './Toolbar';

/**
 * Toolbar 组件单元测试
 * Validates: Requirements 5.2, 5.3, 5.4, 5.7, 6.3, 6.4
 */

describe('Toolbar', () => {
  let onModeChange;
  let onDeleteSelected;
  let onConfirmApply;

  beforeEach(() => {
    onModeChange = vi.fn();
    onDeleteSelected = vi.fn();
    onConfirmApply = vi.fn();
  });

  function renderToolbar(overrides = {}) {
    const defaultProps = {
      editMode: 'view',
      onModeChange,
      onDeleteSelected,
      onConfirmApply,
      hasSelection: false,
      isDirty: false,
      isSaving: false,
    };
    return render(<Toolbar {...defaultProps} {...overrides} />);
  }

  // ── 模式按钮 ──

  it('renders three mode buttons: View, Draw, Edit', () => {
    renderToolbar();

    expect(screen.getByLabelText('Switch to view mode')).toBeTruthy();
    expect(screen.getByLabelText('Switch to draw mode')).toBeTruthy();
    expect(screen.getByLabelText('Switch to edit mode')).toBeTruthy();
  });

  it('marks the active mode button with aria-pressed=true', () => {
    renderToolbar({ editMode: 'draw' });

    expect(screen.getByLabelText('Switch to view mode').getAttribute('aria-pressed')).toBe('false');
    expect(screen.getByLabelText('Switch to draw mode').getAttribute('aria-pressed')).toBe('true');
    expect(screen.getByLabelText('Switch to edit mode').getAttribute('aria-pressed')).toBe('false');
  });

  it('calls onModeChange when a mode button is clicked', () => {
    renderToolbar({ editMode: 'view' });

    fireEvent.click(screen.getByLabelText('Switch to draw mode'));
    expect(onModeChange).toHaveBeenCalledWith('draw');

    fireEvent.click(screen.getByLabelText('Switch to edit mode'));
    expect(onModeChange).toHaveBeenCalledWith('edit');

    fireEvent.click(screen.getByLabelText('Switch to view mode'));
    expect(onModeChange).toHaveBeenCalledWith('view');
  });

  // ── 删除按钮 ──

  it('disables Delete Selected button when hasSelection is false', () => {
    renderToolbar({ hasSelection: false });

    const btn = screen.getByLabelText('Delete selected ROI');
    expect(btn.disabled).toBe(true);
  });

  it('enables Delete Selected button when hasSelection is true', () => {
    renderToolbar({ hasSelection: true });

    const btn = screen.getByLabelText('Delete selected ROI');
    expect(btn.disabled).toBe(false);
  });

  it('calls onDeleteSelected when Delete Selected button is clicked', () => {
    renderToolbar({ hasSelection: true });

    fireEvent.click(screen.getByLabelText('Delete selected ROI'));
    expect(onDeleteSelected).toHaveBeenCalledTimes(1);
  });

  it('does not call onDeleteSelected when button is disabled', () => {
    renderToolbar({ hasSelection: false });

    fireEvent.click(screen.getByLabelText('Delete selected ROI'));
    expect(onDeleteSelected).not.toHaveBeenCalled();
  });

  // ── 确认并应用按钮 ──

  it('disables Confirm & Apply button when isDirty is false', () => {
    renderToolbar({ isDirty: false });

    const btn = screen.getByLabelText('Confirm and apply ROI changes');
    expect(btn.disabled).toBe(true);
  });

  it('enables Confirm & Apply button when isDirty is true and not saving', () => {
    renderToolbar({ isDirty: true, isSaving: false });

    const btn = screen.getByLabelText('Confirm and apply ROI changes');
    expect(btn.disabled).toBe(false);
    expect(btn.textContent).toBe('Confirm & Apply');
  });

  it('disables Confirm & Apply button and shows "Saving..." when isSaving is true', () => {
    renderToolbar({ isDirty: true, isSaving: true });

    const btn = screen.getByLabelText('Confirm and apply ROI changes');
    expect(btn.disabled).toBe(true);
    expect(btn.textContent).toBe('Saving...');
  });

  it('calls onConfirmApply when Confirm & Apply button is clicked', () => {
    renderToolbar({ isDirty: true, isSaving: false });

    fireEvent.click(screen.getByLabelText('Confirm and apply ROI changes'));
    expect(onConfirmApply).toHaveBeenCalledTimes(1);
  });

  // ── Delete 键快捷键 ──

  it('triggers onDeleteSelected on Delete key when hasSelection is true', () => {
    renderToolbar({ hasSelection: true });

    fireEvent.keyDown(window, { key: 'Delete' });
    expect(onDeleteSelected).toHaveBeenCalledTimes(1);
  });

  it('triggers onDeleteSelected on Backspace key when hasSelection is true', () => {
    renderToolbar({ hasSelection: true });

    fireEvent.keyDown(window, { key: 'Backspace' });
    expect(onDeleteSelected).toHaveBeenCalledTimes(1);
  });

  it('does not trigger onDeleteSelected on Delete key when hasSelection is false', () => {
    renderToolbar({ hasSelection: false });

    fireEvent.keyDown(window, { key: 'Delete' });
    expect(onDeleteSelected).not.toHaveBeenCalled();
  });

  it('does not trigger onDeleteSelected when typing in an input field', () => {
    renderToolbar({ hasSelection: true });

    // 模拟在 input 中按 Delete 键
    const input = document.createElement('input');
    document.body.appendChild(input);
    fireEvent.keyDown(input, { key: 'Delete' });

    expect(onDeleteSelected).not.toHaveBeenCalled();
    document.body.removeChild(input);
  });

  // ── 无障碍 ──

  it('has proper aria-labels for accessibility', () => {
    renderToolbar();

    expect(screen.getByLabelText('Editing toolbar')).toBeTruthy();
    expect(screen.getByLabelText('Edit mode selection')).toBeTruthy();
    expect(screen.getByLabelText('Delete selected ROI')).toBeTruthy();
    expect(screen.getByLabelText('Confirm and apply ROI changes')).toBeTruthy();
  });
});
