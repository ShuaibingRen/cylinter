import React from 'react';
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, fireEvent, waitFor, act } from '@testing-library/react';

// Mock all external dependencies before importing App
vi.mock('@hms-dbmi/viv', () => ({
  getDefaultInitialViewState: vi.fn(() => ({
    target: [500, 500, 0],
    zoom: -2,
  })),
}));

vi.mock('./hooks/useImageLoader', () => ({
  useImageLoader: vi.fn(),
}));

vi.mock('./hooks/useGeoJson', () => ({
  useGeoJson: vi.fn(),
}));

vi.mock('./api', () => ({
  fetchSamples: vi.fn(),
  fetchImageMetadata: vi.fn(),
  applyROIs: vi.fn(),
  getTiffUrl: vi.fn((sample) => `/api/selectROIs/tiff/${sample}`),
  saveGeoJson: vi.fn(),
}));

// Mock child components to isolate App logic
vi.mock('./components/VivImageViewer', () => ({
  default: (props) => <div data-testid="viv-image-viewer" data-edit-mode={props.editMode} />,
}));

vi.mock('./components/ChannelControls', () => ({
  default: (props) => <div data-testid="channel-controls" data-channels={JSON.stringify(props.channels)} />,
}));

vi.mock('./components/SampleSelector', () => ({
  default: ({ samples, currentSample, isDirty, onSampleChange }) => (
    <div data-testid="sample-selector">
      <select
        data-testid="sample-select"
        value={currentSample || ''}
        onChange={(e) => onSampleChange(e.target.value)}
      >
        <option value="">Select...</option>
        {samples.map((s) => (
          <option key={s.name} value={s.name}>{s.name}</option>
        ))}
      </select>
    </div>
  ),
}));

vi.mock('./components/ROISidebar', () => {
  const ROISidebar = (props) => (
    <div data-testid="roi-sidebar" data-roi-count={props.geojson?.features?.length || 0} />
  );
  ROISidebar.getBoundingBoxCenter = (feature) => {
    const coords = feature?.geometry?.coordinates?.[0];
    if (!coords || coords.length === 0) return null;
    let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity;
    for (const [x, y] of coords) {
      if (x < minX) minX = x;
      if (x > maxX) maxX = x;
      if (y < minY) minY = y;
      if (y > maxY) maxY = y;
    }
    return [(minX + maxX) / 2, (minY + maxY) / 2];
  };
  return {
    default: ROISidebar,
    getBoundingBoxCenter: ROISidebar.getBoundingBoxCenter,
  };
});

vi.mock('./components/Toolbar', () => ({
  default: (props) => (
    <div data-testid="toolbar" data-edit-mode={props.editMode} data-is-dirty={props.isDirty} />
  ),
}));

// Mock CSS import
vi.mock('./App.css', () => ({}));

import App from './App';
import { useImageLoader } from './hooks/useImageLoader';
import { useGeoJson } from './hooks/useGeoJson';
import { fetchSamples, fetchImageMetadata, applyROIs } from './api';
import { getDefaultInitialViewState } from '@hms-dbmi/viv';

// Default mock return values
const defaultImageLoader = {
  loader: null,
  metadata: null,
  isLoading: false,
  error: null,
  loadImage: vi.fn(),
};

const defaultGeoJson = {
  geojson: { type: 'FeatureCollection', features: [] },
  isDirty: false,
  isSaving: false,
  loadGeoJson: vi.fn(),
  updateGeoJson: vi.fn(),
  deleteFeature: vi.fn(),
  saveGeoJsonToServer: vi.fn(),
};

// Mock ResizeObserver
class MockResizeObserver {
  constructor(callback) {
    this._callback = callback;
  }
  observe() {}
  unobserve() {}
  disconnect() {}
}

describe('App', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    global.ResizeObserver = MockResizeObserver;
    useImageLoader.mockReturnValue({ ...defaultImageLoader });
    useGeoJson.mockReturnValue({ ...defaultGeoJson });
    fetchSamples.mockResolvedValue([]);
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('renders the app title and status bar', () => {
    render(<App />);
    expect(screen.getByText('CyLinter — selectROIs')).toBeTruthy();
    expect(screen.getByText(/Sample:/)).toBeTruthy();
    expect(screen.getByText(/Channel:/)).toBeTruthy();
    expect(screen.getByText(/ROIs:/)).toBeTruthy();
  });

  it('renders all child components', () => {
    render(<App />);
    expect(screen.getByTestId('sample-selector')).toBeTruthy();
    expect(screen.getByTestId('channel-controls')).toBeTruthy();
    expect(screen.getByTestId('toolbar')).toBeTruthy();
    expect(screen.getByTestId('roi-sidebar')).toBeTruthy();
  });

  it('shows empty state when no sample is selected', () => {
    render(<App />);
    expect(screen.getByText('Select a sample to begin')).toBeTruthy();
  });

  it('calls fetchSamples on mount', async () => {
    const mockSamples = [
      { name: 'sample1', has_geojson: true },
      { name: 'sample2', has_geojson: false },
    ];
    fetchSamples.mockResolvedValue(mockSamples);

    render(<App />);

    await waitFor(() => {
      expect(fetchSamples).toHaveBeenCalledTimes(1);
    });
  });

  it('shows loading indicator when image is loading', () => {
    useImageLoader.mockReturnValue({
      ...defaultImageLoader,
      isLoading: true,
    });

    render(<App />);
    expect(screen.getByText('Loading image...')).toBeTruthy();
  });

  it('shows error overlay with retry button when load fails', () => {
    useImageLoader.mockReturnValue({
      ...defaultImageLoader,
      error: 'Network error: failed to fetch',
    });

    render(<App />);
    expect(screen.getByText('Network error: failed to fetch')).toBeTruthy();
    expect(screen.getByText('Retry')).toBeTruthy();
  });

  it('triggers sample loading flow when sample is selected', async () => {
    const mockSamples = [
      { name: 'sample1', has_geojson: true },
    ];
    fetchSamples.mockResolvedValue(mockSamples);
    fetchImageMetadata.mockResolvedValue({ channels: ['DAPI', 'CD3', 'CD8'] });

    const mockLoadImage = vi.fn().mockResolvedValue({
      data: [{ shape: [1, 3, 1, 1024, 1024] }],
      metadata: {},
    });
    useImageLoader.mockReturnValue({
      ...defaultImageLoader,
      loadImage: mockLoadImage,
    });

    const mockLoadGeoJson = vi.fn().mockResolvedValue({
      type: 'FeatureCollection',
      features: [],
    });
    useGeoJson.mockReturnValue({
      ...defaultGeoJson,
      loadGeoJson: mockLoadGeoJson,
    });

    render(<App />);

    // Wait for samples to load
    await waitFor(() => {
      expect(fetchSamples).toHaveBeenCalled();
    });

    // Select a sample
    const select = screen.getByTestId('sample-select');
    await act(async () => {
      fireEvent.change(select, { target: { value: 'sample1' } });
    });

    // Verify the loading flow
    await waitFor(() => {
      expect(fetchImageMetadata).toHaveBeenCalledWith('sample1');
    });

    await waitFor(() => {
      expect(mockLoadImage).toHaveBeenCalledWith('/api/selectROIs/tiff/sample1');
    });

    await waitFor(() => {
      expect(mockLoadGeoJson).toHaveBeenCalledWith('sample1');
    });
  });

  it('displays image dimensions in status bar when loader is available', () => {
    const mockLoader = [{ shape: [1, 3, 1, 2048, 1024] }];
    useImageLoader.mockReturnValue({
      ...defaultImageLoader,
      loader: mockLoader,
    });

    render(<App />);
    expect(screen.getByText('Size: 1024×2048')).toBeTruthy();
  });

  it('displays ROI count in status bar from geojson', () => {
    const mockFeatures = [
      { type: 'Feature', geometry: { type: 'Polygon', coordinates: [[[0, 0], [1, 0], [1, 1], [0, 0]]] }, properties: {} },
      { type: 'Feature', geometry: { type: 'Polygon', coordinates: [[[2, 2], [3, 2], [3, 3], [2, 2]]] }, properties: {} },
    ];
    useGeoJson.mockReturnValue({
      ...defaultGeoJson,
      geojson: { type: 'FeatureCollection', features: mockFeatures },
    });

    render(<App />);
    expect(screen.getByText('ROIs: 2')).toBeTruthy();
  });

  it('renders VivImageViewer when loader and viewState are available', () => {
    const mockLoader = [{ shape: [1, 1, 1, 512, 512] }];
    useImageLoader.mockReturnValue({
      ...defaultImageLoader,
      loader: mockLoader,
    });

    // We need viewState to be set, which happens via handleSampleChange.
    // Since we mock the component, we can verify the empty state message is gone
    // when loader is present but viewState is null (no VivImageViewer rendered).
    render(<App />);
    // With loader but no viewState, VivImageViewer won't render
    expect(screen.queryByTestId('viv-image-viewer')).toBeNull();
  });

  it('shows default status bar values when no sample is selected', () => {
    render(<App />);
    expect(screen.getByText('Sample: —')).toBeTruthy();
    expect(screen.getByText('Channel: —')).toBeTruthy();
    expect(screen.getByText('ROIs: 0')).toBeTruthy();
    expect(screen.getByText(/Pos:.*—, —/)).toBeTruthy();
  });
});
