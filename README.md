# VIP Stream Resolver

**English below · 中文说明如下 · Maintainer / 维护者：zhiye · Version / 版本：3.1.0**

A Windows desktop application for resolving supported video-page links through configurable third-party endpoints and playing returned HLS media in a local browser player.

一个 Windows 桌面应用：将支持的视频播放页链接交给可配置的第三方解析端点，并通过本地浏览器播放器播放返回的 HLS 媒体。

> 使用前请阅读[免责声明](#免责声明)与[安全策略](SECURITY.md)。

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
git clone https://github.com/yangyi-student/vip-stream-resolver.git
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

更换图标时编辑 `assets/icon-source.jpg`，再执行：

```powershell
python tools/make_icons.py
```

脚本会重写 `app.ico`（16/24/32/48/64/128/256）与 `app.png`（256×256 圆角透明）；生成图标需要 Pillow，运行时不需要。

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
app.ico                 程序图标（含 16–256 共 7 档，由生成脚本产出）
app.png                 窗口与任务栏图标（256×256，内嵌进 exe）
assets/icon-source.jpg  图标原始素材
tools/make_icons.py     从原始素材重新生成 app.ico / app.png（需 Pillow）
tools/publish.ps1       首次发布：单次建仓 + 单次推送，失败不重试
build.ps1               离线验证、EXE 与发布 ZIP 构建
docs/                   用户指南与安全审计报告
licenses/               第三方许可证
tests/                  离线单元测试与显式在线集成测试
```

### 发布到 GitHub

仓库首次发布使用单次推送脚本，避免重复建仓或反复推送触发账号风控：

```powershell
$env:GITHUB_TOKEN = 'github_pat_...'
.\tools\publish.ps1
```

脚本行为固定：本地预检 → 解析账号 → 查询同名仓库（已存在即中止，不推送）→ 建仓 → 设置远端与 topics → **一条** `git push`，失败立即停止且不重试。令牌通过 `GIT_CONFIG_*` 环境变量传入，不写入 `.git/config`、不出现在命令行参数里。可先用 `.\tools\publish.ps1 -DryRun` 查看计划（不联网）。

### 开源与反馈

- 本项目原始代码采用 [MIT License](LICENSE)，署名 **zhiye**。
- hls.js 及其衍生内容的许可见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) 和 `licenses/`。
- 外部视频平台、解析端点与媒体服务各自拥有独立名称、内容和许可；本项目不将 MIT 许可证扩展到这些外部材料。
- 贡献流程见 [CONTRIBUTING.md](CONTRIBUTING.md)，漏洞报告见 [SECURITY.md](SECURITY.md)。
- 整理与审计记录见 [CHANGELOG.md](CHANGELOG.md) 和 [docs/OPEN_SOURCE_AUDIT.md](docs/OPEN_SOURCE_AUDIT.md)。

### 免责声明

> 下载、运行或分发本项目，即视为你已阅读并理解以下内容。

- **工具性质**：本项目是客户端工具，把用户提供的播放页链接交给第三方解析端点，并在本机回环地址上播放第三方返回的媒体地址。它不提供、不托管、不缓存、不分发任何视频内容。
- **无关联**：本项目与腾讯视频、优酷、爱奇艺、芒果 TV 等平台，以及 `parsers.json` 中列出的任何第三方服务，均无隶属、合作、授权或背书关系。平台名称、商标与内容归各自权利人所有。
- **依赖第三方**：解析线路由第三方维护，其可用性、返回内容、日志记录与合规状况不受本项目控制。线路失效、返回异常内容或服务变更，不属于本项目的缺陷范围。
- **不含破解组件**：仓库中不包含账号登录、会员凭据、付费绕过或 DRM 解密实现；程序能力完全取决于第三方端点返回的结果。
- **使用责任**：请在所在地区法律、平台服务条款与版权要求允许的范围内使用；不得用于商业传播、二次分发受版权保护的内容或其他违法用途。因使用产生的后果由使用者自行承担。
- **无担保**：软件按 MIT 许可证“现状”提供，不附带任何明示或默示担保，包括适销性、特定用途适用性与不侵权担保。
- **责任限制**：在适用法律允许的最大范围内，作者与贡献者不对因使用或无法使用本项目而产生的任何直接、间接、附带或后果性损失承担责任。
- **权利通知**：若权利人认为本项目或其文档存在不当之处，请通过仓库 Issue 或 Security 渠道联系，维护者核实后会及时处理。

[Back to top / 返回顶部](#vip-stream-resolver)

## English

### Overview

VIP Stream Resolver is a Windows desktop video-link resolver and local HLS player. It submits supported video-page URLs to configurable third-party endpoints, validates returned playlists and segments, and presents them in a browser-based player.

It includes a Tk desktop workbench, configurable resolver tiers, a loopback-only HTTP server, a bundled hls.js player, explicit fallback-page links, and standard-library security checks. Video files, account login, platform membership systems, a downloader, and an auto-updater are outside the application's feature set.

> Read the [Disclaimer](#disclaimer) and the [Security Policy](SECURITY.md) before use.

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
git clone https://github.com/yangyi-student/vip-stream-resolver.git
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

To change the icon, replace `assets/icon-source.jpg` and run `python tools/make_icons.py`. It rewrites `app.ico` (16/24/32/48/64/128/256) and `app.png` (256×256, rounded alpha). Pillow is needed only for that step.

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
| `app.ico`, `app.png` | Application and window icons (16–256 sizes, 256×256 PNG) |
| `assets/icon-source.jpg`, `tools/make_icons.py` | Icon source artwork and regeneration helper (needs Pillow) |
| `tools/publish.ps1` | One-shot repository creation and a single push (no retry) |
| `parsers.json`, `parsers.schema.json` | Resolver configuration and schema |
| `build.ps1` | Offline validation, EXE, and release archive build |
| `docs/`, `licenses/`, `tests/` | Guides, audit records, third-party licenses, and tests |

### Publishing

First publication uses a single-shot script so the repository is never created twice and the branch is never pushed repeatedly:

```powershell
$env:GITHUB_TOKEN = 'github_pat_...'
.\tools\publish.ps1
```

The script performs local pre-flight, resolves the account, checks whether the repository already exists (an existing repository aborts before any push), creates the repository, configures the remote and topics, then runs exactly one `git push`. A failure stops immediately without retrying. The token travels through `GIT_CONFIG_*` environment variables, so it stays out of `.git/config` and out of the command line. Use `.\tools\publish.ps1 -DryRun` to print the plan without touching the network.

### License and community

Original project code is released under the [MIT License](LICENSE), copyright **zhiye**. hls.js is third-party software under Apache-2.0; see [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) and `licenses/`. External platform names, media, and services retain their respective ownership and terms.

See [CONTRIBUTING.md](CONTRIBUTING.md), [SECURITY.md](SECURITY.md), [CHANGELOG.md](CHANGELOG.md), and [the open-source audit report](docs/OPEN_SOURCE_AUDIT.md).

### Disclaimer

> Downloading, running, or redistributing this project means you have read and understood the following.

- **What this is.** A client-side tool that hands a user-supplied page URL to third-party resolver endpoints and plays the media address those endpoints return over a loopback address on your own machine. It does not provide, host, cache, or distribute any video content.
- **No affiliation.** This project has no affiliation with, partnership with, authorization from, or endorsement by Tencent Video, Youku, iQIYI, Mango TV, any other platform, or any endpoint listed in `parsers.json`. Platform names, trademarks, and content belong to their respective owners.
- **Third-party dependency.** Resolver endpoints are operated by third parties. Their availability, returned content, logging, and compliance are outside this project's control. A dead endpoint, unexpected response, or service change is not a defect in this project.
- **No circumvention components.** The repository contains no account login, membership credentials, payment bypass, or DRM decryption implementation; the program's capability is limited to whatever a third-party endpoint returns.
- **Your responsibility.** Use this project only where the law of your jurisdiction, platform terms of service, and copyright requirements allow it. Do not use it for commercial distribution, redistribution of copyrighted material, or any unlawful purpose. You bear the consequences of your own use.
- **No warranty.** The software is provided "AS IS" under the MIT License, without warranties or conditions of any kind, express or implied, including merchantability, fitness for a particular purpose, and non-infringement.
- **Limitation of liability.** To the maximum extent permitted by applicable law, the author and contributors are not liable for any direct, indirect, incidental, or consequential loss arising from the use of, or inability to use, this project.
- **Rights notices.** If a rights holder believes this project or its documentation is inappropriate, contact the maintainer through the repository's Issue or Security channel; verified concerns will be addressed promptly.

[Back to top / 返回顶部](#vip-stream-resolver)
