# AGENTS.md

## Cursor Cloud specific instructions

### Project overview

CyLinter is a Python CLI application for quality control of multiplex microscopy images. It uses Napari (image viewer) + PyQt5 for interactive GUI modules. See `README.md` for details.

### Running CyLinter

```bash
export QT_QPA_PLATFORM=offscreen
export PATH="$HOME/.local/bin:$PATH"
cylinter <path-to-config.yml> [--module <module_name>]
```

- **`QT_QPA_PLATFORM=offscreen`** is required in headless environments (no physical display). Without it, Qt will crash looking for an X11 display.
- Several pipeline modules (`selectROIs`, `intensityFilter`, `areaFilter`, `cycleCorrelation`, `pruneOutliers`, `setContrast`, `clustering`) open interactive Napari GUI windows and block for user input — they cannot be fully automated in a headless Cloud VM.
- Non-interactive modules (`aggregateData`, `logTransform`, `metaQC`, `PCA`, `clustermap`, `frequencyStats`, `curateThumbnails`) can run headlessly.

### System dependencies

The following system packages must be installed for PyQt5 and headless rendering:

```
xvfb libgl1 libegl1 libxrandr2 libxss1 libxcursor1 libxcomposite1
libasound2t64 libxi6 libxtst6 libglib2.0-0 libfontconfig1
libxkbcommon-x11-0 libdbus-1-3 ffmpeg libxcb-cursor0 libxcb-icccm4
libxcb-keysyms1 libxcb-shape0 libcairo2-dev pkg-config
```

### Testing

There are **no automated tests** in this repository. The only way to validate is:
1. `python -c "import cylinter"` — verify the package imports
2. `cylinter --help` — verify the CLI entry point
3. Run the pipeline with a YAML config and sample data to test individual modules

### Key gotchas

- `opencv-python` is pinned to `4.8.*` to avoid PyQt5 conflicts. Do not upgrade.
- `numpy` must be `<2` and `zarr` must be `<3` per `pyproject.toml` constraints.
- `tifffile` is pinned to `<2023.7`.
- The build backend is `poetry.core.masonry.api`; install with `pip install -e .` (not `poetry install`).
- `libcairo2-dev` is required for building `pycairo` (dependency of `svglib`).
