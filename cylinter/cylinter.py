import sys
import argparse
import pathlib
import logging
from .config import Config
from .override_loader import OverrideLoader
from . import pipeline, components

logger = logging.getLogger(__name__)

# --web-review 支持的模块名称
WEB_REVIEW_MODULES = {'selectROIs', 'gating'}


def main(argv=sys.argv):

    epilog = 'Pipeline modules:\n'
    epilog += '\n'.join(f"    {n}" for n in components.pipeline_module_names)
    parser = argparse.ArgumentParser(
        description='Perform CyLinter analysis on a data file.',
        epilog=epilog,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        'config', type=path_resolved,
        help='Path to the configuration YAML file'
    )
    parser.add_argument(
        '--module', '--rerun', type=str,
        help='Pipeline module at which to begin processing (see below'
        ' for ordered list of modules)'
    )
    parser.add_argument(
        '--web-review', type=str, metavar='MODULE',
        help='启动指定模块的 Web 审查界面 (selectROIs|gating)'
    )
    parser.add_argument(
        '--override', nargs='+', action='append',
        help='覆盖模块参数: --override <module> <param>=<value>'
    )
    parser.add_argument(
        '--override-file', type=path_resolved,
        help='从 YAML 文件加载覆盖参数'
    )
    parser.add_argument(
        '--report-dir', type=path_resolved,
        help='审查报告输出目录（默认 <outDir>/reports/）'
    )
    parser.add_argument(
        '--refilter', type=str, metavar='MODULES',
        help='重新应用指定模块的 apply 函数（逗号分隔，如 selectROIs,intensityFilter）'
    )
    parser.add_argument(
        '--input-parquet', '--inpar', type=path_resolved, metavar='PATH',
        help='refilter 输入 parquet 文件路径'
    )
    parser.add_argument(
        '--output-parquet', '--outpar', type=path_resolved, metavar='PATH',
        help='refilter 输出 parquet 文件路径'
    )
    args = parser.parse_args(argv[1:])
    if not validate_paths(args):
        return 1

    # 验证 --module 参数
    if args.module and args.module not in components.pipeline_module_names:
        print(
            f"cylinter: error: argument --module: invalid choice '{args.module}'",
            file=sys.stderr
        )
        return 1

    # 验证 --web-review 参数
    if args.web_review and args.web_review not in WEB_REVIEW_MODULES:
        print(
            f"cylinter: error: argument --web-review: invalid choice "
            f"'{args.web_review}' (choose from "
            f"{', '.join(sorted(WEB_REVIEW_MODULES))})",
            file=sys.stderr
        )
        return 1

    # 验证 --refilter 互斥和必需参数
    if args.refilter:
        conflicts = []
        if args.module:
            conflicts.append('--module')
        if args.web_review:
            conflicts.append('--web-review')
        if conflicts:
            print(
                f"cylinter: error: --refilter cannot be used with "
                f"{', '.join(conflicts)}",
                file=sys.stderr
            )
            return 1
        if not args.input_parquet or not args.output_parquet:
            print(
                "cylinter: error: --refilter requires both "
                "--input-parquet and --output-parquet",
                file=sys.stderr
            )
            return 1

    logging.basicConfig(
        level=logging.INFO,
        format='%(levelname)s: %(message)s'
    )

    logger.info("Reading configuration file")
    config = Config.from_path(args.config)
    create_output_directory(config)

    # 构建 OverrideLoader 实例
    overrides = _build_override_loader(args)

    # 确定起始模块
    start_module = args.module

    # 确定报告输出目录
    report_dir = str(args.report_dir) if args.report_dir else None

    # 如果指定了 --refilter，执行 refilter 流程
    if args.refilter:
        from .refilter_engine import run_refilter
        module_names = [m.strip() for m in args.refilter.split(',')]
        logger.info("Executing refilter")
        run_refilter(config, module_names, args.input_parquet,
                     args.output_parquet)
        return 0

    # 如果指定了 --web-review，启动 Web 审查界面
    if args.web_review:
        return _launch_web_review(args.web_review, config, overrides,
                                  report_dir)

    # 默认以自动模式运行管道
    logger.info("Executing pipeline")
    pipeline.run_pipeline(config, start_module, overrides=overrides,
                          report_dir=report_dir)

    logger.info("Finished")

    return 0


def _build_override_loader(args):
    """根据 CLI 参数构建 OverrideLoader 实例。

    如果没有指定任何覆盖参数，返回 None。

    Args:
        args: argparse 解析后的参数对象

    Returns:
        OverrideLoader 实例或 None
    """
    cli_overrides = None
    override_file = None

    if args.override:
        # args.override 是一个列表的列表（因为 action='append'）
        # 每个元素是 ['module', 'param=value'] 形式的列表
        # 需要将每个子列表合并为 'module param=value' 字符串
        cli_overrides = [' '.join(parts) for parts in args.override]

    if args.override_file:
        override_file = str(args.override_file)

    if cli_overrides is None and override_file is None:
        return None

    return OverrideLoader(cli_overrides=cli_overrides,
                          override_file=override_file)


def _launch_web_review(module_name, config, overrides, report_dir):
    """启动指定模块的 Web 审查界面。

    Args:
        module_name: 模块名称（selectROIs 或 gating）
        config: Config 实例
        overrides: OverrideLoader 实例或 None
        report_dir: 报告输出目录或 None

    Returns:
        退出码
    """
    try:
        from .web.app import launch_web_review
    except ImportError:
        print(
            f"cylinter: error: Web UI 模块尚未安装。"
            f"请确保 cylinter.web 包可用。",
            file=sys.stderr
        )
        return 1

    logger.info("Launching web review for module: %s", module_name)
    launch_web_review(module_name, config, overrides=overrides,
                      report_dir=report_dir)
    return 0


def path_resolved(path_str):
    """Return a resolved Path for a string."""
    path = pathlib.Path(path_str)
    path = path.resolve()
    return path


def validate_paths(args):
    """Validate the Path entries in the argument list."""
    ok = True
    if not args.config.exists():
        print(
            f"Config path does not exist:\n     {args.config}\n",
            file=sys.stderr
        )
        ok = False
    if hasattr(args, 'override_file') and args.override_file:
        if not args.override_file.exists():
            print(
                f"Override file does not exist:\n     {args.override_file}\n",
                file=sys.stderr
            )
            ok = False
    return ok


def create_output_directory(config):
    """Create the output directory structure given the configuration object."""
    config.outDir.mkdir(parents=True, exist_ok=True)
