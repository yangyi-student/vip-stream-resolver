# 开源前整理与安全审计报告

- 项目：**VIP Stream Resolver**
- 版本：**3.2.0**（3.2.0 复核：2026-12-01）
- 维护者：**[@yangyi-student](https://github.com/yangyi-student)**
- 审计日期：2026-11-30（初版）· 2026-12-01（3.2.0 复核）
- 范围：原 `vip追剧软件_v2` 项目中的 Python、HTML、JSON、PowerShell、hls.js、图片、二进制及 Git 边界。
- 状态：本地整理、修复和离线验收；GitHub 仓库关联与推送尚未执行。

## 1. 原始项目盘点

原项目为 3,454 行的单文件 Python 应用，包含 Tk Canvas 自绘桌面 UI、视频链接解析、本地 HLS 服务和 PyInstaller 构建脚本。目录同时包含 EXE、ZIP、分享包和六张截图，其中两张截图完全重复。

仓库最初位于本地工作区的父目录，没有提交、没有 remote，项目及多个本地目录处于未跟踪状态。发布前已将英文项目目录独立出来，发布范围限于本项目目录。

## 2. 发现与处置

| 原始级别 | 发现 | 处置与证据 |
|---|---|---|
| 高 | 回环代理接受任意 URL，通配 CORS 允许网页读取结果，形成本机 SSRF 面 | `net_security.py` 统一校验 HTTP(S)、凭据、非公网 IP、DNS 全部结果、每跳重定向；本地 API 校验随机会话、Host、Origin、Sec-Fetch-Site。`tests/test_local_player.py` 有真实回环 HTTP 回归测试。 |
| 高 | 全局关闭 TLS 证书与主机名验证 | 删除 `CERT_NONE` 与 `check_hostname=False`；统一使用 `ssl.create_default_context()` 与安全重定向处理器。 |
| 中 | 第三方接收视频 URL，但界面写“数据不上传” | README、用户指南、界面明确说明第三方请求流向；日志移除查询参数。 |
| 中 | 缓存按部分视频 ID 共享，分片缓存未计量总字节 | 清单仅按完整 URL 建键；清单和分片实现读取更新的 LRU；分片缓存按 96 项、128 MiB 总字节限制。 |
| 中 | 分片下载和预取任务缺少有效上限 | 单项最大 16 MiB、清单最大 2 MiB、预取最多前 8 项；固定双线程执行器、最多 4 个预取任务；16 个 single-flight 项。 |
| 中 | 第三方页面无 sandbox 的 iframe 嵌入本地播放器 | 改为显式用户点击的外部标签页，使用 `noopener noreferrer nofollow`；CSP 设置 `frame-src 'none'`。 |
| 中 | 缺少 `ui_kit`，GUI 源码导入会失败 | 改为当前模块的 UI 工具命名空间 `import sys as K`；`K.Button` 等引用仍指向已定义类。源码已直接导入验证。 |
| 中 | hls.js 无完整许可和可审计来源，source map 引用缺失文件 | 记录上游、精确 URL、原始/修改后哈希；添加 Apache-2.0 和 hls.js 原始许可说明；只删除不存在的 map 引用。 |
| 低 | URL 和签名参数进入日志、剪贴板与磁盘日志 | 显示与 CLI 使用 `redact_text()`，移除常规磁盘日志；用户显式 Ctrl+Enter 完整复制操作保留。 |
| 低 | 配置错误静默回退，类型、协议和字段不受约束 | 严格校验字段、32 条上限、HTTPS 目标参数、tier 和 timeout；配置存在且损坏时明确报错。新增 JSON Schema。 |
| 低 | 取消按钮仅取消 UI 状态 | 本轮保留既有工作线程调度，报告为后续改进项；没有把取消描述成强制断开所有连接。 |

## 3. 秘密与隐私扫描

对 Python、PowerShell、HTML、JSON、Markdown 和文本执行了秘密模式扫描，包括私钥、GitHub token、Bearer、Cookie、常见密码字段、云密钥和本机绝对路径。

- 未发现项目用户账户密码、Cookie、私钥或 GitHub 凭据。
- 接口请求常量与 AES 参数是第三方解析协议配置，不是项目账户凭据；保留其功能并注明用途。
- 清除源码及文档中的旧署名、旧项目路径和旧可执行文件命令。
- 截图无 EXIF/文本附加元数据。旧截图属于 v3.0 且包含真实示例 URL，因此从发布源码树移入本地归档，不作为新 UI 的预览。

## 4. 第三方许可与构建供应链

- 原始项目代码：MIT，Copyright (c) 2026 yangyi-student。
- hls.js 1.5.17：Apache-2.0；上游项目 `video-dev/hls.js`。
- 上游库：`https://cdn.jsdelivr.net/npm/hls.js@1.5.17/dist/hls.min.js`。
- 上游原始文件：413,952 字节，SHA-256 `484054E8CD03D3F6D1781FB7F402BDC318D8A4C527F933A95C624E27CC9A9470`。
- 当前库文件：413,916 字节，SHA-256 `EB7794F2634EDF8002D4DCA419FFD84698166B285AA57A983E0602E921F76C96`。
- 许可证据：`https://cdn.jsdelivr.net/gh/video-dev/hls.js@v1.5.17/LICENSE`。
- PyInstaller 6.22.3 及六个传递依赖使用精确版本和 wheel SHA-256，见 `requirements-build.txt`。
- 独立 `.venv` 使用本地已下载、哈希匹配的 wheel 安装，Python 3.11.9 x64，`pip check` 通过。

## 5. 验收矩阵

| 验收项 | 方法 | 结果 |
|---|---|---|
| Python 导入 | `import vip_stream_resolver` | 通过；名称、版本、署名正确 |
| TLS 默认值 | SSLContext 属性和 mock 接线测试 | 通过；CERT_REQUIRED、hostname checks 开启 |
| 本地 HTTP | 16 项 API、静态资源、鉴权、来源、路径与 Range 测试 | 通过 |
| URL/DNS/重定向 | 模拟公网、私网、回环、保留名、组播与重定向 | 通过 |
| AES | 已知密文向量、长度、Base64、PKCS#7、UTF-8 | 通过 |
| 配置 | 内置配置、严格类型、无效 URL、大小写与超时 | 通过 |
| 缓存/并发 | 字节 LRU、清单精确键、single-flight 成功/失败 | 通过 |
| JavaScript | Node.js 解析所有内联脚本和 hls.js | 通过 |
| 资源与许可 | 自动检查项目身份、双语、许可证、依赖哈希与源码库存 | 通过 |
| 在线解析 | 未在默认构建执行 | 单独脚本 `tests/integration_resolve.py`，等待显式运行 |
| 浏览器播放 | 离线资源检查已完成；真实媒体播放未声称通过 | 需独立在线验收 |
| 二进制 | 由当前源码在独立 `.venv` 中构建并冒烟测试 | 通过，详见第 8 节 |

完整测试以实际命令输出为准：`python -m unittest discover -s tests -v`。报告中不把中间失败轮次当作最终结果。

## 6. 入库范围

入库：Python 源码、HTML、JSON、图标、hls.js、构建脚本、文档、许可证、测试和 GitHub 社区模板。

排除：`.venv/`、`__pycache__/`、`*.pyc`、日志、`dist/`、`release/`、EXE、ZIP、旧分享包和旧截图。旧材料保存在项目目录之外的本地归档中，不属于发布树。

## 7. 构建与产物实测

构建命令：`.\build.ps1 -Python .\.venv\Scripts\python.exe`，环境 Python 3.11.9 x64、PyInstaller 6.22.3。

| 项 | 结果 |
|---|---|
| 离线测试 | 90 项全部通过（含图标资产、README 结构与 B 站引擎用例） |
| `pip check` | 无损坏依赖 |
| EXE | 约 12.7 MB（PyInstaller 每次构建字节数略有浮动，以实际产物为准），产品名 `VIP Stream Resolver`，版本 3.2.0，公司 `yangyi-student` |
| EXE SHA-256 | 见发布包 `release/SHA256SUMS.txt`（构建时生成，避免文档与产物互相绑定） |
| ZIP SHA-256 | 见发布包 `release/SHA256SUMS.txt`（每次构建生成，包内含本文件，故不在此固定） |
| 图标 | `app.ico` 16/24/32/48/64/128/256 七档；从 EXE 提取的 32×32 图标与 `app.ico` 对应帧像素差为 0 |
| 签名状态 | `NotSigned`（未配置代码签名证书，发布页需如实标注） |
| ZIP 内容 | 15 项：EXE、配置与 Schema、README、MIT 许可证、第三方声明、hls.js 及其许可证、Apache-2.0、用户指南、审计报告、`docs/BILIBILI.md`、`app.ico`、`app.png` |
| 冒烟测试 | 仅监听 `127.0.0.1`；`player.html` 200；内嵌 `hls.min.js` 哈希与源码一致；无会话 403；错误令牌 403；跨源 403；有效会话返回 3.2.0 |
| 模块收集 | EXE 能正常启动并响应，说明 `net_security` 已随包收集 |

构建过程中发现并修复了构建脚本缺陷：PowerShell 5.1 在 `$ErrorActionPreference = 'Stop'` 下会把原生命令写入 stderr 当成终止错误，导致测试阶段误判失败。现按退出码判定，并在失败时立即终止、不生成发布包。

## 7.1 3.2.0 复核要点

- 新增 B 站原生引擎：`bilibili_api.py` 与 `docs/BILIBILI.md` 已随包发布，`.gitignore` 排除本地 `bili.json`。
- 广告跳过（片头 `trim`、中插 `skip_ranges`、目录簇/断点判定）已整体移除：结构启发式会误判片尾预告，实测 360 资源 23:00–23:18 被误标，故不再提供该功能。
- 启动弹窗新增使用声明：片源来自第三方聚合站，画面广告真假未知，因轻信广告导致的损失由用户自负。
- 版本断言（`APP_VERSION`、本地 API 版本字段、README/使用指南徽章与文案）已同步为 3.2.0。
- 依赖面复核：无新增第三方运行时依赖；`pip check` 无冲突。
- 凭据复核：仓库内无 `SESSDATA`、令牌或密钥；`bili.json` 仅本地存在且被 `.gitignore` 排除；文档中出现的 `SESSDATA=xxxx` 为占位示例。
- 端点复核：聚合站 `非凡资源` 仅提供明文 `http`（`https` 握手失败），该请求不携带任何凭据，仅用于公开列表查询；其余五个源均为 `https`。
- 本地路径复核：README 与文档中不含开发机路径；测试用例显式断言 README 不得出现 `D:\\vip` 与本机用户名。

## 8. 仍未完成或需单独确认的事项

- 真实视频站点的在线解析与浏览器播放未在本轮执行，不作为已通过项。
- 界面预览截图仍是旧版本，已移出发布树；发布前应以 v3.2.0 界面重新截图，并使用脱敏示例地址。
- 代码签名证书未配置，EXE 为未签名状态。
- 取消按钮只停止界面呈现，底层网络任务不会强制中断，已列为后续改进项。
- 若要在公开仓库长期维护，建议在 CI 中复跑离线测试，并对发布 ZIP 做哈希公布。

## 9. 发布边界

本地整理、安全修复、测试、构建与独立仓库初始化均已完成。发布使用 `tools/publish.ps1`：先检查目标仓库是否存在（存在即中止），再创建仓库、设置 origin 与 topics，最后只执行一条 `git push`，失败立即停止且不重试。推送账号为 `yangyi-student`，与项目作者署名一致。

令牌来自本机 Git Credential Manager，通过 `GIT_CONFIG_*` 环境变量传给 git，不写入 `.git/config`、不出现在命令行参数中。
