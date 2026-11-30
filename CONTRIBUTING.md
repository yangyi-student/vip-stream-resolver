# Contributing to VIP Stream Resolver

维护者 **[@yangyi-student](https://github.com/yangyi-student)**，代码署名 zhiye。本项目使用中文和英文文档，代码标识符采用英文。

## 开发环境

- Windows 10/11 x64。
- Python 3.11+，包含 Tk/Tcl。
- 项目运行逻辑仅依赖 Python 标准库及项目内模块。
- 构建依赖由 `requirements-build.txt` 固定。

## 提交改动

1. 创建独立功能分支，保持每次提交聚焦于一个主题。
2. 修改解析或网络代码时补充标准库 `unittest` 离线测试。
3. 更新中英文 README 中受影响的部分，保持两种语言一致。
4. 不提交 EXE、ZIP、日志、缓存、本机配置、完整带签名媒体 URL 或账户数据。
5. 不将第三方端点的参数、公开常量描述为项目用户凭据。
6. 涉及第三方代码时，记录上游、精确版本、来源、哈希与完整许可证。

## 验收

```powershell
python -m unittest discover -s tests -v
python -m pip check
.\build.ps1
```

默认构建执行离线验证。真实站点的在线测试单独运行，不作为提交的可复现构建条件。

```powershell
python tests/integration_resolve.py "https://v.qq.com/x/cover/[video-id].html"
```

## 代码约定

- 保留 `net_security.py` 的 URL、TLS、重定向、来源与读取边界。
- 所有新的外部请求通过 `open_remote()` 或 `proxy_open()`。
- 本地 API 保持会话令牌、Host、Origin 与 Sec-Fetch-Site 检查。
- 配置字段遵循 `parsers.schema.json`，损坏配置明确报错。
- 日志调用 `redact_text()`，用户主动复制完整结果的操作单独保留。
- 错误反馈使用稳定错误类别，不回传堆栈或本机文件路径。

漏洞反馈采用 [SECURITY.md](SECURITY.md) 的流程；Issue 模板位于 `.github/ISSUE_TEMPLATE/`。
