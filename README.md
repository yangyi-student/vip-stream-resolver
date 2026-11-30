# VIP Stream Resolver

**English below · 中文说明如下 · Maintainer / 维护者：zhiye · Version / 版本：3.1.0**

A Windows desktop application for resolving supported video-page links through configurable third-party endpoints and playing returned HLS media in a local browser player.

一个 Windows 桌面应用：将支持的视频播放页链接交给可配置的第三方解析端点，并通过本地浏览器播放器播放返回的 HLS 媒体。

## 中文

### 功能与边界

- 桌面工作台：链接输入、线路状态、解析日志、取消和重试。
- 支持腾讯视频、优酷、爱奇艺等页面的链接识别；实际解析成功率取决于所选第三方服务。
- 本地 HTTP 服务仅监听 `127.0.0.1`，使用随机端口和随机会话令牌。
- 本地 hls.js 播放器支持直连与本机代理模式、播放状态显示和超时恢复。
- 解析结果页通过用户主动点击的外部链接打开，不嵌入本地播放器。
- 项目不包含视频文件、账户登录、平台会员系统、下载器或自动更新器。

### 数据流与网络行为

1. 用户输入的视频页 URL 会发送至默认主端点 `api-api.789jiexi.net`，失败时按 `parsers.json` 中的配置探测备用线路。
2. 第三方端点可返回媒体清单地址或解析页面；应用随后请求媒体服务器，以检查并播放媒体。
3. 同一输入可能触发多个端点请求。输入 URL 中的标识符或查询参数会被这些端点接收；分享日志前请检查其中是否含私人信息。
4. 本地 API 需要随机会话令牌，检查 `Host`、`Origin`、`Sec-Fetch-Site`；所有外部 URL 和重定向均检查协议、凭据及非公网地址。
5. HTTPS 使用系统信任库验证证书和主机名。源链接处理依赖的第三方服务，其可用性与内容不由本项目控制。

### 环境

- Windows 10/11，64 位。
- 源码运行：Python 3.11+，包含 Tk/Tcl 的 `tkinter`。
- 播放：支持 MediaSource 的 Chrome 或 Edge。
- Python 运行逻辑使用标准库及项目内 `net_security.py`；浏览器端捆绑 hls.js 1.5.17。
- EXE 构建：PowerShell 与 `requirements-build.txt` 中的 PyInstaller。

### 源码运行

```powershell
git clone https://github.com/zhiye/vip-stream-resolver.git
cd vip-stream-resolver
python vip_stream_resolver.py
```

将视频页链接粘贴到输入框，按 **Enter** 开始。快捷键：**Ctrl+Enter** 复制解析结果，**Esc** 清空输入，**F5** 重试。

### 命令行

```powershell
python vip_stream_resolver.py --resolve "https://v.qq.com/x/cover/[video-id].html"
python vip_stream_resolver.py --selftest "https://v.qq.com/x/cover/[video-id].html"
python vip_stream_resolver.py --play "https://v.qq.com/x/cover/[video-id].html"
python vip_stream_resolver.py --serve 8765
```

`--serve` 的播放器 API 地址需要本次进程生成的 `session` 参数。输出与界面日志会移除 URL 查询参数；**Ctrl+Enter** 是显式的完整链接复制操作。

### 配置

`parsers.json` 最多容纳 32 条 HTTPS 线路。每条包含 `name`、带 `url=` 或 `jx=` 目标参数的 `url`、0–19 的 `tier`，以及可选的 1–60 秒 `timeout`。目标参数可使用 `{url}` 占位符。字段约束见 [parsers.schema.json](parsers.schema.json)。

```json
{
  "version": 2,
  "parsers": [
    {
      "name": "Example resolver",
      "url": "https://resolver.example/parse?url=",
      "tier": 0,
      "timeout": 8
    }
  ]
}
```

`resolver.example` 仅用于格式演示，不是内置线路。配置文件存在时，错误会明确报告，而不是静默切换到另一组服务。

### 测试与构建

```powershell
python -m unittest discover -s tests -v
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-build.txt
.\.venv\Scripts\python.exe -m pip check
.\build.ps1
```

构建先执行离线检查，输出至 `dist/` 和 `release/`。EXE 与 ZIP 不进入 Git。哈希清单位于 `release/SHA256SUMS.txt`。

```powershell
python tests/integration_resolve.py "https://v.qq.com/x/cover/[video-id].html"
```

在线集成测试需显式执行，默认构建不访问真实视频站点。

### 项目结构

```text
vip_stream_resolver.py   应用入口、解析引擎、桌面 UI 与本地服务
net_security.py         TLS、URL、重定向、请求来源与读取边界
player.html             本地播放器界面
hls.min.js              上游 hls.js 1.5.17 浏览器构建
parsers.json            第三方线路配置
parsers.schema.json     配置结构规范
build.ps1               离线验证、EXE 与发布 ZIP 构建
docs/                   用户指南与安全审计报告
licenses/               第三方许可证
tests/                  离线单元测试与显式在线集成测试
```

### 开源与反馈

- 本项目原始代码采用 [MIT License](LICENSE)，署名 **zhiye**。
- hls.js 及其衍生内容的许可见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) 和 `licenses/`。
- 外部视频平台、解析端点与媒体服务各自拥有独立名称、内容和许可；本项目不将 MIT 许可证扩展到这些外部材料。
- 贡献流程见 [CONTRIBUTING.md](CONTRIBUTING.md)，漏洞报告见 [SECURITY.md](SECURITY.md)。
- 整理与审计记录见 [CHANGELOG.md](CHANGELOG.md) 和 [docs/OPEN_SOURCE_AUDIT.md](docs/OPEN_SOURCE_AUDIT.md)。

[Back to top / 返回顶部](#vip-stream-resolver)

## English

### Overview

VIP Stream Resolver is a Windows desktop video-link resolver and local HLS player. It submits supported video-page URLs to configurable third-party endpoints, validates returned playlists and segments, and presents them in a browser-based player.

It includes a Tk desktop workbench, configurable resolver tiers, a loopback-only HTTP server, a bundled hls.js player, explicit fallback-page links, and standard-library security checks. Video files, account login, platform membership systems, a downloader, and an auto-updater are outside the application's feature set.

### Network behavior and privacy

1. A submitted video-page URL is sent to `api-api.789jiexi.net`. On failure, the configured endpoints in `parsers.json` are probed by tier.
2. Third-party responses can provide media playlists or resolver pages. Media servers are subsequently contacted for validation and playback.
3. A single submission can contact several endpoints, which receive the URL including its identifiers and query parameters. Review shared logs for private information.
4. Local API calls require a random per-process session token. The server validates `Host`, `Origin`, and `Sec-Fetch-Site`; outbound URLs and redirects are restricted to public HTTP(S) destinations without embedded credentials.
5. HTTPS certificate and hostname validation use the operating system trust store. Third-party resolver availability and content are independent of this project.

### Requirements

- 64-bit Windows 10/11.
- Python 3.11+ with Tk/Tcl (`tkinter`) for source execution.
- Chrome or Edge with MediaSource support.
- Standard-library Python runtime plus the project-local `net_security.py`; bundled hls.js 1.5.17 in the browser.
- PowerShell and the pinned PyInstaller dependency in `requirements-build.txt` for EXE builds.

### Run from source

```powershell
git clone https://github.com/zhiye/vip-stream-resolver.git
cd vip-stream-resolver
python vip_stream_resolver.py
```

Paste a video-page URL and press **Enter**. **Ctrl+Enter** copies the resolved URL, **Esc** clears the field, and **F5** retries.

### CLI

```powershell
python vip_stream_resolver.py --resolve "https://v.qq.com/x/cover/[video-id].html"
python vip_stream_resolver.py --selftest "https://v.qq.com/x/cover/[video-id].html"
python vip_stream_resolver.py --play "https://v.qq.com/x/cover/[video-id].html"
python vip_stream_resolver.py --serve 8765
```

Player API requests require the process-generated `session` token. UI and CLI diagnostics remove URL query strings; **Ctrl+Enter** explicitly copies the full result.

### Configuration

`parsers.json` accepts up to 32 HTTPS endpoints. Each entry has a `name`, a `url` containing a `url=` or `jx=` target parameter, a `tier` from 0 to 19, and an optional `timeout` from 1 to 60 seconds. The `{url}` placeholder is supported. See [parsers.schema.json](parsers.schema.json).

The `resolver.example` hostname in the Chinese example documents the format only; it is not a bundled endpoint. A malformed existing configuration produces a clear error instead of silently selecting a different service.

### Test and build

```powershell
python -m unittest discover -s tests -v
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-build.txt
.\.venv\Scripts\python.exe -m pip check
.\build.ps1
```

Builds run offline checks and write to `dist/` and `release/`. Generated binaries and archives are excluded from Git; `release/SHA256SUMS.txt` records their hashes.

```powershell
python tests/integration_resolve.py "https://v.qq.com/x/cover/[video-id].html"
```

The integration resolver is an explicit online test and is not part of the default build.

### Source layout

| Path | Purpose |
|---|---|
| `vip_stream_resolver.py` | Application entry point, resolver engine, desktop UI, local server |
| `net_security.py` | TLS, URL, redirect, request-origin, and response-size controls |
| `player.html` | Local HLS player |
| `hls.min.js` | Unmodified upstream hls.js 1.5.17 browser build |
| `parsers.json`, `parsers.schema.json` | Resolver configuration and schema |
| `build.ps1` | Offline validation, EXE, and release archive build |
| `docs/`, `licenses/`, `tests/` | Guides, audit records, third-party licenses, and tests |

### License and community

Original project code is released under the [MIT License](LICENSE), copyright **zhiye**. hls.js is third-party software under Apache-2.0; see [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) and `licenses/`. External platform names, media, and services retain their respective ownership and terms.

See [CONTRIBUTING.md](CONTRIBUTING.md), [SECURITY.md](SECURITY.md), [CHANGELOG.md](CHANGELOG.md), and [the open-source audit report](docs/OPEN_SOURCE_AUDIT.md).
