# ai_web_fetch 项目约定

本目录提供「URL → Markdown」本机 HTTP 服务，基于 Lightpanda Browser（官方二进制 + FastAPI 包装）。

## 目录结构

- `bin/lightpanda`：官方二进制（版本见 `README.md`，勿手改）
- `app/server.py`：FastAPI 服务（唯一业务代码）
- `tests/`：接口测试（真实调用服务与真实 URL）
- `deploy/lightpanda-markdown.service`：systemd 单元
- `install.sh`：一键安装脚本（Linux / macOS；不修改系统服务）
- `pyproject.toml` / `uv.lock`：uv 项目与依赖锁定
- `.venv/`：uv 生成的本地虚拟环境（不入库，由 `uv sync` 重建）
- `README.md`：接口文档、部署方式与运维命令（部署/更新/卸载步骤见 README「部署」章节）

## 约定

- 服务固定监听 `127.0.0.1:9710`（由 systemd `ExecStart` 指定），仅本机访问；对外暴露需另加 nginx 反代和鉴权
- 应用配置走环境变量：`LIGHTPANDA_BIN` / `MAX_CONCURRENCY` / `REQUEST_TIMEOUT`
- systemd 必须带代理环境：`http_proxy` / `https_proxy`（`http://127.0.0.1:7890`）、`no_proxy=localhost,127.0.0.1,::1`。未走代理直连被阻断站点时 lightpanda 会返回空输出且退出码为 0，服务表现为 502「未返回任何内容」
- 业务代码保持单文件（`app/server.py`），避免过度拆分
- 调用二进制一律用 `asyncio.create_subprocess_exec`，禁止 shell 拼接 URL
- 只允许 `http://` / `https://` 协议
- 依赖与虚拟环境统一用 uv 管理（`pyproject.toml` + `uv.lock` → `.venv`，Python 3.12），禁止用系统/conda Python 运行或装依赖；测试用 `uv run pytest`
- 修改服务后必须依次：`uv sync`（依赖变更时）→ `uv run pytest tests/` → `systemctl restart lightpanda-markdown` → curl 实测（含境外站点，如 rockbundartmuseum.org）
- 测试必须走真实链路：真实启动服务、真实请求页面，不 mock 浏览器
- `install.sh` 必须幂等、下载走临时文件校验后再原子替换（任何失败不得覆盖已有二进制），且不得自动注册/重启 systemd 等系统服务

## 运维

```bash
systemctl status lightpanda-markdown
systemctl restart lightpanda-markdown
journalctl -u lightpanda-markdown -f
```

修改 `deploy/lightpanda-markdown.service` 后需：

```bash
sudo cp deploy/lightpanda-markdown.service /etc/systemd/system/
sudo systemctl daemon-reload && sudo systemctl restart lightpanda-markdown
```
