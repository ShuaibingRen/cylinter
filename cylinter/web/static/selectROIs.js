/**
 * selectROIs.js — CyLinter selectROIs Web Review 前端逻辑
 *
 * 功能：
 *  1. 从 GET /api/selectROIs/samples 获取样本列表
 *  2. 从 GET /api/selectROIs/image/{sample}/{channel} 获取图像元数据
 *  3. 在 Canvas 上渲染图像占位符（带通道/对比度信息）
 *  4. 从 GET /api/selectROIs/geojson/{sample} 加载已有 GeoJSON ROI
 *  5. 支持绘制、编辑、删除多边形 ROI
 *  6. 通道切换和对比度调整
 *  7. "Confirm" 按钮保存 GeoJSON 并触发 apply
 *
 * 依赖：纯 vanilla JS，无需构建步骤。
 * 图像渲染使用 Canvas 2D 占位符（Viv 需要 WebGL + ESM 构建环境，
 * 此处提供功能完整的 ROI 编辑架构，图像渲染可在后续集成 Viv 时替换）。
 *
 * 需求：8.5, 8.6, 8.7, 8.8
 */

(function () {
    "use strict";

    // ── State ────────────────────────────────────────────────
    const state = {
        samples: [],
        currentSample: null,
        channels: [],
        currentChannel: null,
        imageMetadata: null,
        contrastMin: 0,
        contrastMax: 65535,
        // GeoJSON FeatureCollection for current sample
        geojson: { type: "FeatureCollection", metadata: {}, features: [] },
        // Drawing / interaction mode: "view" | "drawPolygon" | "editHandle"
        mode: "view",
        selectedFeatureIndex: -1,
        // Drawing state
        drawingPoints: [],
        isDrawing: false,
        // Pan / zoom
        viewOffset: { x: 0, y: 0 },
        viewScale: 1.0,
        isPanning: false,
        panStart: { x: 0, y: 0 },
        // Edit handle dragging
        dragHandleInfo: null, // { featureIdx, ringIdx, pointIdx }
        // Image dimensions (from metadata)
        imageWidth: 1024,
        imageHeight: 1024,
    };

    // ── DOM refs ─────────────────────────────────────────────
    const selSample = document.getElementById("sel-sample");
    const selChannel = document.getElementById("sel-channel");
    const sliderMin = document.getElementById("slider-min");
    const sliderMax = document.getElementById("slider-max");
    const contrastMinVal = document.getElementById("contrast-min-val");
    const contrastMaxVal = document.getElementById("contrast-max-val");
    const btnView = document.getElementById("btn-view");
    const btnDraw = document.getElementById("btn-draw");
    const btnEdit = document.getElementById("btn-edit");
    const btnDeleteSelected = document.getElementById("btn-delete-selected");
    const btnConfirm = document.getElementById("btn-confirm");
    const canvas = document.getElementById("image-canvas");
    const ctx = canvas.getContext("2d");
    const statusText = document.getElementById("status-text");
    const statusCoords = document.getElementById("status-coords");
    const statusRoiCount = document.getElementById("status-roi-count");
    const roiListEl = document.getElementById("roi-list");
    const toastEl = document.getElementById("toast");

    // ── Helpers ───────────────────────────────────────────────

    /** Show a brief toast notification. */
    function showToast(msg, isError) {
        toastEl.textContent = msg;
        toastEl.className = "toast visible" + (isError ? " error" : "");
        clearTimeout(toastEl._timer);
        toastEl._timer = setTimeout(function () {
            toastEl.className = "toast";
        }, 2500);
    }

    /** Set status bar text. */
    function setStatus(text) {
        statusText.textContent = text;
    }

    /** Update ROI count in status bar. */
    function updateRoiCount() {
        var n = state.geojson.features.length;
        statusRoiCount.textContent = "ROIs: " + n;
        btnConfirm.disabled = false; // enable once we have data loaded
    }


    // ── API helpers ───────────────────────────────────────────

    /** Fetch JSON from API, return parsed object. */
    async function apiFetch(url, options) {
        try {
            var resp = await fetch(url, options);
            if (!resp.ok) {
                var detail = "";
                try {
                    var body = await resp.json();
                    detail = body.detail || resp.statusText;
                } catch (_) {
                    detail = resp.statusText;
                }
                throw new Error(detail);
            }
            return await resp.json();
        } catch (err) {
            showToast("API error: " + err.message, true);
            throw err;
        }
    }

    /** Load sample list from backend. */
    async function loadSamples() {
        setStatus("Loading samples…");
        var data = await apiFetch("/api/selectROIs/samples");
        state.samples = data.samples || [];
        // Populate dropdown
        selSample.innerHTML = "";
        if (state.samples.length === 0) {
            selSample.innerHTML = '<option value="">No samples</option>';
            setStatus("No samples available");
            return;
        }
        state.samples.forEach(function (s) {
            var opt = document.createElement("option");
            opt.value = s.name;
            opt.textContent = s.name + (s.has_geojson ? " ✓" : "");
            selSample.appendChild(opt);
        });
        // Auto-select first
        await selectSample(state.samples[0].name);
    }

    /** Select a sample: load image metadata + GeoJSON. */
    async function selectSample(sampleName) {
        state.currentSample = sampleName;
        setStatus("Loading sample: " + sampleName);

        // Load image metadata for first channel to get channel list
        try {
            // First, try to get metadata with a placeholder channel to get channel list
            var meta = await apiFetch(
                "/api/selectROIs/image/" +
                    encodeURIComponent(sampleName) +
                    "/" +
                    encodeURIComponent("__list__")
            );
            state.channels = meta.all_channels || [];
        } catch (_) {
            // If that fails, we'll get channels from a successful call below
            state.channels = [];
        }

        // Load GeoJSON
        await loadGeoJSON(sampleName);

        // If we don't have channels yet, try loading with first available info
        if (state.channels.length === 0) {
            // Populate with a placeholder
            selChannel.innerHTML = '<option value="">No channels</option>';
            setStatus("Ready — no channel info available");
            renderCanvas();
            return;
        }

        // Populate channel dropdown
        populateChannelDropdown();

        // Select first channel
        await selectChannel(state.channels[0]);
    }

    /** Populate channel dropdown from state.channels. */
    function populateChannelDropdown() {
        selChannel.innerHTML = "";
        state.channels.forEach(function (ch) {
            var opt = document.createElement("option");
            opt.value = ch;
            opt.textContent = ch;
            selChannel.appendChild(opt);
        });
    }

    /** Select a channel: load image metadata. */
    async function selectChannel(channelName) {
        state.currentChannel = channelName;
        selChannel.value = channelName;
        setStatus("Loading channel: " + channelName);

        try {
            var meta = await apiFetch(
                "/api/selectROIs/image/" +
                    encodeURIComponent(state.currentSample) +
                    "/" +
                    encodeURIComponent(channelName)
            );
            state.imageMetadata = meta;
            state.imageWidth = meta.width || 1024;
            state.imageHeight = meta.height || 1024;

            // Update channel list if we got it
            if (meta.all_channels && meta.all_channels.length > 0 && state.channels.length === 0) {
                state.channels = meta.all_channels;
                populateChannelDropdown();
                selChannel.value = channelName;
            }

            setStatus("Channel: " + channelName + " (" + meta.width + "×" + meta.height + ")");
        } catch (err) {
            state.imageMetadata = null;
            setStatus("Failed to load channel metadata");
        }

        resetView();
        renderCanvas();
    }

    /** Load GeoJSON for a sample. */
    async function loadGeoJSON(sampleName) {
        try {
            var data = await apiFetch(
                "/api/selectROIs/geojson/" + encodeURIComponent(sampleName)
            );
            state.geojson = data;
        } catch (_) {
            state.geojson = {
                type: "FeatureCollection",
                metadata: { sample: sampleName },
                features: [],
            };
        }
        state.selectedFeatureIndex = -1;
        updateRoiCount();
        updateRoiList();
    }

    /** Save GeoJSON for current sample. */
    async function saveGeoJSON() {
        if (!state.currentSample) return;
        setStatus("Saving GeoJSON…");
        try {
            await apiFetch(
                "/api/selectROIs/geojson/" +
                    encodeURIComponent(state.currentSample),
                {
                    method: "POST",
                    headers: { "Content-Type": "application/json" },
                    body: JSON.stringify(state.geojson),
                }
            );
            showToast("GeoJSON saved");
            setStatus("GeoJSON saved");
        } catch (err) {
            setStatus("Failed to save GeoJSON");
        }
    }

    /** Trigger apply on backend. */
    async function triggerApply() {
        setStatus("Applying ROI filtering…");
        btnConfirm.disabled = true;
        try {
            var result = await apiFetch("/api/selectROIs/apply", {
                method: "POST",
            });
            showToast(
                "Applied — kept " +
                    result.filtered_cell_count +
                    " / " +
                    result.original_cell_count +
                    " cells"
            );
            setStatus(
                "Applied: " +
                    result.filtered_cell_count +
                    " / " +
                    result.original_cell_count +
                    " cells kept"
            );
        } catch (err) {
            showToast("Apply failed: " + err.message, true);
            setStatus("Apply failed");
        }
        btnConfirm.disabled = false;
    }


    // ── Coordinate transforms ────────────────────────────────

    /** Convert screen (canvas pixel) coords to image coords. */
    function screenToImage(sx, sy) {
        return {
            x: (sx - state.viewOffset.x) / state.viewScale,
            y: (sy - state.viewOffset.y) / state.viewScale,
        };
    }

    /** Convert image coords to screen (canvas pixel) coords. */
    function imageToScreen(ix, iy) {
        return {
            x: ix * state.viewScale + state.viewOffset.x,
            y: iy * state.viewScale + state.viewOffset.y,
        };
    }

    /** Reset view to fit image in viewport. */
    function resetView() {
        var cw = canvas.width;
        var ch = canvas.height;
        var iw = state.imageWidth;
        var ih = state.imageHeight;
        var scale = Math.min(cw / iw, ch / ih) * 0.9;
        state.viewScale = scale;
        state.viewOffset.x = (cw - iw * scale) / 2;
        state.viewOffset.y = (ch - ih * scale) / 2;
    }

    // ── Canvas rendering ─────────────────────────────────────

    /** Resize canvas to fill viewport. */
    function resizeCanvas() {
        var viewport = document.getElementById("viewport");
        canvas.width = viewport.clientWidth;
        canvas.height = viewport.clientHeight;
        renderCanvas();
    }

    /** Main render function. */
    function renderCanvas() {
        var w = canvas.width;
        var h = canvas.height;
        ctx.clearRect(0, 0, w, h);

        // Draw image placeholder (dark rectangle with grid + info)
        drawImagePlaceholder();

        // Draw existing ROI polygons
        drawROIs();

        // Draw in-progress polygon
        drawDrawingPolygon();
    }

    /** Draw a placeholder for the image area. */
    function drawImagePlaceholder() {
        var tl = imageToScreen(0, 0);
        var br = imageToScreen(state.imageWidth, state.imageHeight);
        var rw = br.x - tl.x;
        var rh = br.y - tl.y;

        // Background
        ctx.fillStyle = "#1e1e2e";
        ctx.fillRect(tl.x, tl.y, rw, rh);

        // Grid lines
        ctx.strokeStyle = "#2a2a3e";
        ctx.lineWidth = 1;
        var gridStep = 100; // image pixels
        var step = gridStep * state.viewScale;
        if (step > 5) {
            ctx.beginPath();
            for (var gx = tl.x; gx <= br.x; gx += step) {
                ctx.moveTo(gx, tl.y);
                ctx.lineTo(gx, br.y);
            }
            for (var gy = tl.y; gy <= br.y; gy += step) {
                ctx.moveTo(tl.x, gy);
                ctx.lineTo(br.x, gy);
            }
            ctx.stroke();
        }

        // Border
        ctx.strokeStyle = "#444";
        ctx.lineWidth = 2;
        ctx.strokeRect(tl.x, tl.y, rw, rh);

        // Info text
        ctx.fillStyle = "#666";
        ctx.font = "14px monospace";
        ctx.textAlign = "center";
        var cx = tl.x + rw / 2;
        var cy = tl.y + rh / 2;

        if (state.imageMetadata) {
            ctx.fillText(
                state.currentSample + " — " + state.currentChannel,
                cx,
                cy - 20
            );
            ctx.fillText(
                state.imageWidth + " × " + state.imageHeight + " px",
                cx,
                cy + 5
            );
            ctx.fillText(
                "Contrast: [" + state.contrastMin + ", " + state.contrastMax + "]",
                cx,
                cy + 30
            );
            ctx.font = "11px monospace";
            ctx.fillStyle = "#555";
            ctx.fillText(
                "Image rendered via Viv when connected to OME-TIFF/Zarr source",
                cx,
                cy + 55
            );
        } else {
            ctx.fillText("Select a sample and channel", cx, cy);
        }
        ctx.textAlign = "start";
    }

    /** Draw all ROI polygons from GeoJSON. */
    function drawROIs() {
        var features = state.geojson.features;
        for (var i = 0; i < features.length; i++) {
            var feature = features[i];
            var geom = feature.geometry;
            if (!geom || geom.type !== "Polygon") continue;

            var isSelected = i === state.selectedFeatureIndex;
            var channel = (feature.properties && feature.properties.channel) || "";
            var isCurrentChannel = !state.currentChannel || channel === state.currentChannel || channel === "";

            // Determine color
            var strokeColor = isSelected ? "#e94560" : (isCurrentChannel ? "#3498db" : "#555");
            var fillColor = isSelected ? "rgba(233,69,96,0.15)" : (isCurrentChannel ? "rgba(52,152,219,0.1)" : "rgba(85,85,85,0.05)");

            var rings = geom.coordinates;
            for (var r = 0; r < rings.length; r++) {
                var ring = rings[r];
                if (ring.length < 3) continue;

                ctx.beginPath();
                var p0 = imageToScreen(ring[0][0], ring[0][1]);
                ctx.moveTo(p0.x, p0.y);
                for (var j = 1; j < ring.length; j++) {
                    var p = imageToScreen(ring[j][0], ring[j][1]);
                    ctx.lineTo(p.x, p.y);
                }
                ctx.closePath();

                ctx.fillStyle = fillColor;
                ctx.fill();
                ctx.strokeStyle = strokeColor;
                ctx.lineWidth = isSelected ? 2.5 : 1.5;
                ctx.stroke();

                // Draw edit handles if in edit mode and selected
                if (state.mode === "editHandle" && isSelected) {
                    for (var k = 0; k < ring.length - 1; k++) {
                        // skip closing point (same as first)
                        var hp = imageToScreen(ring[k][0], ring[k][1]);
                        ctx.fillStyle = "#e94560";
                        ctx.fillRect(hp.x - 4, hp.y - 4, 8, 8);
                        ctx.strokeStyle = "#fff";
                        ctx.lineWidth = 1;
                        ctx.strokeRect(hp.x - 4, hp.y - 4, 8, 8);
                    }
                }
            }
        }
    }

    /** Draw the polygon currently being drawn. */
    function drawDrawingPolygon() {
        if (state.mode !== "drawPolygon" || state.drawingPoints.length === 0) return;

        ctx.beginPath();
        var p0 = imageToScreen(state.drawingPoints[0][0], state.drawingPoints[0][1]);
        ctx.moveTo(p0.x, p0.y);
        for (var i = 1; i < state.drawingPoints.length; i++) {
            var p = imageToScreen(state.drawingPoints[i][0], state.drawingPoints[i][1]);
            ctx.lineTo(p.x, p.y);
        }

        ctx.strokeStyle = "#e94560";
        ctx.lineWidth = 2;
        ctx.setLineDash([6, 3]);
        ctx.stroke();
        ctx.setLineDash([]);

        // Draw vertices
        for (var j = 0; j < state.drawingPoints.length; j++) {
            var vp = imageToScreen(state.drawingPoints[j][0], state.drawingPoints[j][1]);
            ctx.fillStyle = "#e94560";
            ctx.beginPath();
            ctx.arc(vp.x, vp.y, 4, 0, Math.PI * 2);
            ctx.fill();
            ctx.strokeStyle = "#fff";
            ctx.lineWidth = 1;
            ctx.stroke();
        }
    }


    // ── ROI list sidebar ─────────────────────────────────────

    /** Update the ROI list in the sidebar. */
    function updateRoiList() {
        roiListEl.innerHTML = "";
        var features = state.geojson.features;
        if (features.length === 0) {
            roiListEl.innerHTML = '<div style="font-size:0.75rem;color:#666;padding:0.3rem">No ROIs</div>';
            return;
        }
        features.forEach(function (f, idx) {
            var channel = (f.properties && f.properties.channel) || "—";
            var method = (f.properties && f.properties.detection_method) || "";
            var div = document.createElement("div");
            div.className = "roi-item" + (idx === state.selectedFeatureIndex ? " selected" : "");
            div.innerHTML =
                '<span>ROI ' + (idx + 1) + ' <small style="color:#888">' + channel + '</small></span>' +
                '<span class="roi-delete" data-idx="' + idx + '">×</span>';
            div.addEventListener("click", function (e) {
                if (e.target.classList.contains("roi-delete")) {
                    deleteFeature(parseInt(e.target.dataset.idx, 10));
                } else {
                    state.selectedFeatureIndex = idx;
                    updateRoiList();
                    renderCanvas();
                }
            });
            roiListEl.appendChild(div);
        });
    }

    /** Delete a feature by index. */
    function deleteFeature(idx) {
        if (idx < 0 || idx >= state.geojson.features.length) return;
        state.geojson.features.splice(idx, 1);
        if (state.selectedFeatureIndex >= state.geojson.features.length) {
            state.selectedFeatureIndex = state.geojson.features.length - 1;
        }
        updateRoiCount();
        updateRoiList();
        renderCanvas();
    }

    // ── Hit testing ──────────────────────────────────────────

    /** Check if a point is inside a polygon (ray casting). */
    function pointInPolygon(px, py, ring) {
        var inside = false;
        for (var i = 0, j = ring.length - 1; i < ring.length; j = i++) {
            var xi = ring[i][0], yi = ring[i][1];
            var xj = ring[j][0], yj = ring[j][1];
            if ((yi > py) !== (yj > py) && px < ((xj - xi) * (py - yi)) / (yj - yi) + xi) {
                inside = !inside;
            }
        }
        return inside;
    }

    /** Find which feature (if any) contains the given image point. */
    function hitTestFeature(ix, iy) {
        // Search in reverse so topmost (last drawn) is found first
        for (var i = state.geojson.features.length - 1; i >= 0; i--) {
            var geom = state.geojson.features[i].geometry;
            if (!geom || geom.type !== "Polygon") continue;
            var ring = geom.coordinates[0];
            if (pointInPolygon(ix, iy, ring)) return i;
        }
        return -1;
    }

    /** Find the nearest edit handle to screen coords. Returns {featureIdx, ringIdx, pointIdx} or null. */
    function hitTestHandle(sx, sy, threshold) {
        if (state.selectedFeatureIndex < 0) return null;
        var feature = state.geojson.features[state.selectedFeatureIndex];
        if (!feature || !feature.geometry) return null;
        var rings = feature.geometry.coordinates;
        var best = null;
        var bestDist = threshold * threshold;
        for (var r = 0; r < rings.length; r++) {
            var ring = rings[r];
            for (var k = 0; k < ring.length - 1; k++) {
                var sp = imageToScreen(ring[k][0], ring[k][1]);
                var dx = sp.x - sx;
                var dy = sp.y - sy;
                var d2 = dx * dx + dy * dy;
                if (d2 < bestDist) {
                    bestDist = d2;
                    best = { featureIdx: state.selectedFeatureIndex, ringIdx: r, pointIdx: k };
                }
            }
        }
        return best;
    }

    // ── Mouse / interaction handlers ─────────────────────────

    /** Handle mouse down on canvas. */
    function onMouseDown(e) {
        var rect = canvas.getBoundingClientRect();
        var sx = e.clientX - rect.left;
        var sy = e.clientY - rect.top;
        var imgPt = screenToImage(sx, sy);

        if (state.mode === "view") {
            // Start panning
            state.isPanning = true;
            state.panStart.x = e.clientX - state.viewOffset.x;
            state.panStart.y = e.clientY - state.viewOffset.y;
            canvas.style.cursor = "grabbing";
            return;
        }

        if (state.mode === "editHandle") {
            // Check for handle hit
            var handle = hitTestHandle(sx, sy, 10);
            if (handle) {
                state.dragHandleInfo = handle;
                canvas.style.cursor = "move";
                return;
            }
            // Check for feature selection
            var fi = hitTestFeature(imgPt.x, imgPt.y);
            if (fi >= 0) {
                state.selectedFeatureIndex = fi;
                updateRoiList();
                renderCanvas();
            } else {
                state.selectedFeatureIndex = -1;
                updateRoiList();
                renderCanvas();
            }
            // Also allow panning with right-click or if nothing hit
            if (fi < 0 && !handle) {
                state.isPanning = true;
                state.panStart.x = e.clientX - state.viewOffset.x;
                state.panStart.y = e.clientY - state.viewOffset.y;
                canvas.style.cursor = "grabbing";
            }
            return;
        }

        if (state.mode === "drawPolygon") {
            // Left click adds a point
            if (e.button === 0) {
                // Check if clicking near first point to close
                if (state.drawingPoints.length >= 3) {
                    var fp = imageToScreen(state.drawingPoints[0][0], state.drawingPoints[0][1]);
                    var dx = fp.x - sx;
                    var dy = fp.y - sy;
                    if (Math.sqrt(dx * dx + dy * dy) < 12) {
                        finishDrawing();
                        return;
                    }
                }
                state.drawingPoints.push([imgPt.x, imgPt.y]);
                state.isDrawing = true;
                renderCanvas();
            }
            return;
        }
    }

    /** Handle mouse move on canvas. */
    function onMouseMove(e) {
        var rect = canvas.getBoundingClientRect();
        var sx = e.clientX - rect.left;
        var sy = e.clientY - rect.top;
        var imgPt = screenToImage(sx, sy);

        // Update coords in status bar
        statusCoords.textContent =
            "x: " + Math.round(imgPt.x) + "  y: " + Math.round(imgPt.y);

        // Panning
        if (state.isPanning) {
            state.viewOffset.x = e.clientX - state.panStart.x;
            state.viewOffset.y = e.clientY - state.panStart.y;
            renderCanvas();
            return;
        }

        // Handle dragging
        if (state.dragHandleInfo) {
            var info = state.dragHandleInfo;
            var ring = state.geojson.features[info.featureIdx].geometry.coordinates[info.ringIdx];
            ring[info.pointIdx] = [imgPt.x, imgPt.y];
            // If it's the first point, also update the closing point
            if (info.pointIdx === 0 && ring.length > 1) {
                ring[ring.length - 1] = [imgPt.x, imgPt.y];
            }
            renderCanvas();
            return;
        }

        // Cursor hints
        if (state.mode === "editHandle" && state.selectedFeatureIndex >= 0) {
            var h = hitTestHandle(sx, sy, 10);
            canvas.style.cursor = h ? "move" : "default";
        } else if (state.mode === "drawPolygon") {
            canvas.style.cursor = "crosshair";
        } else if (state.mode === "view") {
            canvas.style.cursor = "grab";
        }
    }

    /** Handle mouse up on canvas. */
    function onMouseUp(e) {
        if (state.isPanning) {
            state.isPanning = false;
            canvas.style.cursor = state.mode === "view" ? "grab" : "default";
        }
        if (state.dragHandleInfo) {
            state.dragHandleInfo = null;
            canvas.style.cursor = "default";
            updateRoiList();
        }
    }

    /** Handle mouse wheel for zoom. */
    function onWheel(e) {
        e.preventDefault();
        var rect = canvas.getBoundingClientRect();
        var sx = e.clientX - rect.left;
        var sy = e.clientY - rect.top;

        var zoomFactor = e.deltaY < 0 ? 1.1 : 1 / 1.1;
        var newScale = state.viewScale * zoomFactor;

        // Clamp scale
        if (newScale < 0.01) newScale = 0.01;
        if (newScale > 100) newScale = 100;

        // Zoom towards cursor
        state.viewOffset.x = sx - (sx - state.viewOffset.x) * (newScale / state.viewScale);
        state.viewOffset.y = sy - (sy - state.viewOffset.y) * (newScale / state.viewScale);
        state.viewScale = newScale;

        renderCanvas();
    }

    /** Handle double-click to finish drawing. */
    function onDblClick(e) {
        if (state.mode === "drawPolygon" && state.drawingPoints.length >= 3) {
            finishDrawing();
        }
    }

    /** Handle keydown for shortcuts. */
    function onKeyDown(e) {
        // Escape: cancel drawing or deselect
        if (e.key === "Escape") {
            if (state.mode === "drawPolygon" && state.drawingPoints.length > 0) {
                state.drawingPoints = [];
                state.isDrawing = false;
                renderCanvas();
            } else {
                state.selectedFeatureIndex = -1;
                updateRoiList();
                renderCanvas();
            }
        }
        // Delete: remove selected feature
        if (e.key === "Delete" || e.key === "Backspace") {
            if (state.selectedFeatureIndex >= 0) {
                deleteFeature(state.selectedFeatureIndex);
            }
        }
    }

    /** Finish drawing the current polygon and add it as a feature. */
    function finishDrawing() {
        if (state.drawingPoints.length < 3) {
            state.drawingPoints = [];
            state.isDrawing = false;
            renderCanvas();
            return;
        }

        // Close the ring
        var ring = state.drawingPoints.slice();
        ring.push([ring[0][0], ring[0][1]]);

        var feature = {
            type: "Feature",
            properties: {
                channel: state.currentChannel || "",
                artifact_type: "manual",
                detection_method: "web_ui",
            },
            geometry: {
                type: "Polygon",
                coordinates: [ring],
            },
        };

        state.geojson.features.push(feature);
        state.selectedFeatureIndex = state.geojson.features.length - 1;
        state.drawingPoints = [];
        state.isDrawing = false;

        updateRoiCount();
        updateRoiList();
        renderCanvas();
        showToast("ROI added");
    }


    // ── Mode switching ───────────────────────────────────────

    /** Set the interaction mode. */
    function setMode(mode) {
        state.mode = mode;
        // Cancel any in-progress drawing
        if (mode !== "drawPolygon") {
            state.drawingPoints = [];
            state.isDrawing = false;
        }
        // Update button styles
        document.querySelectorAll(".mode-btn").forEach(function (btn) {
            btn.classList.toggle("active", btn.dataset.mode === mode);
        });
        // Update cursor
        if (mode === "view") canvas.style.cursor = "grab";
        else if (mode === "drawPolygon") canvas.style.cursor = "crosshair";
        else canvas.style.cursor = "default";

        renderCanvas();
    }

    // ── Contrast sliders ─────────────────────────────────────

    function onContrastMinChange() {
        state.contrastMin = parseInt(sliderMin.value, 10);
        contrastMinVal.textContent = state.contrastMin;
        // Ensure min < max
        if (state.contrastMin >= state.contrastMax) {
            state.contrastMin = state.contrastMax - 1;
            sliderMin.value = state.contrastMin;
            contrastMinVal.textContent = state.contrastMin;
        }
        renderCanvas();
    }

    function onContrastMaxChange() {
        state.contrastMax = parseInt(sliderMax.value, 10);
        contrastMaxVal.textContent = state.contrastMax;
        // Ensure max > min
        if (state.contrastMax <= state.contrastMin) {
            state.contrastMax = state.contrastMin + 1;
            sliderMax.value = state.contrastMax;
            contrastMaxVal.textContent = state.contrastMax;
        }
        renderCanvas();
    }

    // ── Event wiring ─────────────────────────────────────────

    // Canvas mouse events
    canvas.addEventListener("mousedown", onMouseDown);
    canvas.addEventListener("mousemove", onMouseMove);
    canvas.addEventListener("mouseup", onMouseUp);
    canvas.addEventListener("wheel", onWheel, { passive: false });
    canvas.addEventListener("dblclick", onDblClick);
    canvas.addEventListener("contextmenu", function (e) { e.preventDefault(); });

    // Keyboard
    document.addEventListener("keydown", onKeyDown);

    // Sample dropdown
    selSample.addEventListener("change", function () {
        if (selSample.value) {
            selectSample(selSample.value);
        }
    });

    // Channel dropdown
    selChannel.addEventListener("change", function () {
        if (selChannel.value) {
            selectChannel(selChannel.value);
        }
    });

    // Contrast sliders
    sliderMin.addEventListener("input", onContrastMinChange);
    sliderMax.addEventListener("input", onContrastMaxChange);

    // Mode buttons
    btnView.addEventListener("click", function () { setMode("view"); });
    btnDraw.addEventListener("click", function () { setMode("drawPolygon"); });
    btnEdit.addEventListener("click", function () { setMode("editHandle"); });

    // Delete selected
    btnDeleteSelected.addEventListener("click", function () {
        if (state.selectedFeatureIndex >= 0) {
            deleteFeature(state.selectedFeatureIndex);
        } else {
            showToast("No ROI selected", true);
        }
    });

    // Confirm & Apply
    btnConfirm.addEventListener("click", async function () {
        await saveGeoJSON();
        await triggerApply();
    });

    // Window resize
    window.addEventListener("resize", resizeCanvas);

    // ── Initialization ───────────────────────────────────────

    resizeCanvas();
    loadSamples().catch(function (err) {
        setStatus("Failed to load samples");
        console.error("loadSamples error:", err);
    });

})();
