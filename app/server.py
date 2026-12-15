"""URL → Markdown 本机 HTTP 服务，基于 Lightpanda 官方二进制。"""

import asyncio
import logging
import os
import time
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import urlparse

from fastapi import FastAPI, HTTPException, Query
from pydantic import BaseModel, Field

logger = logging.getLogger("lightpanda-markdown")
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")

BASE_DIR = Path(__file__).resolve().parent.parent
LIGHTPANDA_BIN = os.environ.get("LIGHTPANDA_BIN", str(BASE_DIR / "bin" / "lightpanda"))
MAX_CONCURRENCY = int(os.environ.get("MAX_CONCURRENCY", "4"))
REQUEST_TIMEOUT = float(os.environ.get("REQUEST_TIMEOUT", "30"))

# lightpanda 二进制允许的 --wait-until 取值
WAIT_UNTIL_VALUES = {
    "domcontentloaded",
    "done",
    "load",
    "networkalmostidle",
    "networkidle",
    "settled",
}

# 子进程环境：关闭遥测与 core dump
PROC_ENV = {
    **os.environ,
    "LIGHTPANDA_DISABLE_TELEMETRY": "true",
    "LIGHTPANDA_DISABLE_CORE_DUMP": "1",
}


class ConvertRequest(BaseModel):
    url: str
    wait_until: str | None = None
    wait_ms: int | None = Field(default=None, ge=0, le=60000)
    timeout_ms: int | None = Field(default=None, ge=1000, le=120000)
    obey_robots: bool = False


def validate_url(url: str) -> str:
    parsed = urlparse(url.strip())
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise HTTPException(status_code=400, detail="url 必须是合法的 http/https 地址")
    return url.strip()


def build_command(
    url: str,
    wait_until: str | None,
    wait_ms: int | None,
    obey_robots: bool,
) -> list[str]:
    cmd = [
        LIGHTPANDA_BIN,
        "fetch",
        "--dump",
        "markdown",
        "--log-level",
        "error",
    ]
    if obey_robots:
        cmd.append("--obey-robots")
    if wait_until:
        if wait_until not in WAIT_UNTIL_VALUES:
            raise HTTPException(
                status_code=400,
                detail=f"wait_until 只能是: {', '.join(sorted(WAIT_UNTIL_VALUES))}",
            )
        cmd += ["--wait-until", wait_until]
    if wait_ms:
        cmd += ["--wait-ms", str(wait_ms)]
    # URL 作为最后一个参数，直接传给 execve，不做 shell 拼接
    cmd.append(url)
    return cmd


async def run_lightpanda(args: list[str], timeout: float) -> tuple[int, str, str]:
    """执行 lightpanda 子进程；超时或取消时杀掉子进程，避免僵尸进程。"""
    proc = await asyncio.create_subprocess_exec(
        *args,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        env=PROC_ENV,
    )
    try:
        out, err = await asyncio.wait_for(proc.communicate(), timeout=timeout)
    except (TimeoutError, asyncio.CancelledError):
        proc.kill()
        await proc.wait()
        raise
    return (
        proc.returncode or 0,
        out.decode("utf-8", errors="replace"),
        err.decode("utf-8", errors="replace"),
    )


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.semaphore = asyncio.Semaphore(MAX_CONCURRENCY)
    logger.info(
        "service started: bin=%s max_concurrency=%d request_timeout=%ss",
        LIGHTPANDA_BIN,
        MAX_CONCURRENCY,
        REQUEST_TIMEOUT,
    )
    yield


app = FastAPI(title="lightpanda-markdown", lifespan=lifespan)


async def convert(
    url: str,
    wait_until: str | None,
    wait_ms: int | None,
    timeout_ms: int | None,
    obey_robots: bool,
) -> dict[str, object]:
    url = validate_url(url)
    args = build_command(url, wait_until, wait_ms, obey_robots)
    timeout = timeout_ms / 1000 if timeout_ms else REQUEST_TIMEOUT

    start = time.monotonic()
    try:
        async with app.state.semaphore:
            rc, stdout, stderr = await run_lightpanda(args, timeout)
    except TimeoutError:
        logger.warning("timeout url=%s timeout=%ss", url, timeout)
        raise HTTPException(status_code=504, detail=f"抓取超时（{timeout:g}s）") from None
    except OSError as exc:
        logger.error("exec failed bin=%s error=%s", LIGHTPANDA_BIN, exc)
        raise HTTPException(status_code=500, detail=f"无法启动 lightpanda: {exc}") from None

    elapsed_ms = int((time.monotonic() - start) * 1000)
    if rc != 0:
        logger.warning("failed url=%s rc=%d stderr=%s", url, rc, stderr.strip()[:500])
        raise HTTPException(
            status_code=502,
            detail=f"lightpanda 执行失败 (rc={rc}): {stderr.strip()[:300] or '无输出'}",
        )
    if not stdout.strip():
        logger.warning("empty output url=%s stderr=%s", url, stderr.strip()[:500])
        raise HTTPException(status_code=502, detail="lightpanda 未返回任何内容")

    logger.info("ok url=%s elapsed_ms=%d bytes=%d", url, elapsed_ms, len(stdout))
    return {"url": url, "markdown": stdout, "elapsed_ms": elapsed_ms}


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/convert")
async def convert_post(req: ConvertRequest) -> dict[str, object]:
    return await convert(
        req.url, req.wait_until, req.wait_ms, req.timeout_ms, req.obey_robots
    )


@app.get("/convert")
async def convert_get(
    url: str = Query(...),
    wait_until: str | None = None,
    wait_ms: int | None = Query(default=None, ge=0, le=60000),
    timeout_ms: int | None = Query(default=None, ge=1000, le=120000),
    obey_robots: bool = False,
) -> dict[str, object]:
    return await convert(url, wait_until, wait_ms, timeout_ms, obey_robots)
