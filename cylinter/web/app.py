"""CyLinter Web Review — FastAPI 应用。

提供 selectROIs 和 gating 模块的 Web 审查界面。
通过 ``launch_web_review`` 函数从 CLI 启动。
"""

import logging
import socket
from pathlib import Path
from typing import Optional

from fastapi import FastAPI
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles

logger = logging.getLogger(__name__)

# 前端静态文件目录
_STATIC_DIR = Path(__file__).resolve().parent / "static"

# 默认起始端口
DEFAULT_PORT = 8765

# 端口搜索上限（最多尝试 100 个端口）
_MAX_PORT_ATTEMPTS = 100


def create_app(module_name: str, config=None, overrides=None,
               report_dir: Optional[str] = None) -> FastAPI:
    """创建并配置 FastAPI 应用实例。

    Args:
        module_name: 要审查的模块名称（``selectROIs`` 或 ``gating``）。
        config: CyLinter Config 实例。
        overrides: OverrideLoader 实例或 None。
        report_dir: 报告输出目录或 None。

    Returns:
        配置好的 FastAPI 应用实例。
    """
    app = FastAPI(title="CyLinter Web Review")

    # 将配置信息存储在 app.state 中，供路由使用
    app.state.module_name = module_name
    app.state.config = config
    app.state.overrides = overrides
    app.state.report_dir = report_dir

    # 请求日志中间件：记录所有请求的路径和状态码
    from starlette.middleware.base import BaseHTTPMiddleware
    from starlette.requests import Request as StarletteRequest

    class RequestLogMiddleware(BaseHTTPMiddleware):
        async def dispatch(self, request: StarletteRequest, call_next):
            response = await call_next(request)
            # 记录静态文件请求，帮助调试前端加载问题
            if request.url.path.startswith("/static"):
                logger.info(
                    "STATIC: %s %s → %d",
                    request.method, request.url.path, response.status_code,
                )
            return response

    app.add_middleware(RequestLogMiddleware)

    # 挂载 Vite 构建产物（优先级高于通用 /static/）
    dist_dir = _STATIC_DIR / "dist"
    if dist_dir.exists():
        app.mount("/static/dist", StaticFiles(directory=str(dist_dir)),
                  name="dist")

    # 挂载静态文件服务
    app.mount("/static", StaticFiles(directory=str(_STATIC_DIR)),
              name="static")

    # 根路径重定向到导航首页
    @app.get("/")
    async def root_redirect():
        return RedirectResponse(url="/static/index.html")

    # 根据模块名称包含对应的路由
    if module_name == "selectROIs":
        from .routes.selectROIs import router as roi_router
        app.include_router(roi_router)
    elif module_name == "gating":
        from .routes.gating import router as gating_router
        app.include_router(gating_router)

    return app


def find_available_port(start_port: int = DEFAULT_PORT) -> int:
    """从 *start_port* 开始查找第一个可用的 TCP 端口。

    依次尝试 ``start_port``, ``start_port + 1``, …，直到找到一个
    未被占用的端口或达到最大尝试次数。

    Args:
        start_port: 起始端口号，默认 8765。

    Returns:
        可用的端口号。

    Raises:
        RuntimeError: 在尝试范围内未找到可用端口。
    """
    for offset in range(_MAX_PORT_ATTEMPTS):
        port = start_port + offset
        if _is_port_available(port):
            return port
    raise RuntimeError(
        f"在端口 {start_port}–{start_port + _MAX_PORT_ATTEMPTS - 1} "
        f"范围内未找到可用端口"
    )


def _is_port_available(port: int) -> bool:
    """检测指定端口是否可用。"""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.1)
        try:
            sock.bind(("127.0.0.1", port))
            return True
        except OSError:
            return False


def launch_web_review(module_name: str, config, overrides=None,
                      report_dir: Optional[str] = None) -> None:
    """启动 Web 审查界面。

    创建 FastAPI 应用并通过 uvicorn 启动 HTTP 服务器。
    如果默认端口（8765）被占用，会自动尝试下一个可用端口。

    此函数由 ``cylinter.py`` 中的 ``_launch_web_review`` 调用。

    Args:
        module_name: 要审查的模块名称（``selectROIs`` 或 ``gating``）。
        config: CyLinter Config 实例。
        overrides: OverrideLoader 实例或 None。
        report_dir: 报告输出目录或 None。
    """
    import uvicorn

    app = create_app(module_name, config=config, overrides=overrides,
                     report_dir=report_dir)

    port = find_available_port(DEFAULT_PORT)
    logger.info("Starting CyLinter Web Review on http://127.0.0.1:%d", port)
    print(f"\n  CyLinter Web Review ({module_name})")
    if module_name == "selectROIs":
        print(f"  http://127.0.0.1:{port}/static/dist/index.html\n")
    else:
        print(f"  http://127.0.0.1:{port}/static/{module_name}.html\n")

    uvicorn.run(app, host="127.0.0.1", port=port, log_level="info")
