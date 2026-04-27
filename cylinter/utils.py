import os
import sys
import re
import glob
import yaml
import logging
from dataclasses import dataclass, field
from typing import Any, Dict, Optional
import warnings

import numpy as np
import pandas as pd

import math
from natsort import natsorted

import seaborn as sns
from matplotlib import colors
import matplotlib.pyplot as plt
from matplotlib.path import Path
from matplotlib.colors import TwoSlopeNorm

import zarr
import dask.array as da
import tifffile

import skimage
from skimage.filters.rank import minimum as rank_min
from skimage.filters.rank import maximum as rank_max
from skimage.filters.rank import gradient, mean
from skimage.measure import label 

from skimage.morphology import disk, h_maxima, flood, local_maxima
from skimage.exposure import rescale_intensity

from scipy.stats import norm
from scipy.signal import argrelextrema
from sklearn.mixture import GaussianMixture

logger = logging.getLogger(__name__)

SUPPORTED_EXTENSIONS = ['.csv']


@dataclass
class ModuleResult:
    """模块 compute 函数的统一返回类型"""
    params: Dict[str, Any]           # 自动计算的参数（写入 QC Report）
    review_data: Optional[Any] = None  # 用于生成审查报告的数据（图表、统计等）
    metadata: Dict[str, Any] = field(default_factory=dict)  # 额外元数据


def log_banner(log_function, msg):
    """Call log_function with a blank line, msg, and an underline."""
    
    log_function("")
    log_function(msg)
    log_function("-" * len(msg))


def log_multiline(log_function, msg):
    """Call log_function once for each line of msg."""
    
    for line in msg.split("\n"):
        log_function(line)


def _check_custom_single_sample_layout(self):
    """检测自定义的单样本/多样本目录布局。

    支持两种模式，通过自动检测区分：

    **单样本模式** — inDir 本身就是样本目录::

        inDir (= 5G/)
        ├── ometiff/5G__5G__5G.ome.tiff
        ├── masks/5G__5G__5G.segmentation.ome.tiff
        ├── quant/5G__5G__5G.csv
        └── markers.csv

    **多样本模式** — inDir 是父目录，每个子目录是一个样本::

        inDir/
        ├── 5G/
        │   ├── ometiff/5G__5G__5G.ome.tiff
        │   ├── masks/5G__5G__5G.segmentation.ome.tiff
        │   ├── quant/5G__5G__5G.csv
        │   └── markers.csv
        └── 6A/
            ├── ometiff/6A__6A__6A.ome.tiff
            └── ...

    文件名模式: {sample}__{sample}__{sample}.xxx
    没有单独的分割轮廓文件（SEG），SEG 请求回退到 MASK。

    Returns:
        ('custom_single_sample', markers_filepath) 或
        ('custom_multi_sample', markers_filepath) 如果匹配成功，
        否则 None
    """
    indir = str(self.inDir)

    # ── 检测单样本模式：inDir 下直接有 ometiff/ 子目录 ──
    if os.path.isdir(os.path.join(indir, 'ometiff')):
        # inDir 本身就是样本目录
        sample_key = list(self.sampleNames.keys())[0]
        prefix = f'{sample_key}__{sample_key}__{sample_key}'

        # 验证必需文件
        markers_path = os.path.join(indir, 'markers.csv')
        if not os.path.isfile(markers_path):
            logger.info(f'Aborting; markers.csv not found in {indir}')
            sys.exit()

        tif_matches = glob.glob(
            os.path.join(indir, 'ometiff', f'{prefix}.ome.tif*'))
        if not tif_matches:
            logger.info(f'Aborting; OME-TIFF not found: '
                        f'{indir}/ometiff/{prefix}.ome.tif*')
            sys.exit()

        mask_matches = glob.glob(
            os.path.join(indir, 'masks', f'{prefix}*.tif*'))
        if not mask_matches:
            logger.info(f'Aborting; segmentation mask not found: '
                        f'{indir}/masks/{prefix}*.tif*')
            sys.exit()

        csv_path = os.path.join(indir, 'quant', f'{prefix}.csv')
        if not os.path.isfile(csv_path):
            logger.info(f'Aborting; CSV not found: {csv_path}')
            sys.exit()

        return 'custom_single_sample', markers_path

    # ── 检测多样本模式：inDir 下的子目录含有 ometiff/ ──
    first_key = list(self.sampleNames.keys())[0]
    first_sample_dir = os.path.join(indir, first_key)

    if not os.path.isdir(first_sample_dir):
        return None
    if not os.path.isdir(os.path.join(first_sample_dir, 'ometiff')):
        return None

    # 验证所有样本
    markers_list = []
    for key in self.sampleNames.keys():
        sample_dir = os.path.join(indir, key)
        prefix = f'{key}__{key}__{key}'

        if not os.path.isdir(sample_dir):
            logger.info(f'Aborting; sample directory not found: {sample_dir}')
            sys.exit()

        markers_path = os.path.join(sample_dir, 'markers.csv')
        if not os.path.isfile(markers_path):
            logger.info(f'Aborting; markers.csv not found in {sample_dir}')
            sys.exit()
        markers_list.append(pd.read_csv(markers_path))

        tif_matches = glob.glob(
            os.path.join(sample_dir, 'ometiff', f'{prefix}.ome.tif*'))
        if not tif_matches:
            logger.info(f'Aborting; OME-TIFF not found for sample {key}')
            sys.exit()

        mask_matches = glob.glob(
            os.path.join(sample_dir, 'masks', f'{prefix}*.tif*'))
        if not mask_matches:
            logger.info(f'Aborting; segmentation mask not found for sample {key}')
            sys.exit()

        csv_path = os.path.join(sample_dir, 'quant', f'{prefix}.csv')
        if not os.path.isfile(csv_path):
            logger.info(f'Aborting; CSV not found: {csv_path}')
            sys.exit()

    # 验证所有 markers.csv 一致
    if len(markers_list) > 1:
        if not all(m.equals(markers_list[0]) for m in markers_list):
            logger.info('Aborting; markers.csv files differ between samples.')
            sys.exit()

    markers_filepath = os.path.join(indir, first_key, 'markers.csv')
    return 'custom_multi_sample', markers_filepath


def input_check(self):

    # check for redundant sampleMetadata keys
    if len(set(self.sampleNames.keys())) != len(self.sampleNames.keys()):
        logger.info('Aborting; sampleMetadata contains redundant keys.')
        sys.exit()
    
    contents = os.listdir(self.inDir)

    # ── Check for custom per-sample directory layout ──────────────────
    # Layout: inDir/{sample}/ometiff/{X}__{X}__{X}.ome.tiff
    #                        masks/{X}__{X}__{X}.segmentation.ome.tiff
    #                        quant/{X}__{X}__{X}.csv
    #                        markers.csv
    custom_match = _check_custom_single_sample_layout(self)
    if custom_match is not None:
        return custom_match

    # check whether input directory contains expected files and folders:
    if any(element not in contents for element in
           ['cylinter_config.yml', 'markers.csv', 'csv', 'tif', 'seg', 'mask']):

        ##########################################################################################
        # if not, check for mcmicro input directory
        
        # test for TMA data
        if 'dearray' in contents:
            try:
                markers = pd.read_csv(os.path.join(self.inDir, 'markers.csv'))
            except FileNotFoundError:
                logger.info(
                    'Aborting; markers.csv file not found. Include markers.csv '
                    'or ensure input file path ("inDir") is correct in cylinter_config.yml'
                )
                sys.exit()
            
            for key in self.sampleNames.keys():

                sample_name = key.split('--')[0]
                segmentation_method = key.split('--')[1].split('_')[0]
                segmentation_object = key.split('--')[1].split('_')[1]

                try:
                    glob.glob(
                        os.path.join(self.inDir, 'quantification', f'{key}*.csv'))[0]
                except IndexError:
                    logger.info(
                        f'sampleMetadata key {sample_name} in cylinter_config.yml does '
                        'not match a CSV filename.'
                    )
                    sys.exit()

                try:
                    glob.glob(
                        os.path.join(
                            self.inDir, 'dearray', f'{sample_name}*.tif'))[0] 
                except IndexError:
                    logger.info(f'Aborting; OME-TIFF for sample {sample_name} not found.')
                    sys.exit()

                try:
                    glob.glob(
                        os.path.join(self.inDir, 'qc/s3seg',
                                     f"{segmentation_method}-{sample_name}", 
                                     f"{segmentation_object}*.tif"))[0]
                except IndexError:
                    logger.info(f'Aborting; segmentation outlines for sample {sample_name} '
                                'not found.'
                                )
                    sys.exit()
                
                try:
                    glob.glob(
                        os.path.join(self.inDir, 'segmentation',
                                     f"{segmentation_method}-{sample_name}",
                                     f"{segmentation_object}*.tif"))[0]
                except IndexError:
                    logger.info(f'Aborting; segmentation mask for sample {sample_name} '
                                'not found.'
                                )
                    sys.exit()

            markers_filepath = os.path.join(self.inDir, 'markers.csv')
            return 'mcmicro_TMA', markers_filepath

        else:
            # test for WSI data

            try:
                markers = pd.read_csv(os.path.join(self.inDir, 'markers.csv'))
            except FileNotFoundError:
                logger.info(
                    'Aborting; markers.csv file not found. Include markers.csv '
                    'or ensure input file path ("inDir") is correct in cylinter_config.yml')
                sys.exit()
            
            # check that samples specified in cylinter_config.yml each have
            # a csv, tif, seg, and mask file
            markers_list = []
            for key in self.sampleNames.keys():
                
                sample_name = key.split('--')[0]
                segmentation_method = key.split('--')[1].split('_')[0]
                segmentation_object = key.split('--')[1].split('_')[1]

                try:
                    markers = pd.read_csv(os.path.join(self.inDir, sample_name, 'markers.csv'))
                    markers_list.append(markers)
                except FileNotFoundError:
                    logger.info(f'Aborting; markers.csv file for sample {sample_name} not found.')
                    sys.exit()
                
                try:
                    glob.glob(
                        os.path.join(self.inDir, sample_name, 'quantification', f'{key}*.csv'))[0]
                except IndexError:
                    logger.info(
                        f'sampleMetadata key {sample_name} in cylinter_config.yml does '
                        'not match a CSV filename.'
                    )
                    sys.exit()
                
                try:
                    glob.glob(
                        os.path.join(
                            self.inDir, sample_name, 'registration', f'{sample_name}*.tif'))[0] 
                except IndexError:
                    logger.info(f'Aborting; OME-TIFF for sample {sample_name} not found.')
                    sys.exit()

                try:
                    glob.glob(
                        os.path.join(self.inDir, sample_name, 'qc/s3seg',
                                     f"{segmentation_method}-{sample_name}", 
                                     f"{segmentation_object}*.tif"))[0]
                except IndexError:
                    logger.info(f'Aborting; segmentation outlines for sample {sample_name} '
                                'not found.'
                                )
                    sys.exit()
                
                try:
                    glob.glob(
                        os.path.join(self.inDir, sample_name, 'segmentation',
                                     f"{segmentation_method}-{sample_name}",
                                     f"{segmentation_object}*.tif"))[0]
                except IndexError:
                    logger.info(f'Aborting; segmentation mask for sample {sample_name} '
                                'not found.')
                    sys.exit()

            # check that all markers.csv files are identical (if not, which is one is correct?)
            if not all(markers.equals(markers_list[0]) for markers in markers_list):
                logger.info('Aborting; markers.csv files differ between samples.')
                sys.exit()
            
            markers_filepath = os.path.join(
                self.inDir, list(self.sampleNames.keys())[0].split('--')[0], 'markers.csv'
            )
            return 'mcmicro_WSI', markers_filepath

        ##########################################################################################

    # next, check that csv, tif, seg, and mask subdirectories each contain files for all samples
    csv_names = set(
        [os.path.basename(path).rsplit('.', 1)[0] for path
         in glob.glob(os.path.join(self.inDir, 'csv', '*.csv'))]
    )

    tif_names = set(
        [os.path.basename(path) for path in glob.glob(os.path.join(self.inDir, 'tif', '*.tif'))]
    )
    if all('ome.tif' in s for s in tif_names):
        tif_names = set(
            [os.path.basename(path).rsplit('.ome.tif', 1)[0] for path
             in glob.glob(os.path.join(self.inDir, 'tif', '*.tif'))]
        )
    elif all('.tif' in s for s in tif_names):
        tif_names = set(
            [os.path.basename(path).rsplit('.tif', 1)[0] for path
             in glob.glob(os.path.join(self.inDir, 'tif', '*.tif'))]
        )
    else:
        logger.info(
            'Aborting; file names in "tif" folder have different extensions. '
            'Ensure consistent use of file extensions (".tif" or ".ome.tif")'
        )
        sys.exit()

    seg_names = set(
        [os.path.basename(path) for path in glob.glob(os.path.join(self.inDir, 'seg', '*.tif'))]
    )
    if all('ome.tif' in s for s in seg_names):
        seg_names = set(
            [os.path.basename(path).rsplit('.ome.tif', 1)[0] for path
             in glob.glob(os.path.join(self.inDir, 'seg', '*.tif'))]
        )
    elif all('.tif' in s for s in seg_names):
        seg_names = set(
            [os.path.basename(path).rsplit('.tif', 1)[0] for path
             in glob.glob(os.path.join(self.inDir, 'seg', '*.tif'))]
        )
    else:
        logger.info(
            'Aborting; file names in "seg" folder have different extensions. '
            'Ensure consistent use of file extensions (".tif" or ".ome.tif")'
        )
        sys.exit()

    mask_names = set(
        [os.path.basename(path) for path in glob.glob(os.path.join(self.inDir, 'mask', '*.tif'))]
    )
    if all('ome.tif' in s for s in mask_names):
        mask_names = set(
            [os.path.basename(path).rsplit('.ome.tif', 1)[0] for path
             in glob.glob(os.path.join(self.inDir, 'mask', '*.tif'))]
        )
    elif all('.tif' in s for s in mask_names):
        mask_names = set(
            [os.path.basename(path).rsplit('.tif', 1)[0] for path
             in glob.glob(os.path.join(self.inDir, 'mask', '*.tif'))]
        )
    else:
        logger.info(
            'Aborting; file names in "mask" folder have different extensions. '
            'Ensure consistent use of file extensions (".tif" or ".ome.tif")'
        )
        sys.exit()

    if not all(s == csv_names for s in [csv_names, tif_names, seg_names, mask_names]):
        logger.info(
            'Aborting; check that "csv", "tif", "seg", and "mask" folders all contain the same '
            'number of files with matching names. TIF/OME-TIFF files should end in '
            '".tif", not ".tiff")'
        )
        sys.exit()
    
    # check that file names specified in cylinter_config.yml are contained in input directory
    if not set(self.sampleNames.keys()).issubset(csv_names):
        logger.info(
            'Aborting; at least 1 sampleMetadata key in cylinter_config.yml '
            'does not match a CSV filename.'
        )
        sys.exit()

    markers_filepath = os.path.join(self.inDir, 'markers.csv')
    return 'standard', markers_filepath


def get_filepath(self, check, sample, file_type):

    sampleMetadata_key = next(
        (key for key, val in self.sampleNames.items() if val == sample), None
    )

    if check == 'standard':
        if file_type == 'CSV':
            file_path = os.path.join(self.inDir, 'csv', f"{sampleMetadata_key}.csv")
        if file_type == 'TIF':
            file_path = glob.glob(
                os.path.join(self.inDir, 'tif', f"{sampleMetadata_key}.*tif"))[0]
        if file_type == 'SEG':
            file_path = glob.glob(
                os.path.join(self.inDir, 'seg', f"{sampleMetadata_key}.*tif"))[0]
        if file_type == 'MASK':
            file_path = glob.glob(
                os.path.join(self.inDir, 'mask', f"{sampleMetadata_key}.*tif"))[0]

    elif check == 'mcmicro_TMA':
        sample_name = sampleMetadata_key.split('--')[0]
        segmentation_method = sampleMetadata_key.split('--')[1].split('_')[0]
        segmentation_object = sampleMetadata_key.split('--')[1].split('_')[1]

        if file_type == 'CSV':
            file_path = os.path.join(
                self.inDir, 'quantification', f'{sampleMetadata_key}.csv'
            )
        if file_type == 'TIF':
            file_path = glob.glob(
                os.path.join(self.inDir, 'dearray', f"{sample_name}.*tif"))[0]
        if file_type == 'SEG':
            file_path = glob.glob(
                os.path.join(self.inDir, 'qc/s3seg',
                             f"{segmentation_method}-{sample_name}", 
                             f"{segmentation_object}*.tif"))[0]
        if file_type == 'MASK':
            file_path = glob.glob(
                os.path.join(self.inDir, 'segmentation',
                             f"{segmentation_method}-{sample_name}", 
                             f"{segmentation_object}*.tif"))[0]

    elif check == 'mcmicro_WSI':
        sample_name = sampleMetadata_key.split('--')[0]
        segmentation_method = sampleMetadata_key.split('--')[1].split('_')[0]
        segmentation_object = sampleMetadata_key.split('--')[1].split('_')[1]
        
        if file_type == 'CSV':
            file_path = os.path.join(
                self.inDir, sample_name, 'quantification', f'{sampleMetadata_key}.csv'
            )
        if file_type == 'TIF':
            file_path = glob.glob(
                os.path.join(self.inDir, sample_name, 'registration', f"{sample_name}.*tif"))[0]
        if file_type == 'SEG':
            file_path = glob.glob(
                os.path.join(self.inDir, sample_name, 'qc/s3seg',
                             f"{segmentation_method}-{sample_name}", 
                             f"{segmentation_object}*.tif"))[0]
        if file_type == 'MASK':
            file_path = glob.glob(
                os.path.join(self.inDir, sample_name, 'segmentation',
                             f"{segmentation_method}-{sample_name}", 
                             f"{segmentation_object}*.tif"))[0]

    elif check == 'custom_single_sample':
        # 单样本模式: inDir 本身就是样本目录
        #   inDir/ometiff/{key}__{key}__{key}.ome.tiff
        #   inDir/masks/{key}__{key}__{key}.segmentation.ome.tiff
        #   inDir/quant/{key}__{key}__{key}.csv
        prefix = f'{sampleMetadata_key}__{sampleMetadata_key}__{sampleMetadata_key}'
        sample_dir = str(self.inDir)

        if file_type == 'CSV':
            file_path = os.path.join(sample_dir, 'quant', f'{prefix}.csv')
        elif file_type == 'TIF':
            file_path = glob.glob(
                os.path.join(sample_dir, 'ometiff', f'{prefix}.ome.tif*'))[0]
        elif file_type == 'SEG':
            # 没有单独的轮廓文件，回退到 label mask
            file_path = glob.glob(
                os.path.join(sample_dir, 'masks', f'{prefix}*.tif*'))[0]
        elif file_type == 'MASK':
            file_path = glob.glob(
                os.path.join(sample_dir, 'masks', f'{prefix}*.tif*'))[0]

    elif check == 'custom_multi_sample':
        # 多样本模式: inDir 是父目录，每个子目录是一个样本
        #   inDir/{key}/ometiff/{key}__{key}__{key}.ome.tiff
        #   inDir/{key}/masks/{key}__{key}__{key}.segmentation.ome.tiff
        #   inDir/{key}/quant/{key}__{key}__{key}.csv
        prefix = f'{sampleMetadata_key}__{sampleMetadata_key}__{sampleMetadata_key}'
        sample_dir = os.path.join(str(self.inDir), sampleMetadata_key)

        if file_type == 'CSV':
            file_path = os.path.join(sample_dir, 'quant', f'{prefix}.csv')
        elif file_type == 'TIF':
            file_path = glob.glob(
                os.path.join(sample_dir, 'ometiff', f'{prefix}.ome.tif*'))[0]
        elif file_type == 'SEG':
            # 没有单独的轮廓文件，回退到 label mask
            file_path = glob.glob(
                os.path.join(sample_dir, 'masks', f'{prefix}*.tif*'))[0]
        elif file_type == 'MASK':
            file_path = glob.glob(
                os.path.join(sample_dir, 'masks', f'{prefix}*.tif*'))[0]

    return file_path


def read_markers(markers_filepath, counterstain_channel, markers_to_exclude, data):

    markers = pd.read_csv(markers_filepath, dtype={0: 'int16', 1: 'int16', 2: 'str'}, comment='#')

    if data is None:
        markers_to_include = [i for i in markers['marker_name'] if i not in markers_to_exclude]
    else:
        markers_to_include = [
            i for i in markers['marker_name'] if i not in markers_to_exclude if i in data.columns
        ]

    markers = markers[markers['marker_name'].isin(markers_to_include)]

    # get basename of DNA channels so they will not be read by Napari as immunomarker channels  
    dna_moniker = str(re.search(r'[^\W\d]+', counterstain_channel).group())  
    
    # abx channels
    abx_channels = [i for i in markers['marker_name'] if dna_moniker not in i]

    return markers, abx_channels


def marker_channel_number(self, markers, marker_name):

    try:
        channel_number = markers.index[markers['marker_name'] == marker_name].item()
    
    except ValueError:
        if marker_name == self.counterstainChannel:
            logger.info(
                'Aborting; "counterstainChannel" parameter used in '
                'cylinter_config.yml not found in markers.csv'
            )
            sys.exit()
        else:
            logger.info(
                f'Aborting; {marker_name} not found in markers.csv'
            )
            sys.exit()

    return channel_number


def reorganize_dfcolumns(data, markers, cluster_dim):

    first_cols = (
        ['CellID'] +
        [i for i in markers['marker_name'] if
         i in data.columns] +
        [f'{i}_bool' for i in markers['marker_name'] if
         f'{i}_bool' in data.columns] +
        [i for i in ['X_centroid', 'Y_centroid', 'Area', 'MajorAxisLength',
                     'MinorAxisLength', 'Eccentricity', 'Solidity', 'Extent',
                     'Orientation', 'Sample', 'Condition', 'Replicate'] if i in data.columns]
    )

    # (for BAF project)
    # first_cols = (
    #     ['CellID'] + [i for i in markers['marker_name'] if
    #                   i in data.columns] +
    #     ['X_centroid', 'Y_centroid', 'Area', 'CytArea', 'Solidity',
    #      'AreaSubstruct', 'MeanInsideSubstruct', 'Corenum', 'CoreCoord',
    #      'CoreFlag', 'Sample', 'Condition', 'Replicate']
    # )

    last_cols = [col for col in data.columns if col not in first_cols]

    data = data[first_cols + last_cols]

    return data


def single_channel_pyramid(tiff_path, channel):

    tiff = tifffile.TiffFile(tiff_path)

    if 'Faas' not in tiff.pages[0].software:

        if len(tiff.series[0].levels) > 1:

            pyramid = [zarr.open(s[channel].aszarr(), mode='r') for s in tiff.series[0].levels]

            pyramid = [da.from_zarr(z) for z in pyramid]

            min_val = pyramid[-1].min()
            max_val = pyramid[-1].max()

        else:

            img = tiff.pages[channel].asarray()

            pyramid = [img[::4**i, ::4**i] for i in range(4)]

            pyramid = [da.from_array(z) for z in pyramid]

            min_val = pyramid[-1].min()
            max_val = pyramid[-1].max()

        max_val = max(max_val, min_val + 1)
        vmin, vmax = da.compute(min_val, max_val)
        
        return pyramid, vmin, vmax

    else:  # support legacy OME-TIFF format

        if len(tiff.series) > 1:

            pyramid = [zarr.open(s[channel].aszarr()) for s in tiff.series]

            pyramid = [da.from_zarr(z) for z in pyramid]

            min_val = pyramid[-1].min()
            max_val = pyramid[-1].max()

        else:
            img = tiff.pages[channel].asarray()

            pyramid = [img[::4**i, ::4**i] for i in range(4)]

            pyramid = [da.from_array(z) for z in pyramid]

            min_val = pyramid[-1].min()
            max_val = pyramid[-1].max()

        max_val = max(max_val, min_val + 1)
        vmin, vmax = da.compute(min_val, max_val)
        
        return pyramid, vmin, vmax



def read_dataframe(modules_list, start_module, outDir):

    # target_module_idx = modules_list.index(start_module) - 1
    # target_module_name = modules_list[target_module_idx]

    fileList = glob.glob(os.path.join(outDir, 'dataframe_archive/*.parquet'))
    parquet_name = fileList[0].split('/')[-1]
    logger.info(f'Reading: {parquet_name}')

    for filePath in fileList:
        df = pd.read_parquet(filePath)

    return df


def save_dataframe(df, outDir, moduleName):

    fileList = glob.glob(os.path.join(outDir, 'dataframe_archive/*.parquet'))

    for filePath in fileList:
        os.remove(filePath)

    df.to_parquet(
        os.path.join(outDir, f'dataframe_archive/{moduleName}.parquet'), index=True
    )


def categorical_cmap(numUniqueSamples, numCatagories, cmap='tab10', continuous=False):

    numSubcatagories = math.ceil(numUniqueSamples / numCatagories)

    if numCatagories > plt.get_cmap(cmap).N:
        raise ValueError('Too many categories for colormap.')
    if continuous:
        ccolors = plt.get_cmap(cmap)(np.linspace(0, 1, numCatagories))
    else:
        ccolors = plt.get_cmap(cmap)(np.arange(numCatagories, dtype=int))
        # rearrange hue order to taste
        cd = {
            'B': 0, 'O': 1, 'G': 2, 'R': 3, 'Pu': 4,
            'Br': 5, 'Pi': 6, 'Gr': 7, 'Y': 8, 'Cy': 9,
        }
        myorder = [
            cd['B'], cd['O'], cd['G'], cd['Pu'], cd['Y'],
            cd['R'], cd['Cy'], cd['Br'], cd['Gr'], cd['Pi']
        ]
        ccolors = [ccolors[i] for i in myorder]

        # use Okabe and Ito color-safe palette for first 6 colors
        # ccolors[0] = np.array([0.91, 0.29, 0.235]) #E84A3C
        # ccolors[1] = np.array([0.18, 0.16, 0.15]) #2E2926
        ccolors[0] = np.array([0.0, 0.447, 0.698, 1.0])  # blue
        ccolors[1] = np.array([0.902, 0.624, 0.0, 1.0])  # orange
        ccolors[2] = np.array([0.0, 0.620, 0.451, 1.0])  # bluish green
        ccolors[3] = np.array([0.8, 0.475, 0.655, 1.0])  # reddish purple
        ccolors[4] = np.array([0.941, 0.894, 0.259, 1.0])  # yellow
        ccolors[5] = np.array([0.835, 0.369, 0.0, 1.0])  # vermillion

    cols = np.zeros((numCatagories * numSubcatagories, 3))
    for i, c in enumerate(ccolors):
        chsv = colors.rgb_to_hsv(c[:3])
        arhsv = np.tile(chsv, numSubcatagories).reshape(numSubcatagories, 3)
        arhsv[:, 1] = np.linspace(chsv[1], 0.25, numSubcatagories)
        arhsv[:, 2] = np.linspace(chsv[2], 1, numSubcatagories)
        rgb = colors.hsv_to_rgb(arhsv)
        cols[i * numSubcatagories:(i + 1) * numSubcatagories, :] = rgb
    cmap = colors.ListedColormap(cols)

    # trim colors if necessary
    if len(cmap.colors) > numUniqueSamples:
        trim = len(cmap.colors) - numUniqueSamples
        cmap_colors = cmap.colors[:-trim]
        cmap = colors.ListedColormap(cmap_colors, name='from_list', N=None)

    return cmap


def cluster_expression(df, markers, cluster, num_proteins, clus_dim):

    if cluster != -1:

        df = df[df[f'cluster_{clus_dim}d'] != -1]

        cluster_means = (
            df[markers + [f'cluster_{clus_dim}d']]
            .groupby(f'cluster_{clus_dim}d').mean()
        )

        if cluster_means.shape[0] > 1:
            
            # Compute per channel z-scores across clusters
            cluster_means = (
                (cluster_means - cluster_means.mean()) / cluster_means.std()
            )
            # assign NaNs (channels with no variation in signal) to 0
            cluster_means[cluster_means.isna()] = 0

            # Zero-center colorbar
            norm = TwoSlopeNorm(
                vcenter=0, vmin=cluster_means.min().min(), vmax=cluster_means.max().max()
            )

            g = sns.clustermap(
                cluster_means, cmap='coolwarm', standard_scale=None, square=False,
                yticklabels=1, linewidth=0.0, cbar=True, norm=norm 
            )
            
            # isolate markers with highest expression values across clusters
            hi_markers = (
                g.data2d
                .loc[cluster]
                .sort_values(ascending=False)[:num_proteins]
                .index.tolist()
            )

        else:
            # isolate markers with highest expression values across clusters
            hi_markers = (
                cluster_means
                .loc[cluster]
                .sort_values(ascending=False)[:num_proteins]
                .index.tolist()
            )

        return hi_markers

    else:
        hi_markers = 'unclustered cells'

        return hi_markers


def gate_expression(pop, gate_dir):

    if os.path.exists(os.path.join(gate_dir, 'signatures.yml')):
        signatures = yaml.safe_load(open(f'{gate_dir}/signatures.yml'))
        hi_markers = [str(i) for i in signatures[pop] if '~' not in i]
        return hi_markers
    else:
        logger.info('Aborting; Cell classification dictionary does not exit in gating output.')
        sys.exit()


def fdrcorrection(pvals, alpha=0.05, method='indep', is_sorted=False):

    # from statsmodels.stats.multitest

    '''
    pvalue correction for false discovery rate.

    This covers Benjamini/Hochberg for independent or positively correlated and
    Benjamini/Yekutieli for general or negatively correlated tests.

    Parameters
    ----------
    pvals : array_like, 1d
        Set of p-values of the individual tests.
    alpha : float, optional
        Family-wise error rate. Defaults to ``0.05``.
    method : {'i', 'indep', 'p', 'poscorr', 'n', 'negcorr'}, optional
        Which method to use for FDR correction.
        ``{'i', 'indep', 'p', 'poscorr'}`` all refer to ``fdr_bh``
        (Benjamini/Hochberg for independent or positively
        correlated tests). ``{'n', 'negcorr'}`` both refer to ``fdr_by``
        (Benjamini/Yekutieli for general or negatively correlated tests).
        Defaults to ``'indep'``.
    is_sorted : bool, optional
        If False (default), the p_values will be sorted, but the corrected
        pvalues are in the original order. If True, then it assumed that the
        pvalues are already sorted in ascending order.

    Returns
    -------
    rejected : ndarray, bool
        True if a hypothesis is rejected, False if not
    pvalue-corrected : ndarray
        pvalues adjusted for multiple hypothesis testing to limit FDR

    Notes
    -----
    If there is prior information on the fraction of true hypothesis,
    then alpha should be set to ``alpha * m/m_0`` where m is the number of
    tests, given by the p-values, and m_0 is an estimate of the true
    hypothesis. (see Benjamini, Krieger and Yekuteli)

    The two-step method of Benjamini, Krieger and Yekutiel that estimates the
    number of false hypotheses will be available (soon).

    Both methods exposed via this function
    (Benjamini/Hochberg, Benjamini/Yekutieli) are also available in the
    function ``multipletests``, as ``method="fdr_bh"`` and
    ``method="fdr_by"``, respectively.

    See also
    --------
    multipletests

    '''

    def _ecdf(x):

        '''no frills empirical cdf used in fdrcorrection
        '''
        nobs = len(x)
        return np.arange(1, nobs + 1) / float(nobs)

    pvals = np.asarray(pvals)
    assert pvals.ndim == 1, "pvals must be 1-dimensional, of shape (n,)"

    if not is_sorted:
        pvals_sortind = np.argsort(pvals)
        pvals_sorted = np.take(pvals, pvals_sortind)
    else:
        pvals_sorted = pvals  # alias

    if method in ['i', 'indep', 'p', 'poscorr']:
        ecdffactor = _ecdf(pvals_sorted)
    elif method in ['n', 'negcorr']:
        cm = np.sum(1. / np.arange(1, len(pvals_sorted) + 1))  # corrected this
        ecdffactor = _ecdf(pvals_sorted) / cm
    # elif method in ['n', 'negcorr']:
    #     cm = np.sum(np.arange(len(pvals)))
    #     ecdffactor = ecdf(pvals_sorted)/cm
    else:
        raise ValueError('only indep and negcorr implemented')
    reject = pvals_sorted <= ecdffactor * alpha
    if reject.any():
        rejectmax = max(np.nonzero(reject)[0])
        reject[:rejectmax] = True

    pvals_corrected_raw = pvals_sorted / ecdffactor
    pvals_corrected = np.minimum.accumulate(pvals_corrected_raw[::-1])[::-1]
    del pvals_corrected_raw
    pvals_corrected[pvals_corrected > 1] = 1
    if not is_sorted:
        pvals_corrected_ = np.empty_like(pvals_corrected)
        pvals_corrected_[pvals_sortind] = pvals_corrected
        del pvals_corrected
        reject_ = np.empty_like(reject)
        reject_[pvals_sortind] = reject
        return reject_, pvals_corrected_
    else:
        return reject, pvals_corrected


def sort_qc_report(qc_report, module, order=None):
    
    # sort top-level (module) keys
    module_order = [
        'selectROIs', 'intensityFilter', 'areaFilter', 'cycleCorrelation',
        'pruneOutliers', 'metaQC', 'setContrast', 'gating', 'clustering'
    ]
    qc_report = {
        outer_key: qc_report[outer_key] for outer_key in module_order if outer_key in qc_report
    }

    # sort ROI-type keys 
    roi_order = [
        'Manual ROI Selections (pos.)', 'Manual ROI Selections (neg.)',
        'Automated ROI Selections (neg.)'
    ]

    if 'selectROIs' in qc_report:
        roi_keys = [k for k in qc_report['selectROIs'].keys() if k in roi_order]
        non_roi_keys = [k for k in qc_report['selectROIs'].keys() if k not in roi_order]
        sorted_subkeys = sorted(roi_keys, key=lambda x: roi_order.index(x)) + non_roi_keys
        qc_report['selectROIs'] = {
            subkey: qc_report['selectROIs'][subkey] for subkey in sorted_subkeys
        }

    # preserve channel order defined in markers.csv
    if module in ['pruneOutliers', 'setContrast'] and order is not None:
        qc_report[module] = dict(
            sorted(qc_report[module].items(), key=lambda x: order.index(x[0]))
        )

    # preserve original order of gate_dict keys
    if module in ['gating'] and order is not None:
        qc_report[module] = dict(
            sorted(qc_report[module].items(), key=lambda x: order.index(x[0]))
        )

    # natually sort sample keys
    if module in ['intensityFilter', 'areaFilter', 'cycleCorrelation'] and order is None:
        qc_report[module] = dict(
            natsorted(qc_report[module].items(), key=lambda x: x[0])
        )

    return qc_report


def compute_gmm(data, x_min, x_max):
    """Fit a Gaussian Mixture Model to data and compute lower/upper cutoffs.
    
    Uses BIC to select the optimal number of components (1-3), then computes
    cutoffs based on the 0.5th and 99.5th percentiles of the tallest component.
    
    Args:
        data: Array-like of shape (n_samples, 1) with the values to fit.
        x_min: Minimum value of the data range (for GMM evaluation).
        x_max: Maximum value of the data range (for GMM evaluation).
    
    Returns:
        Tuple of (lower_cutoff, upper_cutoff, gmm_model) where gmm_model is
        the fitted GaussianMixture instance (for report generation).
    """
    
    # select number components based on Bayesian Information Criterion (BIC)
    
    best_bic = np.inf  # initializing with a high value for minimization
    best_n_components = -1

    for n_components in range(1, 3 + 1):

        gmm = GaussianMixture(
            n_components=n_components, init_params='kmeans', random_state=0
        )
        
        with warnings.catch_warnings():  # block kmeans warnings during GMM fit
            warnings.filterwarnings(
                "ignore",
                category=RuntimeWarning,
                module="sklearn.cluster._kmeans"
            )
            gmm.fit(data)
        
        bic = gmm.bic(data)  # calculate BIC

        if bic < best_bic:
            best_bic = bic
            best_n_components = n_components

    # fit a Gaussian mixture model to histogram data using best_n_components
    gmm = GaussianMixture(
        n_components=best_n_components, init_params='kmeans', random_state=0
    )

    with warnings.catch_warnings():  # block kmeans warnings during GMM fit
        warnings.filterwarnings(
            "ignore",
            category=RuntimeWarning,
            module="sklearn.cluster._kmeans"
        )
        gmm.fit(data)

    # generate points (along the data range) for evaluating the GMM 
    x = np.linspace(x_min, x_max, 100)

    # evaluate individual GMM components to find the tallest peak
    peak_maxs = []
    for i in range(gmm.n_components):
        pdf = (
            (gmm.weights_[i] * 
             norm.pdf(x, gmm.means_[i, 0], np.sqrt(gmm.covariances_[i, 0, 0])))
        )
        peak_maxs.append(pdf.max())

    # find the GMM component with the tallest peak
    comp_index = np.argmax(peak_maxs)

    comp_mean = gmm.means_[comp_index, 0]
    comp_std = np.sqrt(gmm.covariances_[comp_index, 0, 0])
    comp_lower_percentile = norm.ppf(0.005, comp_mean, comp_std)
    comp_upper_percentile = norm.ppf(0.995, comp_mean, comp_std)

    return comp_lower_percentile, comp_upper_percentile, gmm


def artifact_detector_v3(pyramid, downscale=2, erosion_kernel_size=5, lower_quantile_cutoff=0.2, max_contrast=20, h=None, debug=False):

    if debug:
        fig, axes = plt.subplots(1, 6, figsize=(24, 4))
    
    kernel = disk(erosion_kernel_size)
    kernel_large = disk(erosion_kernel_size * 4)
    im = rescale_intensity(pyramid[downscale].compute(), out_range=np.uint8)
    im_eroded = rank_min(im, kernel)
    lower_quantile = np.quantile(im_eroded.ravel(), lower_quantile_cutoff)
    im_eroded[im_eroded < lower_quantile] = lower_quantile
    im_transformed = rank_max(mean(im_eroded, kernel), kernel)
    local_contrast = gradient(im_transformed, kernel_large)

    # if h is None:
    #     avg_ccmp_areas = []
    #     for i in range(max_contrast):
    #         num = np.sum(local_contrast > i)
    #         denom = np.max(label(local_contrast > i))
    #         if denom==0:
    #             break
    #         else: 
    #             avg_ccmp_areas.append(num/denom)
    #     h = np.argmin(avg_ccmp_areas)

    if h is None:
        try:
            lower_quantile = np.quantile(local_contrast.ravel(), 0.5)
            local_contrast_ = local_contrast[(local_contrast > lower_quantile)]
            h = skimage.filters.threshold_minimum(local_contrast_)
        except RuntimeError:
            h = 255
    
    local_maxima_ = (
        h_maxima(im_transformed, h=h, footprint=kernel_large) if h > 0 
        else local_maxima(im_transformed)
    )
    local_maxima_labeled = label(local_maxima_)
    artifact_mask = np.zeros_like(im, dtype=np.int16)
    max_contrast = np.max(im_transformed) - np.min(im_transformed)
    
    num_local_maxima = np.max(local_maxima_labeled)
    seeds = np.empty((num_local_maxima, 2), dtype=int)
    optimal_tols = np.empty((num_local_maxima,), dtype=int)
    
    for seg_id in range(1, num_local_maxima + 1):
        seed = np.argwhere(local_maxima_labeled == seg_id)[0]
        num_filled_pixels = [np.sum(flood(im_transformed, seed_point=tuple(seed), 
                                          tolerance=tol)) for tol in range(max_contrast + 5)]
        delta_num = np.diff(num_filled_pixels)
        try: 
            optimal_tol = argrelextrema(delta_num, np.greater)[0][-2] 
            if optimal_tol >= 20:
                optimal_tol -= 2  # heuristic factor
        except:
            optimal_tol = max(0, np.argmax(delta_num > np.mean(delta_num)) - 1) 
            # -1 is a conservative heuristic factor here
        
        seeds[seg_id - 1, :] = seed
        optimal_tols[seg_id - 1] = optimal_tol
        artifact_mask += flood(im_transformed, seed_point=tuple(seed), tolerance=optimal_tol)        

    if debug:
        axes[0].imshow(im, cmap='gray')
        axes[1].imshow(im_eroded, cmap='gray')
        axes[2].imshow(im_transformed, cmap='gray')
        axes[3].imshow(local_contrast, cmap='gray')
        axes[4].imshow(local_maxima_labeled, cmap='gray')
        axes[5].imshow(artifact_mask, cmap='gray')
    
    return artifact_mask, im_transformed, seeds, optimal_tols, h


def upscale(raw_im, target_im):
    
    return skimage.transform.resize(
        raw_im, target_im.shape, order=0, preserve_range=True, anti_aliasing=False
    )
