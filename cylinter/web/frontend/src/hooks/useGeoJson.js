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
