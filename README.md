## Automated QC Pipeline for Multiplex Microscopy — Headless Fork

This is an independent fork of [CyLinter](https://github.com/labsyspharm/cylinter) (v0.0.55) that replaces the original Napari/Qt interactive GUI with a fully automated headless pipeline and a lightweight browser-based review interface.

**Key differences from upstream:**
- All QC modules run automatically without a display, using statistical/ML methods (GMM, Otsu) to compute parameters — suitable for HPC clusters and cloud batch jobs
- Interactive review for `selectROIs` and `gating` is handled via a browser UI (`--web-review`) instead of Napari
- New `--refilter` mode lets you re-apply filters to any existing checkpoint without re-running the full pipeline
- Removed hard dependencies on `napari`, `magicgui`, `PyQt5`, `reportlab`, and `PyPDF2`

Upstream CyLinter is developed by [Greg Baker](https://github.com/gjbaker) at the [Laboratory of Systems Pharmacology](https://labsyspharm.org/), Harvard Medical School. See the [upstream project website](https://labsyspharm.github.io/cylinter/) for original documentation.

---

## Installation

This fork is not published to conda-forge or PyPI. Install directly from this repository.

### Prerequisites

- Python 3.9+
- [Miniconda](https://docs.conda.io/projects/miniconda/en/latest/) or [Anaconda](https://www.anaconda.com/) (recommended)

### Option A — pip (from source)

```bash
git clone <this-repo-url>
cd cylinter
pip install -e .
```

### Option B — conda environment (recommended)

Create a dedicated environment to avoid dependency conflicts:

```bash
git clone <this-repo-url>
cd cylinter

conda create -n cylinter python=3.10
conda activate cylinter
pip install -e .
```

### Web UI dependencies (optional)

The `--web-review` interface requires the React frontend to be built once:

```bash
cd cylinter/web/frontend
npm install
npm run build
```

### Verify installation

```bash
cylinter --help
```

---

## What's New

### Auto Mode & Headless Pipeline

All QC modules now support a fully automated (`auto`) execution mode. The pipeline can run end-to-end without a display or GUI, making it suitable for HPC clusters and cloud batch jobs. Each module internally follows a `compute → apply → generate_report` pattern:

- **compute** — automatically derives QC parameters (thresholds, cutoffs) using statistical/ML methods (GMM, Otsu, etc.)
- **apply** — filters the cell table using those parameters
- **generate_report** — writes an HTML review report to `<outDir>/reports/`

### Web Review UI (`--web-review`)

Two modules now have a browser-based review interface as an alternative to the previous Napari/Qt GUI:

- `--web-review selectROIs` — view OME-TIFF images, inspect and edit artifact ROI polygons (GeoJSON), save back to `outDir/geojson/`
- `--web-review gating` — adjust per-marker gating thresholds via sliders, preview cell counts in real time, save to `cylinter_report.yml`

### Fast Re-filter (`--refilter`)

After a full pipeline run, re-apply one or more module filters to any existing Parquet checkpoint without re-running the entire pipeline:

```bash
cylinter config.yml \
    --refilter selectROIs \
    --inpar checkpoints/setContrast.parquet \
    --outpar refiltered_output.parquet
```

Multiple modules can be chained with commas: `--refilter selectROIs,gating`.

### Parameter Overrides (`--override` / `--override-file`)

Override module parameters at the command line or via a YAML file. CLI values take precedence over file values.

```bash
# CLI override
cylinter config.yml --override intensityFilter sample_001=[0.5,8.0]

# YAML file override
cylinter config.yml --override-file overrides.yml
```

> **Note:** The override loading infrastructure is in place; per-module integration is ongoing. See `docs/cli_usage.md` for current status.

### Removed Dependencies

The Napari/Qt GUI stack (`napari`, `magicgui`, `PyQt5/6`, `reportlab`, `PyPDF2`) is no longer required for the core pipeline. Modules now use `matplotlib` with the `Agg` backend for headless rendering.

Removed config keys: `showAbChannels`, `hexbins`, `hexbinGridSize`.

---

## New & Changed Files

| File | Change |
|------|--------|
| `cylinter/cylinter.py` | New CLI flags: `--web-review`, `--override`, `--override-file`, `--report-dir`, `--refilter`, `--input-parquet`, `--output-parquet`; `--module` alias `--rerun` |
| `cylinter/pipeline.py` | `run_pipeline` accepts `overrides` and `report_dir`; dispatches refactored vs. passthrough modules; records run mode in QC Report |
| `cylinter/report_builder.py` | **New** — HTML report generator (base64-embedded figures, parameter tables) |
| `cylinter/override_loader.py` | **New** — CLI/YAML parameter override loader |
| `cylinter/refilter_engine.py` | **New** — standalone re-filter engine for post-hoc filtering |
| `cylinter/geojson_utils.py` | **New** — binary mask ↔ GeoJSON conversion; QuPath/FIJI compatible |
| `cylinter/web/` | **New** — Flask + React/Viv web review application |
| `cylinter/modules/*.py` | Refactored to `compute / apply / generate_report` structure; removed Napari/Qt dependencies |
| `cylinter/config.py` | Removed `showAbChannels`, `hexbins`, `hexbinGridSize` |
| `cylinter/components.py` | Removed seaborn color-code initialization block; removed deprecated QC params |
| `cylinter/utils.py` | Added `ModuleResult` dataclass; removed `napari` / `LassoSelector` imports; added custom layout detection helpers |
| `docs/cli_usage.md` | **New** — full CLI reference with workflow examples |

---

## Quick Start

```bash
# Run the full pipeline (headless, auto mode)
cylinter /path/to/cylinter_config.yml

# Resume from a specific module
cylinter /path/to/cylinter_config.yml --module intensityFilter

# Launch web review for ROI editing
cylinter /path/to/cylinter_config.yml --web-review selectROIs

# Re-filter without re-running the pipeline
cylinter /path/to/cylinter_config.yml \
    --refilter selectROIs \
    --inpar checkpoints/setContrast.parquet \
    --outpar refiltered.parquet
```

See [`docs/cli_usage.md`](docs/cli_usage.md) for the full CLI reference and workflow examples.
