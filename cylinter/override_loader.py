"""参数覆盖加载器。

加载和合并 CLI 与 YAML 文件中的参数覆盖，供管道运行器在
compute → merge_overrides → apply 流程中使用。

CLI 覆盖格式: --override <module> <param>=<value>
YAML 覆盖格式:
    intensityFilter:
      sample_001: [0.5, 8.0]
    pruneOutliers:
      CD3: [2.0, 98.0]
    clustering:
      mcs_candidates: [100, 200, 500]
"""

import logging
import os
from typing import Any, Dict, List, Optional

import yaml

logger = logging.getLogger(__name__)


class OverrideLoader:
    """加载和合并 CLI/YAML 参数覆盖。

    支持两种覆盖来源：
    1. CLI ``--override module param=value`` 参数列表
    2. ``--override-file`` 指定的 YAML 文件

    当同一模块的同一参数同时出现在 CLI 和 YAML 中时，CLI 值优先。
    """

    def __init__(
        self,
        cli_overrides: Optional[List[str]] = None,
        override_file: Optional[str] = None,
    ):
        """
        Args:
            cli_overrides: CLI --override 参数列表，
                格式 ``["module param=value", ...]``
            override_file: --override-file 指定的 YAML 文件路径
        """
        self._file_overrides: Dict[str, Dict[str, Any]] = {}
        self._cli_overrides: Dict[str, Dict[str, Any]] = {}

        if override_file is not None:
            self._file_overrides = self._load_yaml(override_file)

        if cli_overrides is not None:
            self._cli_overrides = self._parse_cli(cli_overrides)

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def get_module_overrides(self, module_name: str) -> Dict[str, Any]:
        """获取指定模块的覆盖参数。

        合并 YAML 文件和 CLI 两个来源的覆盖参数。当同一参数同时存在于
        两个来源时，CLI 值优先。

        Args:
            module_name: 模块名称，如 ``"intensityFilter"``

        Returns:
            合并后的覆盖参数字典。如果该模块没有任何覆盖则返回空字典。
        """
        file_params = dict(self._file_overrides.get(module_name, {}))
        cli_params = dict(self._cli_overrides.get(module_name, {}))

        # CLI 优先于 YAML 文件
        merged = {**file_params, **cli_params}
        return merged

    def validate(self, module_name: str, valid_params: List[str]) -> None:
        """验证覆盖参数名称是否有效。

        检查指定模块的所有覆盖参数名称是否在 ``valid_params`` 列表中。
        如果存在无效参数名，抛出 ``ValueError`` 并列出有效参数。

        Args:
            module_name: 模块名称
            valid_params: 该模块接受的有效参数名称列表

        Raises:
            ValueError: 当存在无效的覆盖参数名称时
        """
        overrides = self.get_module_overrides(module_name)
        if not overrides:
            return

        valid_set = set(valid_params)
        invalid_keys = [k for k in overrides if k not in valid_set]

        if invalid_keys:
            raise ValueError(
                f"模块 '{module_name}' 的覆盖参数中包含无效参数名: "
                f"{invalid_keys}。有效参数为: {sorted(valid_set)}"
            )

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _load_yaml(filepath: str) -> Dict[str, Dict[str, Any]]:
        """从 YAML 文件加载覆盖参数。

        YAML 文件应为按模块名组织的嵌套字典，例如::

            intensityFilter:
              sample_001: [0.5, 8.0]
            pruneOutliers:
              CD3: [2.0, 98.0]

        Args:
            filepath: YAML 文件路径

        Returns:
            按模块名组织的覆盖参数字典

        Raises:
            FileNotFoundError: 文件不存在
            ValueError: 文件内容不是有效的字典格式
        """
        resolved = os.path.expanduser(filepath)
        if not os.path.isfile(resolved):
            raise FileNotFoundError(
                f"覆盖参数文件不存在: {resolved}"
            )

        with open(resolved, "r", encoding="utf-8") as f:
            data = yaml.safe_load(f)

        if data is None:
            # 空文件
            return {}

        if not isinstance(data, dict):
            raise ValueError(
                f"覆盖参数文件格式错误: 期望顶层为字典，"
                f"实际为 {type(data).__name__}"
            )

        result: Dict[str, Dict[str, Any]] = {}
        for module_name, params in data.items():
            if isinstance(params, dict):
                result[str(module_name)] = params
            else:
                # 非字典值直接作为单一参数存储
                # 例如 clustering: 200 → {"clustering": {"clustering": 200}}
                # 但更常见的是列表值，如 mcs_candidates: [100, 200]
                # 这种情况下按模块名作为键存储
                result[str(module_name)] = {str(module_name): params}

        return result

    @staticmethod
    def _parse_cli(cli_overrides: List[str]) -> Dict[str, Dict[str, Any]]:
        """解析 CLI ``--override`` 参数列表。

        每个元素的格式为 ``"module param=value"``，其中 value 会被
        自动转换为合适的 Python 类型（int、float、list 或 str）。

        Args:
            cli_overrides: CLI 参数字符串列表

        Returns:
            按模块名组织的覆盖参数字典

        Raises:
            ValueError: 参数格式不正确
        """
        result: Dict[str, Dict[str, Any]] = {}

        for entry in cli_overrides:
            entry = entry.strip()
            if not entry:
                continue

            parts = entry.split(None, 1)  # 按第一个空白分割
            if len(parts) < 2:
                raise ValueError(
                    f"覆盖参数格式错误: '{entry}'。"
                    f"期望格式: 'module param=value'"
                )

            module_name = parts[0]
            kv_str = parts[1]

            eq_idx = kv_str.find("=")
            if eq_idx < 1:
                raise ValueError(
                    f"覆盖参数格式错误: '{entry}'。"
                    f"期望格式: 'module param=value'"
                )

            param_name = kv_str[:eq_idx].strip()
            raw_value = kv_str[eq_idx + 1:].strip()

            if not param_name:
                raise ValueError(
                    f"覆盖参数格式错误: '{entry}'。参数名不能为空。"
                )

            parsed_value = _parse_value(raw_value)

            if module_name not in result:
                result[module_name] = {}
            result[module_name][param_name] = parsed_value

        return result


def _parse_value(raw: str) -> Any:
    """将字符串值转换为合适的 Python 类型。

    转换规则（按优先级）：
    1. YAML 安全加载（处理列表、布尔值等）
    2. 回退到原始字符串

    Args:
        raw: 原始字符串值

    Returns:
        转换后的 Python 值
    """
    if not raw:
        return raw

    # 使用 yaml.safe_load 进行类型推断
    # 这能正确处理: [1,2,3], true/false, 42, 3.14, "hello" 等
    try:
        parsed = yaml.safe_load(raw)
        return parsed
    except yaml.YAMLError:
        return raw
