import React from 'react';
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, fireEvent } from '@testing-library/react';
import SampleSelector from './SampleSelector';

/**
 * SampleSelector 组件单元测试
 * Validates: Requirements 7.1, 7.2, 7.4
 */

const mockSamples = [
  { name: 'sample_001', has_geojson: true },
  { name: 'sample_002', has_geojson: false },
  { name: 'sample_003', has_geojson: true },
];

describe('SampleSelector', () => {
  let onSampleChange;
  let originalConfirm;

  beforeEach(() => {
    onSampleChange = vi.fn();
    // happy-dom 可能不提供 window.confirm，手动设置以便 spyOn
    originalConfirm = window.confirm;
    window.confirm = vi.fn(() => true);
  });

  afterEach(() => {
    window.confirm = originalConfirm;
  });

  it('renders all samples in the dropdown', () => {
    render(
      <SampleSelector
        samples={mockSamples}
        currentSample={null}
        isDirty={false}
        onSampleChange={onSampleChange}
      />
    );

    const select = screen.getByLabelText('Select sample');
    expect(select).toBeTruthy();

    // All sample options should be present
    const options = select.querySelectorAll('option');
    // 3 samples + 1 placeholder = 4 options
    expect(options.length).toBe(4);
  });

  it('marks samples with existing GeoJSON using ● indicator', () => {
    render(
      <SampleSelector
        samples={mockSamples}
        currentSample={null}
        isDirty={false}
        onSampleChange={onSampleChange}
      />
    );

    const select = screen.getByLabelText('Select sample');
    const options = Array.from(select.querySelectorAll('option'));

    // sample_001 has GeoJSON → should have ● prefix
    const sample1Option = options.find((o) => o.value === 'sample_001');
    expect(sample1Option.textContent).toContain('●');

    // sample_002 does not have GeoJSON → no ● prefix
    const sample2Option = options.find((o) => o.value === 'sample_002');
    expect(sample2Option.textContent).not.toContain('●');

    // sample_003 has GeoJSON → should have ● prefix
    const sample3Option = options.find((o) => o.value === 'sample_003');
    expect(sample3Option.textContent).toContain('●');
  });

  it('calls onSampleChange when a sample is selected', () => {
    render(
      <SampleSelector
        samples={mockSamples}
        currentSample={null}
        isDirty={false}
        onSampleChange={onSampleChange}
      />
    );

    const select = screen.getByLabelText('Select sample');
    fireEvent.change(select, { target: { value: 'sample_002' } });

    expect(onSampleChange).toHaveBeenCalledWith('sample_002');
  });

  it('shows confirm dialog when isDirty is true and user switches sample', () => {
    window.confirm = vi.fn(() => true);

    render(
      <SampleSelector
        samples={mockSamples}
        currentSample="sample_001"
        isDirty={true}
        onSampleChange={onSampleChange}
      />
    );

    const select = screen.getByLabelText('Select sample');
    fireEvent.change(select, { target: { value: 'sample_002' } });

    expect(window.confirm).toHaveBeenCalledWith(
      'You have unsaved ROI edits. Switching samples will discard your changes. Continue?'
    );
    expect(onSampleChange).toHaveBeenCalledWith('sample_002');
  });

  it('does not switch sample when user cancels the confirm dialog', () => {
    window.confirm = vi.fn(() => false);

    render(
      <SampleSelector
        samples={mockSamples}
        currentSample="sample_001"
        isDirty={true}
        onSampleChange={onSampleChange}
      />
    );

    const select = screen.getByLabelText('Select sample');
    fireEvent.change(select, { target: { value: 'sample_002' } });

    expect(window.confirm).toHaveBeenCalled();
    expect(onSampleChange).not.toHaveBeenCalled();
  });

  it('does not show confirm dialog when isDirty is false', () => {
    window.confirm = vi.fn(() => true);

    render(
      <SampleSelector
        samples={mockSamples}
        currentSample="sample_001"
        isDirty={false}
        onSampleChange={onSampleChange}
      />
    );

    const select = screen.getByLabelText('Select sample');
    fireEvent.change(select, { target: { value: 'sample_002' } });

    expect(window.confirm).not.toHaveBeenCalled();
    expect(onSampleChange).toHaveBeenCalledWith('sample_002');
  });

  it('shows "No samples available" when samples array is empty', () => {
    render(
      <SampleSelector
        samples={[]}
        currentSample={null}
        isDirty={false}
        onSampleChange={onSampleChange}
      />
    );

    expect(screen.getByText('No samples available')).toBeTruthy();
  });

  it('sets the current sample as the selected value', () => {
    render(
      <SampleSelector
        samples={mockSamples}
        currentSample="sample_002"
        isDirty={false}
        onSampleChange={onSampleChange}
      />
    );

    const select = screen.getByLabelText('Select sample');
    expect(select.value).toBe('sample_002');
  });

  it('does not call onSampleChange when selecting the same sample', () => {
    render(
      <SampleSelector
        samples={mockSamples}
        currentSample="sample_001"
        isDirty={false}
        onSampleChange={onSampleChange}
      />
    );

    const select = screen.getByLabelText('Select sample');
    fireEvent.change(select, { target: { value: 'sample_001' } });

    expect(onSampleChange).not.toHaveBeenCalled();
  });

  it('has proper aria-label for accessibility', () => {
    render(
      <SampleSelector
        samples={mockSamples}
        currentSample={null}
        isDirty={false}
        onSampleChange={onSampleChange}
      />
    );

    expect(screen.getByLabelText('Select sample')).toBeTruthy();
  });
});
