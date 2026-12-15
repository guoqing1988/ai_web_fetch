"""接口测试：请求真实运行的服务（127.0.0.1:9710），真实抓取页面。"""

import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import httpx
import pytest

BASE_URL = os.environ.get("LIGHTPANDA_BASE_URL", "http://127.0.0.1:9710")
TIMEOUT = httpx.Timeout(60.0)

# 本机服务不走环境代理（系统设置了 ALL_PROXY=socks5）
client = httpx.Client(base_url=BASE_URL, timeout=TIMEOUT, trust_env=False)


@pytest.fixture(scope="module")
def local_site():
    """本地测试站点：含 JS 动态渲染内容的页面。"""

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path == "/slow":
                time.sleep(5)
            html = (
                "<html><head><title>本地测试</title></head><body>"
                "<h1>静态标题</h1><div id='app'></div>"
                "<script>document.getElementById('app').textContent='JS渲染成功';</script>"
                "</body></html>"
            ).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(html)))
            self.end_headers()
            self.wfile.write(html)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{port}/"
    server.shutdown()


def test_health():
    r = client.get("/health")
    assert r.status_code == 200
    assert r.json() == {"status": "ok"}


def test_post_convert_real_url():
    r = client.post(
        "/convert",
        json={"url": "https://example.com"},
        timeout=TIMEOUT,
    )
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["url"] == "https://example.com"
    assert data["markdown"].strip()
    assert data["elapsed_ms"] >= 0


def test_get_convert_real_url():
    r = client.get(
        "/convert",
        params={"url": "https://example.com"},
        timeout=TIMEOUT,
    )
    assert r.status_code == 200, r.text
    assert r.json()["markdown"].strip()


def test_convert_js_rendered_content(local_site):
    r = client.post(
        "/convert",
        json={"url": local_site, "wait_until": "load"},
        timeout=TIMEOUT,
    )
    assert r.status_code == 200, r.text
    md = r.json()["markdown"]
    assert "静态标题" in md
    assert "JS渲染成功" in md


def test_invalid_scheme_rejected():
    for url in ("ftp://example.com", "file:///etc/passwd", "javascript:alert(1)", "not a url"):
        r = client.post("/convert", json={"url": url})
        assert r.status_code == 400, f"{url} -> {r.status_code}"


def test_invalid_wait_until_rejected():
    r = client.post(
        "/convert",
        json={"url": "https://example.com", "wait_until": "bogus"},
        timeout=TIMEOUT,
    )
    assert r.status_code == 400


def test_bad_domain_returns_502():
    r = client.post(
        "/convert",
        json={"url": "https://nonexistent-domain-for-test.invalid"},
        timeout=TIMEOUT,
    )
    assert r.status_code == 502


def test_timeout_returns_504(local_site):
    # 本地 /slow 页面 5s 后才响应，请求限制 1s 必然超时
    r = client.post(
        "/convert",
        json={"url": local_site + "slow", "timeout_ms": 1000},
        timeout=TIMEOUT,
    )
    assert r.status_code == 504


def test_concurrent_requests():
    import concurrent.futures

    def call(_):
        with httpx.Client(base_url=BASE_URL, timeout=TIMEOUT, trust_env=False) as c:
            r = c.post("/convert", json={"url": "https://example.com"})
        return r.status_code, bool(r.json().get("markdown", "").strip())

    with concurrent.futures.ThreadPoolExecutor(max_workers=5) as pool:
        results = list(pool.map(call, range(5)))
    assert all(code == 200 and ok for code, ok in results), results
