# lightpanda-markdown

把任意 URL 内容转换为 Markdown 的本机 HTTP 服务。
底层使用 [Lightpanda Browser](https://github.com/lightpanda-io/browser) 官方二进制（`bin/lightpanda`，版本 1.0.9，支持 JS 执行）。

## 部署

### 前置条件

- Ubuntu 22.04 x86_64（glibc ≥ 2.35，官方二进制要求）
- systemd，`sudo` 权限
- `uv`（依赖与虚拟环境由 uv 管理到项目本地 `.venv`，Python 3.12）
- 本机代理 `127.0.0.1:7890` 存活（抓取境外/被墙站点需要）

### 目录结构

```
/data/www/wwwroot/lightpanda/
├── bin/lightpanda                      # 官方二进制（x86_64-linux）
├── app/server.py                       # FastAPI 服务（唯一业务代码）
├── tests/test_api.py                   # 真实链路接口测试
├── deploy/lightpanda-markdown.service  # systemd 单元（源文件）
├── install.sh                          # 一键安装脚本（Linux / macOS）
├── pyproject.toml                      # uv 项目与依赖声明
├── uv.lock                             # 依赖锁定文件
├── .venv/                              # uv 生成的本地虚拟环境（不入库）
├── AGENTS.md                           # 项目约定
└── README.md
```

### 一键安装（Linux / macOS）

```bash
cd /data/www/wwwroot/lightpanda
./install.sh              # 已有可用二进制则跳过下载，幂等
./install.sh --force      # 强制重新下载 lightpanda 二进制（原子替换）
LIGHTPANDA_VERSION=1.0.9 ./install.sh   # 指定版本
```

脚本做的事：检测系统/架构 → 下载对应 lightpanda 二进制到 `bin/`（临时文件校验后原子替换，失败不覆盖已有文件）→ 缺 uv 则自动安装 → `uv sync` 创建 `.venv` → 校验 health 并抓取 example.com。
脚本**不修改系统服务**（不装 systemd / launchd），后台常驻需按下方步骤手动配置。Windows 无官方二进制，请勿使用（仅 Linux / macOS）。

### 手动部署

```bash
cd /data/www/wwwroot/lightpanda

# 1. 创建本地虚拟环境并安装依赖（Python 3.12）
uv sync

# 2. 下载官方二进制并验证
curl -sSL -o bin/lightpanda \
  https://github.com/lightpanda-io/browser/releases/download/1.0.9/lightpanda-x86_64-linux
chmod +x bin/lightpanda
./bin/lightpanda version

# 3. 安装 systemd 单元（开机自启；若项目路径不同，先改 unit 中的 WorkingDirectory/ExecStart）
sudo cp deploy/lightpanda-markdown.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now lightpanda-markdown

# 4. 验证
systemctl is-active lightpanda-markdown
curl -s http://127.0.0.1:9710/health
curl -s http://127.0.0.1:9710/convert -H 'Content-Type: application/json' \
  -d '{"url":"https://example.com"}' | jq -r .markdown | head

# 5. 跑测试（需服务已运行）
uv run pytest tests/ -v
```

### 更新部署

修改代码或单元文件后：

```bash
cd /data/www/wwwroot/lightpanda
# 若依赖有变：uv sync
# 若改了 unit：
sudo cp deploy/lightpanda-markdown.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl restart lightpanda-markdown
uv run pytest tests/ -q
```

### 停止与卸载

```bash
sudo systemctl disable --now lightpanda-markdown
sudo rm /etc/systemd/system/lightpanda-markdown.service
sudo systemctl daemon-reload
```

## 接口

监听地址：`http://127.0.0.1:9710`（仅本机）

### `GET /health`

```json
{"status": "ok"}
```

### `POST /convert`

请求体（JSON）：

| 字段 | 类型 | 必填 | 默认 | 说明 |
| --- | --- | --- | --- | --- |
| `url` | string | 是 | - | 仅支持 `http://` / `https://` |
| `wait_until` | string | 否 | `load` | `domcontentloaded` / `load` / `networkidle` / `networkalmostidle` / `done` / `settled` |
| `wait_ms` | int | 否 | 不传 | 等待时间上限（0~60000），页面就绪即提前返回，不是固定睡眠 |
| `timeout_ms` | int | 否 | 30000 | 单请求超时（1000~120000） |
| `obey_robots` | bool | 否 | `false` | 是否遵守 robots.txt |

响应：

```json
{
  "url": "https://example.com",
  "markdown": "# 标题\n\n正文...",
  "elapsed_ms": 175
}
```

### `GET /convert`

参数形式同上，例如：

```bash
curl 'http://127.0.0.1:9710/convert?url=https://example.com'
```

### 调用示例

```bash
# POST JSON
curl -s http://127.0.0.1:9710/convert \
  -H 'Content-Type: application/json' \
  -d '{"url":"https://example.com"}'

# 等待 JS 渲染后抓取
curl -s http://127.0.0.1:9710/convert \
  -H 'Content-Type: application/json' \
  -d '{"url":"https://example.com","wait_until":"networkidle","wait_ms":3000}' | jq -r .markdown
```

### 错误码

| 状态码 | 含义 |
| --- | --- |
| 400 | URL 非法（非 http/https）或 `wait_until` 非法 |
| 422 | 请求体字段类型/范围校验失败（FastAPI 默认） |
| 500 | 无法启动 lightpanda 二进制 |
| 502 | lightpanda 抓取失败（域名无法解析、HTTP 错误等）或输出为空；若为「未返回任何内容」，多为直连被阻断，见下方排障 |
| 504 | 抓取超时（子进程会被杀掉） |

## 配置（环境变量）

监听地址固定为 `127.0.0.1:9710`（由 systemd `ExecStart` 指定）。

| 变量 | 默认值 | 说明 |
| --- | --- | --- |
| `LIGHTPANDA_BIN` | `<项目>/bin/lightpanda` | 二进制路径 |
| `MAX_CONCURRENCY` | `4` | 同时运行的 lightpanda 子进程数上限 |
| `REQUEST_TIMEOUT` | `30` | 默认单请求超时（秒） |

## 运维

```bash
systemctl status lightpanda-markdown
systemctl restart lightpanda-markdown
journalctl -u lightpanda-markdown -f
```

systemd 单元源文件：`deploy/lightpanda-markdown.service`，已复制到 `/etc/systemd/system/` 并 `enable`。
Python 环境为项目本地 `.venv`（由 uv 依据 `pyproject.toml` + `uv.lock` 生成，Python 3.12），systemd 的 `ExecStart` 直接指向 `.venv/bin/python`。
更新部署见上方「部署 → 更新部署」。

## 排障

- **502 `lightpanda 未返回任何内容`**：常见于境外/被墙站点。lightpanda 直连被阻断时退出码仍为 0、stdout 为空。unit 中已配置本机代理 `http_proxy/https_proxy=http://127.0.0.1:7890` 和 `no_proxy=localhost,127.0.0.1,::1`，并验证 `https://www.rockbundartmuseum.org/` 正常（~35KB Markdown）。若新增类似站点仍为空，先确认代理端口（7890）存活、`no_proxy` 未把目标误排除。
- 直接看二进制行为（可带代理环境）：
  ```bash
  cd /data/www/wwwroot/lightpanda
  ./bin/lightpanda fetch --dump markdown --log-format pretty --log-level info <URL>
  ```

## 测试

服务需先运行，然后：

```bash
cd /data/www/wwwroot/lightpanda
uv run pytest tests/ -v
```

测试真实请求 `127.0.0.1:9710` 和真实页面（example.com + 本地带 JS 的临时站点），覆盖健康检查、POST/GET 转换、JS 渲染、非法 URL 400、非法参数 400、坏域名 502、超时 504、5 并发。

## 升级二进制

```bash
cd /data/www/wwwroot/lightpanda
curl -sSL -o bin/lightpanda https://github.com/lightpanda-io/browser/releases/download/<TAG>/lightpanda-x86_64-linux
chmod +x bin/lightpanda
./bin/lightpanda version
systemctl restart lightpanda-markdown
```
