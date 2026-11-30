# VIP Stream Resolver 使用指南

版本：3.2.0 · 维护者：yangyi-student

## 启动与播放

1. 在包含 Tk 的 Python 3.11+ 环境运行 `python vip_stream_resolver.py`，或运行发布包中的 `vip-stream-resolver.exe`。
2. 粘贴支持的视频页链接，例如 `https://v.qq.com/x/cover/[video-id].html`；B 站番剧链接也行，例如 `https://www.bilibili.com/bangumi/play/ep3854826`。
3. 按 Enter 或点击主按钮。界面会显示平台识别、线路探测与播放器启动状态。
4. 播放器在 Chrome 或 Edge 中打开。右上控件提供快退、快进、直连/代理切换、重载和全屏。
5. 每次启动会先弹出**使用声明**：片源来自第三方聚合站，画面中的广告真假未知，因轻信广告造成的损失由使用者自行承担；点“确定”后进入主界面。

## 快捷键

| 按键 | 功能 |
|---|---|
| Enter | 解析并播放 |
| Ctrl + Enter | 解析并复制完整结果链接 |
| Esc | 清空输入 |
| F5 | 使用上一条链接重试 |
| 鼠标滚轮 | 浏览日志并暂停自动滚动 |

复制全部日志前可检查其中的源页路径。应用日志默认移除 URL 查询参数，不写入 `vip_player.log`。

## 网络行为

输入的视频页 URL 会发送给 `api-api.789jiexi.net`；失败时继续访问 `parsers.json` 中配置的第三方线路。第三方返回的媒体服务器会接收后续清单和分片请求。播放器中的解析页回退以显式链接打开，不嵌入本地页面。

本地服务仅绑定 `127.0.0.1`，随机分配端口。每次运行生成独立随机会话令牌，API 校验该令牌、请求 Host 和浏览器来源。请勿分享仍在运行实例的完整播放器地址。

## 播放异常

- 在播放器点击“重载”，或回主界面按 F5，触发新一轮解析。
- 切换“代理”模式，检查直连与本机代理的差异。
- 临时媒体地址具有时效性，过期后重新解析。
- 第三方端点失效时编辑 `parsers.json`；格式错误会在界面明确报告。
- 在支持系统信任库的 HTTPS 网络环境中使用，以保留证书验证。

## 命令行

```powershell
python vip_stream_resolver.py --resolve "https://v.qq.com/x/cover/[video-id].html"
python vip_stream_resolver.py --resolve "https://www.bilibili.com/bangumi/play/ep3854826"
python vip_stream_resolver.py --selftest "https://v.qq.com/x/cover/[video-id].html"
python vip_stream_resolver.py --play "https://v.qq.com/x/cover/[video-id].html"
python vip_stream_resolver.py --serve 8765
```

`--serve` 启动固定端口的本地服务；播放器 API 的 `session` 参数由进程生成。默认构建执行离线测试，不请求真实视频站点。

## 文件与许可

| 文件 | 作用 |
|---|---|
| `vip-stream-resolver.exe` | 单文件 Windows 程序 |
| `parsers.json` | 可修改的第三方线路配置 |
| `README.md` | 中英文项目说明 |
| `LICENSE` | 原始代码 MIT 许可证，署名 yangyi-student |
| `THIRD_PARTY_NOTICES.md` | hls.js 来源、哈希和第三方声明 |
| `licenses/` | 第三方许可正文 |

`player.html` 和 `hls.min.js` 已内嵌到 EXE，发布 ZIP 中的外部副本用于查看与核对。生成文件不进入源码 Git 仓库。
