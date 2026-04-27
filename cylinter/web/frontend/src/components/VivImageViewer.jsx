import React, { useMemo } from 'react';
import { VivViewer, DetailView, DETAIL_VIEW_ID } from '@hms-dbmi/viv';
import { COORDINATE_SYSTEM } from '@deck.gl/core';
import {
  EditableGeoJsonLayer,
  DrawPolygonMode,
  ModifyMode,
  ViewMode,
} from '@deck.gl-community/editable-layers';

/**
 * 核心渲染组件：Viv 图像 + EditableGeoJsonLayer ROI 叠加。
 *
 * 支持：
 * - roiVisible: 控制 ROI 层的显示/隐藏
 * - autoHighlight: 鼠标悬停时自动高亮 ROI 区域
 */
export default function VivImageViewer({
  loader, selections, contrastLimits, channelColors, channelsVisible,
  viewSize, viewState, onViewStateChange,
  geojson, editMode, selectedFeatureIndexes, onEdit, currentChannel,
  roiVisible = true,
}) {
  const mode = useMemo(() => {
    switch (editMode) {
      case 'draw': return DrawPolygonMode;
      case 'edit': return ModifyMode;
      default: return ViewMode;
    }
  }, [editMode]);

  // 创建 EditableGeoJsonLayer（仅在 roiVisible 时显示）
  const editableLayer = useMemo(() => {
    if (!roiVisible) return null;

    return new EditableGeoJsonLayer({
      id: 'roi-editable-layer-#detail#',
      data: geojson,
      mode,
      selectedFeatureIndexes,
      coordinateSystem: COORDINATE_SYSTEM.CARTESIAN,
      onEdit: ({ updatedData, editType, editContext }) => {
        if (editType === 'addFeature' && editContext?.featureIndexes) {
          const newData = { ...updatedData };
          newData.features = updatedData.features.map((f, i) => {
            if (editContext.featureIndexes.includes(i) && !f.properties?.channel) {
              return {
                ...f,
                properties: {
                  ...f.properties,
                  channel: currentChannel || '',
                  artifact_type: 'manual',
                  detection_method: 'web_ui',
                },
              };
            }
            return f;
          });
          onEdit(newData);
        } else {
          onEdit(updatedData);
        }
      },
      // 基础样式
      getFillColor: (feature, { index }) =>
        selectedFeatureIndexes.includes(index)
          ? [233, 69, 96, 40]
          : [52, 152, 219, 25],
      getLineColor: (feature, { index }) =>
        selectedFeatureIndexes.includes(index)
          ? [233, 69, 96, 200]
          : [52, 152, 219, 180],
      getLineWidth: 2,
      lineWidthUnits: 'pixels',
      editHandlePointRadiusScale: 2,
      editHandlePointRadiusMinPixels: 2,
      editHandlePointRadiusMaxPixels: 4,
      // 鼠标悬停高亮
      pickable: true,
      autoHighlight: true,
      highlightColor: [233, 69, 96, 80],
    });
  }, [geojson, mode, selectedFeatureIndexes, onEdit, currentChannel, roiVisible]);

  const detailView = useMemo(() => new DetailView({
    id: DETAIL_VIEW_ID,
    height: viewSize.height,
    width: viewSize.width,
  }), [viewSize]);

  if (!loader) return null;

  // 只在 layer 存在时传入
  const extraLayers = editableLayer ? [editableLayer] : [];

  return (
    <VivViewer
      views={[detailView]}
      layerProps={[{
        loader,
        selections,
        contrastLimits,
        colors: channelColors,
        channelsVisible,
      }]}
      viewStates={[{
        ...viewState,
        id: DETAIL_VIEW_ID,
      }]}
      onViewStateChange={onViewStateChange}
      deckProps={{
        layers: extraLayers,
        controller: { doubleClickZoom: false },
        onError: (error, layer) => {
          console.error('[VivImageViewer] deck.gl error:', error, 'layer:', layer?.id);
        },
      }}
    />
  );
}
