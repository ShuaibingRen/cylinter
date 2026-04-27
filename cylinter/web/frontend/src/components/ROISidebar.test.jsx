import React from 'react';
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent } from '@testing-library/react';
import ROISidebar, { getBoundingBoxCenter } from './ROISidebar';

/**
 * ROISidebar 组件单元测试
 * Validates: Requirements 5.5, 5.6, 5.7, 9.4
 */

// 测试用 GeoJSON FeatureCollection
const mockGeojson = {
  type: 'FeatureCollection',
  features: [
    {
      type: 'Feature',
      properties: {
        channel: 'CD3',
        artifact_type: 'tissue_fold',
        detection_method: 'auto',
      },
      geometry: {
        type: 'Polygon',
        coordinates: [
          [[100, 200], [300, 200], [300, 400], [100, 400], [100, 200]],
        ],
      },
    },
    {
      type: 'Feature',
      properties: {
        channel: 'CD8',
        artifact_type: 'manual',
        detection_method: 'web_ui',
      },
      geometry: {
        type: 'Polygon',
        coordinates: [
          [[500, 100], [700, 150], [650, 350], [480, 300], [500, 100]],
        ],
      },
    },
  ],
};

const emptyGeojson = {
  type: 'FeatureCollection',
  features: [],
};

describe('ROISidebar', () => {
  let onSelect;
  let onDelete;
  let onLocate;

  beforeEach(() => {
    onSelect = vi.fn();
    onDelete = vi.fn();
    onLocate = vi.fn();
  });

  it('renders all ROIs with correct numbering, channel, and method', () => {
    render(
      <ROISidebar
        geojson={mockGeojson}
        selectedFeatureIndexes={[]}
        onSelect={onSelect}
        onDelete={onDelete}
        onLocate={onLocate}
      />
    );

    // ROI 编号（1-indexed）
    expect(screen.getByText(/ROI 1/)).toBeTruthy();
    expect(screen.getByText(/ROI 2/)).toBeTruthy();

    // 通道名称
    expect(screen.getByText('CD3')).toBeTruthy();
    expect(screen.getByText('CD8')).toBeTruthy();

    // 检测方法标签
    expect(screen.getByText('auto')).toBeTruthy();
    expect(screen.getByText('web_ui')).toBeTruthy();
  });

  it('displays ROI count in the header', () => {
    render(
      <ROISidebar
        geojson={mockGeojson}
        selectedFeatureIndexes={[]}
        onSelect={onSelect}
        onDelete={onDelete}
        onLocate={onLocate}
      />
    );

    expect(screen.getByText('ROIs (2)')).toBeTruthy();
  });

  it('shows "No ROIs" when FeatureCollection is empty', () => {
    render(
      <ROISidebar
        geojson={emptyGeojson}
        selectedFeatureIndexes={[]}
        onSelect={onSelect}
        onDelete={onDelete}
        onLocate={onLocate}
      />
    );

    expect(screen.getByText('No ROIs')).toBeTruthy();
    expect(screen.getByText('ROIs (0)')).toBeTruthy();
  });

  it('calls onSelect and onLocate when clicking an ROI item', () => {
    render(
      <ROISidebar
        geojson={mockGeojson}
        selectedFeatureIndexes={[]}
        onSelect={onSelect}
        onDelete={onDelete}
        onLocate={onLocate}
      />
    );

    const item = screen.getByLabelText('ROI 1, channel CD3, method auto');
    fireEvent.click(item);

    expect(onSelect).toHaveBeenCalledWith([0]);
    expect(onLocate).toHaveBeenCalledWith(0);
  });

  it('calls onDelete when clicking the delete button', () => {
    render(
      <ROISidebar
        geojson={mockGeojson}
        selectedFeatureIndexes={[]}
        onSelect={onSelect}
        onDelete={onDelete}
        onLocate={onLocate}
      />
    );

    const deleteBtn = screen.getByLabelText('Delete ROI 2');
    fireEvent.click(deleteBtn);

    expect(onDelete).toHaveBeenCalledWith(1);
    // 删除按钮不应触发 item 的 onSelect
    expect(onSelect).not.toHaveBeenCalled();
  });

  it('calls onSelect and onLocate when clicking the locate button', () => {
    render(
      <ROISidebar
        geojson={mockGeojson}
        selectedFeatureIndexes={[]}
        onSelect={onSelect}
        onDelete={onDelete}
        onLocate={onLocate}
      />
    );

    const locateBtn = screen.getByLabelText('Locate ROI 1');
    fireEvent.click(locateBtn);

    expect(onSelect).toHaveBeenCalledWith([0]);
    expect(onLocate).toHaveBeenCalledWith(0);
  });

  it('highlights selected ROI with aria-selected', () => {
    render(
      <ROISidebar
        geojson={mockGeojson}
        selectedFeatureIndexes={[1]}
        onSelect={onSelect}
        onDelete={onDelete}
        onLocate={onLocate}
      />
    );

    const item1 = screen.getByLabelText('ROI 1, channel CD3, method auto');
    const item2 = screen.getByLabelText('ROI 2, channel CD8, method web_ui');

    expect(item1.getAttribute('aria-selected')).toBe('false');
    expect(item2.getAttribute('aria-selected')).toBe('true');
  });

  it('handles features with missing properties gracefully', () => {
    const geojsonMissingProps = {
      type: 'FeatureCollection',
      features: [
        {
          type: 'Feature',
          properties: {},
          geometry: {
            type: 'Polygon',
            coordinates: [[[0, 0], [10, 0], [10, 10], [0, 10], [0, 0]]],
          },
        },
      ],
    };

    render(
      <ROISidebar
        geojson={geojsonMissingProps}
        selectedFeatureIndexes={[]}
        onSelect={onSelect}
        onDelete={onDelete}
        onLocate={onLocate}
      />
    );

    // 缺少 channel 时显示 "—"
    expect(screen.getByText('—')).toBeTruthy();
    // 缺少 detection_method 时默认显示 "web_ui"
    expect(screen.getByText('web_ui')).toBeTruthy();
  });

  it('has proper aria-labels for accessibility', () => {
    render(
      <ROISidebar
        geojson={mockGeojson}
        selectedFeatureIndexes={[]}
        onSelect={onSelect}
        onDelete={onDelete}
        onLocate={onLocate}
      />
    );

    expect(screen.getByLabelText('ROI list sidebar')).toBeTruthy();
    expect(screen.getByLabelText('ROI list')).toBeTruthy();
    expect(screen.getByLabelText('Delete ROI 1')).toBeTruthy();
    expect(screen.getByLabelText('Delete ROI 2')).toBeTruthy();
    expect(screen.getByLabelText('Locate ROI 1')).toBeTruthy();
    expect(screen.getByLabelText('Locate ROI 2')).toBeTruthy();
  });
});

describe('getBoundingBoxCenter', () => {
  it('computes the center of a rectangular polygon', () => {
    const feature = {
      geometry: {
        type: 'Polygon',
        coordinates: [
          [[100, 200], [300, 200], [300, 400], [100, 400], [100, 200]],
        ],
      },
    };

    const center = getBoundingBoxCenter(feature);
    expect(center).toEqual([200, 300]);
  });

  it('computes the center of an irregular polygon', () => {
    const feature = {
      geometry: {
        type: 'Polygon',
        coordinates: [
          [[500, 100], [700, 150], [650, 350], [480, 300], [500, 100]],
        ],
      },
    };

    const center = getBoundingBoxCenter(feature);
    // minX=480, maxX=700, minY=100, maxY=350
    expect(center).toEqual([590, 225]);
  });

  it('returns null for feature with no geometry', () => {
    expect(getBoundingBoxCenter({})).toBeNull();
    expect(getBoundingBoxCenter({ geometry: {} })).toBeNull();
    expect(getBoundingBoxCenter({ geometry: { coordinates: [] } })).toBeNull();
  });

  it('returns null for feature with empty coordinates', () => {
    const feature = {
      geometry: {
        type: 'Polygon',
        coordinates: [[]],
      },
    };
    expect(getBoundingBoxCenter(feature)).toBeNull();
  });
});
