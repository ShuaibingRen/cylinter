/**
 * gating.js — CyLinter Gating Web Review 前端逻辑
 *
 * 功能：
 *  1. 从 GET /api/gating/markers 获取标记/样本列表和已有阈值
 *  2. 允许从下拉菜单选择标记
 *  3. 为每个样本显示信号强度 vs 细胞面积的散点图（Canvas 2D）
 *  4. 在每个散点图上显示当前门控阈值的垂直线
 *  5. 提供滑块调整门控阈值，实时更新门控线
 *  6. "Save Threshold" 按钮将阈值 POST 到 /api/gating/threshold
 *  7. "Confirm All & Apply" 按钮触发 POST /api/gating/apply
 *  8. 显示门控值和细胞计数
 *
 * 依赖：纯 vanilla JS，无需构建步骤。
 * 需求：9.3, 9.4, 9.5
 */

(function () {
    "use strict";

    // ── State ────────────────────────────────────────────────
    var state = {
        markers: [],          // 可用标记列表
        samples: [],          // 样本列表
        gates: [],            // 所有 gate 信息 [{key, marker, sample, condition, replicate, threshold}, ...]
        currentMarker: null,  // 当前选中的标记
        scatterData: {},      // 缓存: "marker/sample" -> {signal_values, area_values, threshold, ...}
    };

    // ── DOM refs ─────────────────────────────────────────────
    var selMarker = document.getElementById("sel-marker");
    var scatterGrid = document.getElementById("scatter-grid");
    var loadingMsg = document.getElementById("loading-msg");
    var lblSummary = document.getElementById("lbl-summary");
    var statusText = document.getElementById("status-text");
    var toastEl = document.getElementById("toast");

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

    // ── Data loading ─────────────────────────────────────────

    /** Load marker list and gate info from backend. */
    async function loadMarkers() {
        setStatus("Loading markers…");
        loadingMsg.style.display = "block";
        scatterGrid.innerHTML = "";

        try {
            var data = await apiFetch("/api/gating/markers");
            state.markers = data.markers || [];
            state.samples = data.samples || [];
            state.gates = data.gates || [];
        } catch (err) {
            loadingMsg.textContent = "Failed to load markers: " + err.message;
            return;
        }

        if (state.markers.length === 0) {
            loadingMsg.textContent = "No markers available for gating.";
            setStatus("No markers");
            return;
        }

        // Populate marker dropdown
        selMarker.innerHTML = "";
        state.markers.forEach(function (m) {
            var opt = document.createElement("option");
            opt.value = m;
            opt.textContent = m;
            selMarker.appendChild(opt);
        });

        loadingMsg.style.display = "none";

        // Auto-select first marker
        await selectMarker(state.markers[0]);
    }

    /** Select a marker and load scatter data for all samples. */
    async function selectMarker(marker) {
        state.currentMarker = marker;
        selMarker.value = marker;
        scatterGrid.innerHTML = "";

        // Filter gates for this marker
        var markerGates = state.gates.filter(function (g) {
            return g.marker === marker;
        });

        updateSummary(markerGates);
        setStatus("Loading scatter data for " + marker + "…");

        // Load scatter data for each sample in parallel
        var loadPromises = markerGates.map(function (gateInfo) {
            return loadScatterForSample(marker, gateInfo);
        });

        await Promise.allSettled(loadPromises);
        setStatus("Marker: " + marker + " — " + markerGates.length + " samples");
    }

    /** Load scatter data for a single marker/sample and create the card. */
    async function loadScatterForSample(marker, gateInfo) {
        var sample = gateInfo.sample;
        var cacheKey = marker + "/" + sample;

        // Create card immediately with loading state
        var card = createSampleCard(gateInfo, null);
        scatterGrid.appendChild(card);

        try {
            var data = await apiFetch(
                "/api/gating/scatter/" +
                    encodeURIComponent(marker) + "/" +
                    encodeURIComponent(sample)
            );
            state.scatterData[cacheKey] = data;

            // Use server threshold if available, otherwise use gateInfo threshold
            var threshold = data.threshold != null ? data.threshold : gateInfo.threshold;

            // Re-render card with data
            updateSampleCard(card, gateInfo, data, threshold);
        } catch (err) {
            var canvasEl = card.querySelector(".scatter-canvas");
            if (canvasEl) {
                var ctx = canvasEl.getContext("2d");
                ctx.fillStyle = "#c0392b";
                ctx.font = "13px sans-serif";
                ctx.textAlign = "center";
                ctx.fillText("Failed to load data", canvasEl.width / 2, canvasEl.height / 2);
            }
        }
    }

    /** Update summary label. */
    function updateSummary(markerGates) {
        var total = markerGates.length;
        var withThreshold = markerGates.filter(function (g) {
            return g.threshold != null;
        }).length;
        lblSummary.textContent = total + " samples, " + withThreshold + " with thresholds";
    }

    // ── Card creation ────────────────────────────────────────

    /** Create a sample card element. */
    function createSampleCard(gateInfo, scatterData) {
        var card = document.createElement("div");
        card.className = "sample-card";
        card.dataset.sample = gateInfo.sample;
        card.dataset.key = gateInfo.key;

        // Header
        var header = document.createElement("div");
        header.className = "sample-card-header";
        header.innerHTML =
            '<h3>' + escapeHtml(gateInfo.sample) + '</h3>' +
            '<span class="meta">' + escapeHtml(gateInfo.condition) + ' / Rep ' + escapeHtml(gateInfo.replicate) + '</span>';
        card.appendChild(header);

        // Canvas
        var canvas = document.createElement("canvas");
        canvas.className = "scatter-canvas";
        canvas.width = 420;
        canvas.height = 280;
        card.appendChild(canvas);

        // Draw loading state
        var ctx = canvas.getContext("2d");
        ctx.fillStyle = "#666";
        ctx.font = "13px sans-serif";
        ctx.textAlign = "center";
        ctx.fillText("Loading…", canvas.width / 2, canvas.height / 2);

        // Gate controls (slider + value + save button)
        var controls = document.createElement("div");
        controls.className = "gate-controls";
        controls.innerHTML =
            '<label>Gate:</label>' +
            '<input type="range" class="gate-slider" min="0" max="1" step="0.001" value="0">' +
            '<span class="gate-value">—</span>' +
            '<span class="cell-count">—</span>' +
            '<button class="btn-reset-threshold" title="Reset to saved value" disabled>Reset</button>' +
            '<button class="btn-save-threshold">Save</button>';
        card.appendChild(controls);

        return card;
    }

    /** Update a sample card with loaded scatter data. */
    function updateSampleCard(card, gateInfo, scatterData, threshold) {
        var canvas = card.querySelector(".scatter-canvas");
        var slider = card.querySelector(".gate-slider");
        var gateValueEl = card.querySelector(".gate-value");
        var cellCountEl = card.querySelector(".cell-count");
        var saveBtn = card.querySelector(".btn-save-threshold");
        var resetBtn = card.querySelector(".btn-reset-threshold");

        // Track the saved threshold for reset
        var savedThreshold = threshold;

        // Compute data range for the slider
        var signalValues = scatterData.signal_values || [];
        var areaValues = scatterData.area_values || [];

        if (signalValues.length === 0) {
            var ctx = canvas.getContext("2d");
            ctx.clearRect(0, 0, canvas.width, canvas.height);
            ctx.fillStyle = "#666";
            ctx.font = "13px sans-serif";
            ctx.textAlign = "center";
            ctx.fillText("No data", canvas.width / 2, canvas.height / 2);
            return;
        }

        var sigMin = Infinity, sigMax = -Infinity;
        for (var i = 0; i < signalValues.length; i++) {
            if (signalValues[i] < sigMin) sigMin = signalValues[i];
            if (signalValues[i] > sigMax) sigMax = signalValues[i];
        }
        // Add small padding to range
        var sigRange = sigMax - sigMin;
        if (sigRange === 0) sigRange = 1;

        // Configure slider
        slider.min = sigMin;
        slider.max = sigMax;
        slider.step = sigRange / 1000;

        // Set initial threshold
        var currentThreshold = threshold != null ? threshold : (sigMin + sigMax) / 2;
        slider.value = currentThreshold;

        // Store data on the card for re-rendering
        card._scatterData = scatterData;
        card._sigMin = sigMin;
        card._sigMax = sigMax;
        card._gateInfo = gateInfo;

        // Render scatter plot
        renderScatter(canvas, scatterData, currentThreshold);

        // Update value display
        gateValueEl.textContent = currentThreshold.toFixed(4);
        updateCellCount(cellCountEl, signalValues, currentThreshold);

        // Slider input: real-time update
        slider.addEventListener("input", function () {
            var val = parseFloat(slider.value);
            gateValueEl.textContent = val.toFixed(4);
            renderScatter(canvas, scatterData, val);
            updateCellCount(cellCountEl, signalValues, val);
            saveBtn.classList.remove("saved");
            resetBtn.disabled = false;
        });

        // Reset button: restore to last saved value
        resetBtn.addEventListener("click", function () {
            slider.value = savedThreshold;
            gateValueEl.textContent = savedThreshold.toFixed(4);
            renderScatter(canvas, scatterData, savedThreshold);
            updateCellCount(cellCountEl, signalValues, savedThreshold);
            resetBtn.disabled = true;
            saveBtn.classList.remove("saved");
        });

        // Save button
        saveBtn.addEventListener("click", function () {
            var val = parseFloat(slider.value);
            saveThreshold(gateInfo, val, saveBtn);
            savedThreshold = val;
            resetBtn.disabled = true;
        });
    }

    /** Update cell count display based on threshold. */
    function updateCellCount(el, signalValues, threshold) {
        var above = 0;
        for (var i = 0; i < signalValues.length; i++) {
            if (signalValues[i] >= threshold) above++;
        }
        var total = signalValues.length;
        var pct = total > 0 ? ((above / total) * 100).toFixed(1) : "0.0";
        el.textContent = above + "/" + total + " (" + pct + "%)";
    }

    // ── Scatter plot rendering ───────────────────────────────

    /** Render a scatter plot on a canvas with a gate line. */
    function renderScatter(canvas, data, threshold) {
        var ctx = canvas.getContext("2d");
        var w = canvas.width;
        var h = canvas.height;

        // Margins
        var margin = { top: 15, right: 15, bottom: 35, left: 55 };
        var plotW = w - margin.left - margin.right;
        var plotH = h - margin.top - margin.bottom;

        ctx.clearRect(0, 0, w, h);

        var signalValues = data.signal_values || [];
        var areaValues = data.area_values || [];

        if (signalValues.length === 0) {
            ctx.fillStyle = "#666";
            ctx.font = "13px sans-serif";
            ctx.textAlign = "center";
            ctx.fillText("No data", w / 2, h / 2);
            return;
        }

        // Compute ranges
        var sigMin = Infinity, sigMax = -Infinity;
        var areaMin = Infinity, areaMax = -Infinity;
        for (var i = 0; i < signalValues.length; i++) {
            var s = signalValues[i];
            var a = areaValues[i];
            if (s < sigMin) sigMin = s;
            if (s > sigMax) sigMax = s;
            if (a < areaMin) areaMin = a;
            if (a > areaMax) areaMax = a;
        }
        var sigRange = sigMax - sigMin || 1;
        var areaRange = areaMax - areaMin || 1;

        // Add 5% padding
        sigMin -= sigRange * 0.05;
        sigMax += sigRange * 0.05;
        areaMin -= areaRange * 0.05;
        areaMax += areaRange * 0.05;
        sigRange = sigMax - sigMin;
        areaRange = areaMax - areaMin;

        // Scale functions
        function xScale(val) {
            return margin.left + ((val - sigMin) / sigRange) * plotW;
        }
        function yScale(val) {
            return margin.top + plotH - ((val - areaMin) / areaRange) * plotH;
        }

        // ── Plot background ──
        ctx.fillStyle = "#ffffff";
        ctx.fillRect(margin.left, margin.top, plotW, plotH);

        // ── Grid lines ──
        ctx.strokeStyle = "#e8e8e8";
        ctx.lineWidth = 0.5;
        var numGridLines = 5;
        ctx.beginPath();
        for (var gi = 0; gi <= numGridLines; gi++) {
            var gx = margin.left + (gi / numGridLines) * plotW;
            ctx.moveTo(gx, margin.top);
            ctx.lineTo(gx, margin.top + plotH);
            var gy = margin.top + (gi / numGridLines) * plotH;
            ctx.moveTo(margin.left, gy);
            ctx.lineTo(margin.left + plotW, gy);
        }
        ctx.stroke();

        // ── Density-colored scatter points (flow cytometry style) ──
        // Step 1: Build 2D histogram for density estimation
        var numBins = 64;
        var densityGrid = new Float32Array(numBins * numBins);
        var binIdxForPoint = new Int32Array(signalValues.length);

        for (var di = 0; di < signalValues.length; di++) {
            var bx = Math.floor(((signalValues[di] - sigMin) / sigRange) * (numBins - 1));
            var by = Math.floor(((areaValues[di] - areaMin) / areaRange) * (numBins - 1));
            bx = Math.max(0, Math.min(numBins - 1, bx));
            by = Math.max(0, Math.min(numBins - 1, by));
            var binIdx = by * numBins + bx;
            densityGrid[binIdx]++;
            binIdxForPoint[di] = binIdx;
        }

        // Step 2: Find max density for normalization
        var maxDensity = 0;
        for (var dk = 0; dk < densityGrid.length; dk++) {
            if (densityGrid[dk] > maxDensity) maxDensity = densityGrid[dk];
        }
        if (maxDensity === 0) maxDensity = 1;

        // Step 3: Build jet colormap LUT (256 entries)
        var jetLUT = new Array(256);
        for (var ci = 0; ci < 256; ci++) {
            var t = ci / 255;
            var r, g, b;
            if (t < 0.125)      { r = 0;   g = 0;   b = 128 + t * 1024; }
            else if (t < 0.375) { r = 0;   g = (t - 0.125) * 1020; b = 255; }
            else if (t < 0.625) { r = (t - 0.375) * 1020; g = 255; b = 255 - (t - 0.375) * 1020; }
            else if (t < 0.875) { r = 255; g = 255 - (t - 0.625) * 1020; b = 0; }
            else                { r = 255 - (t - 0.875) * 1020; g = 0; b = 0; }
            jetLUT[ci] = "rgb(" + Math.round(Math.max(0, Math.min(255, r))) + "," +
                                  Math.round(Math.max(0, Math.min(255, g))) + "," +
                                  Math.round(Math.max(0, Math.min(255, b))) + ")";
        }

        // Step 4: Create sorted indices (low density first, high density on top)
        var indices = [];
        for (var si = 0; si < signalValues.length; si++) indices.push(si);
        indices.sort(function (a, b) {
            return densityGrid[binIdxForPoint[a]] - densityGrid[binIdxForPoint[b]];
        });

        // Step 5: Downsample if needed
        var maxPoints = 8000;
        var drawStep = 1;
        if (indices.length > maxPoints) {
            drawStep = Math.ceil(indices.length / maxPoints);
        }

        // Step 6: Draw points colored by density
        for (var dj = 0; dj < indices.length; dj += drawStep) {
            var idx = indices[dj];
            var density = densityGrid[binIdxForPoint[idx]];
            var norm = Math.sqrt(density / maxDensity); // sqrt for better contrast
            var colorIdx = Math.round(norm * 255);
            colorIdx = Math.max(0, Math.min(255, colorIdx));

            ctx.fillStyle = jetLUT[colorIdx];
            var px = xScale(signalValues[idx]);
            var py = yScale(areaValues[idx]);
            ctx.fillRect(px, py, 2, 2);
        }

        // ── Gate threshold line (vertical) ──
        if (threshold != null) {
            var gateX = xScale(threshold);
            if (gateX >= margin.left && gateX <= margin.left + plotW) {
                ctx.strokeStyle = "#e94560";
                ctx.lineWidth = 2;
                ctx.setLineDash([6, 3]);
                ctx.beginPath();
                ctx.moveTo(gateX, margin.top);
                ctx.lineTo(gateX, margin.top + plotH);
                ctx.stroke();
                ctx.setLineDash([]);

                // Gate value label
                ctx.fillStyle = "#e94560";
                ctx.font = "10px monospace";
                ctx.textAlign = "center";
                ctx.fillText(threshold.toFixed(3), gateX, margin.top - 3);
            }
        }

        // ── Axes ──
        ctx.strokeStyle = "#333";
        ctx.lineWidth = 1;
        ctx.beginPath();
        // X axis
        ctx.moveTo(margin.left, margin.top + plotH);
        ctx.lineTo(margin.left + plotW, margin.top + plotH);
        // Y axis
        ctx.moveTo(margin.left, margin.top);
        ctx.lineTo(margin.left, margin.top + plotH);
        ctx.stroke();

        // ── Axis labels ──
        ctx.fillStyle = "#ccc";
        ctx.font = "11px sans-serif";
        ctx.textAlign = "center";
        ctx.fillText("Signal Intensity", margin.left + plotW / 2, h - 5);

        ctx.save();
        ctx.translate(12, margin.top + plotH / 2);
        ctx.rotate(-Math.PI / 2);
        ctx.fillText("Cell Area", 0, 0);
        ctx.restore();

        // ── Tick labels ──
        ctx.fillStyle = "#e0e0e0";
        ctx.font = "9px monospace";
        ctx.textAlign = "center";
        for (var ti = 0; ti <= numGridLines; ti++) {
            var tickVal = sigMin + (ti / numGridLines) * sigRange;
            var tickX = margin.left + (ti / numGridLines) * plotW;
            ctx.fillText(formatTickValue(tickVal), tickX, margin.top + plotH + 14);
        }
        ctx.textAlign = "right";
        for (var tj = 0; tj <= numGridLines; tj++) {
            var tickValY = areaMin + (tj / numGridLines) * areaRange;
            var tickY = margin.top + plotH - (tj / numGridLines) * plotH;
            ctx.fillText(formatTickValue(tickValY), margin.left - 5, tickY + 3);
        }

        // ── Plot border ──
        ctx.strokeStyle = "#ccc";
        ctx.lineWidth = 1;
        ctx.strokeRect(margin.left, margin.top, plotW, plotH);
    }

    /** Format a tick value for display. */
    function formatTickValue(val) {
        if (Math.abs(val) >= 1000) return (val / 1000).toFixed(1) + "k";
        if (Math.abs(val) >= 1) return val.toFixed(1);
        return val.toFixed(3);
    }

    // ── Threshold saving ─────────────────────────────────────

    /** Save a threshold for a marker/sample combination. */
    async function saveThreshold(gateInfo, value, saveBtn) {
        setStatus("Saving threshold for " + gateInfo.sample + "…");
        try {
            await apiFetch("/api/gating/threshold", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({
                    marker: gateInfo.marker,
                    sample: gateInfo.sample,
                    condition: gateInfo.condition,
                    replicate: gateInfo.replicate,
                    threshold: value,
                }),
            });
            showToast("Threshold saved: " + value.toFixed(4));
            setStatus("Threshold saved for " + gateInfo.sample);
            saveBtn.classList.add("saved");
            saveBtn.textContent = "Saved ✓";
            setTimeout(function () {
                saveBtn.textContent = "Save";
            }, 2000);

            // Update local gate info
            gateInfo.threshold = value;
            updateSummary(state.gates.filter(function (g) {
                return g.marker === state.currentMarker;
            }));
        } catch (err) {
            setStatus("Failed to save threshold");
        }
    }

    // ── Utility ──────────────────────────────────────────────

    /** Escape HTML special characters. */
    function escapeHtml(str) {
        if (!str) return "";
        return String(str)
            .replace(/&/g, "&amp;")
            .replace(/</g, "&lt;")
            .replace(/>/g, "&gt;")
            .replace(/"/g, "&quot;");
    }

    // ── Event wiring ─────────────────────────────────────────

    // Marker dropdown
    selMarker.addEventListener("change", function () {
        if (selMarker.value) {
            selectMarker(selMarker.value);
        }
    });

    // Handle canvas resize on window resize
    window.addEventListener("resize", function () {
        // Re-render all visible scatter plots
        var cards = scatterGrid.querySelectorAll(".sample-card");
        cards.forEach(function (card) {
            if (card._scatterData) {
                var canvas = card.querySelector(".scatter-canvas");
                var slider = card.querySelector(".gate-slider");
                var threshold = parseFloat(slider.value);
                renderScatter(canvas, card._scatterData, threshold);
            }
        });
    });

    // ── Initialization ───────────────────────────────────────

    loadMarkers().catch(function (err) {
        setStatus("Failed to load markers");
        loadingMsg.textContent = "Failed to load markers. Check server connection.";
        console.error("loadMarkers error:", err);
    });

})();
