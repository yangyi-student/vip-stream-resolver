# B 站（哔哩哔哩）解析通道

VIP Stream Resolver 3.2 起内置 **B 站原生引擎**（`bilibili_api.py`），番剧 / 影视 / 普通投稿都能像腾讯、爱奇艺一样：粘链接 → 解析 → 本地播放器出片。

---

## 1. 支持的链接形态

| 形态 | 示例 |
|------|------|
| 番剧单集（ep） | `https://www.bilibili.com/bangumi/play/ep3854826` |
| 番剧季（ss） | `https://www.bilibili.com/bangumi/play/ss28747` |
| 普通投稿（BV） | `https://www.bilibili.com/video/BV13n1tzaEfL` |
| 普通投稿（av） | `https://www.bilibili.com/video/av123456` |
| 短链 | `https://b23.tv/xxxxxxx`（自动跟跳转） |

`?from_spmid=...`、`?spm_id_from=...` 这类跟踪参数会自动忽略。

---

## 2. 两条通道（自动选择，不用你管）

### 通道 A：官方 playurl 直取

```
pgc/view/web/season?ep_id=        → 拿 season_title / 分集 / cid / bvid
pgc/player/web/playurl?ep_id=     → durl(mp4) 或 dash
```

- 分辨率优先 `qn=112`（1080P 高码率），可用 `fourk` 打开 4K。
- **没有大会员 Cookie**：会员集只返回 `is_preview=1` 的 **180 秒试看**（qn=32）。
- **有大会员 Cookie**：返回整集，`durl` 多段时播放器自动接续（每段播完接下一段）。

### 通道 B：聚合兜底（默认开启）

官方拿不到整集（试看 / 会员墙 / 无流）时，引擎会：

1. 从 season 元数据里取 **剧名** 与 **第几集**（`第202话` → 202）；
2. 并发查询 6 个实测可用的 macCMS 采集站（360 / 非凡 / 量子 / 魔都 / 百度 / 火狐）；
3. 按「名字匹配度 + 集数是否够 + 集号是否一致」打分出候选，再按 `prefer_original` 决定用原片还是 m3u8（见「选源策略」）；
4. **若该站还提供了 `vod_down_url`（上传原片 mp4），优先播原片**，见下节；
5. 交给原有管线（hls.js 播 m3u8，或播放器直连 / `/api/mp4` 边下边播 mp4）。

判定为「集数不够」的站点会被直接跳过，不会出现「第202集解析成第01集」这种错集。

### 选源策略

| `prefer_original` | 选源行为 |
|---|---|
| `true`（默认） | 优先上传原片 mp4（`vod_down_url`），没有就退回裸 m3u8 |
| `false` | 优先裸 m3u8，没有就退回原片 mp4 |

播放器会先尝试浏览器直连原片（实测不带 Referer 也 206），6 秒内 `readyState<2` 或报错则自动切本地 `/api/mp4` 代理，只切一次；全程不落盘。

### 提速

- 采集站 JSON 走 gzip（量子 133KB→28KB，单站 3.05s→1.12s）；
- 并发查询 + 早退（第一个能出片的站回来就收工）；
- 会员集且无大会员 Cookie 时直接跳过官方 `playurl`；
- 三级缓存：元数据 30 分钟、整季结构 10 分钟、选中结果 10 分钟；
- 实测：冷启 1.6–2.5 秒，同集再点 **0.03 秒**。

## 3. 配置 `bili.json`

程序首次运行时会在 exe/脚本同目录生成模板：

```json
{
  "sessdata": "",
  "qn": 112,
  "fourk": 1,
  "prefer": "durl",
  "prefer_original": true,
  "aggregate_fallback": true,
  "timeout": 12
}
```

| 字段 | 说明 |
|------|------|
| `sessdata` | 大会员 Cookie。填 `SESSDATA=xxxx` 或只填值都行；也可用环境变量 `BILI_SESSDATA` 覆盖（优先级最高） |
| `qn` | 画质代码：127=8K，126=杜比，125=HDR，120=4K，116=1080P60，112=1080P 高码率，80=1080P，64=720P，32=480P |
| `fourk` | 1 = 允许 4K |
| `prefer` | `durl`（默认，mp4 直取，播放器原生吃）或 `dash`（音视频分离，画质上限更高但需客户端合并） |
| `prefer_original` | true 优先播上传原片 mp4（`vod_down_url`），false 优先 m3u8。默认 `true` |
| `aggregate_fallback` | 是否开启聚合兜底 |
| `aggregate_sources` | 可自行替换的采集站列表（`name` + `api`） |
| `timeout` | 单站请求超时（秒），默认 12；也用作聚合并发查询的总预算 |

### 取 SESSDATA

1. 浏览器登录 B 站（大会员账号）；
2. F12 → Application/存储 → Cookies → `https://www.bilibili.com`；
3. 复制 `SESSDATA` 的值（形如 `xxxxxxxx%2Cxxxxxxxxxx%2Cxxxxx%2Axx`），整串粘进 `sessdata`。

`SESSDATA` 等同于账号凭据：**只写在本机 `bili.json`，不要提交到仓库**（`.gitignore` 已忽略）。换设备/退出登录会失效，届时删掉重填即可。

---

## 4. 画质与限制

- 无 Cookie：480P 试看 180 秒（官方限制，不是程序截断）。
- 大会员：1080P 高码率起，`fourk=1` + `qn=120` 可到 4K（`prefer=durl` 时仍按服务端给的 durl 段走）。
- 部分新番有地区限制 / DRM（`is_drm=true`），这类会直接走聚合兜底。
- B 站 PCDN 边缘节点偶发抽风：播放器已有「重载换节点」按钮，点一次会重新解析。

---

## 5. 自测

```bash
# 引擎单测（离线，无需网络）
python -m unittest tests.test_bilibili -v

# 单链接解析（会打印通道、集号、试看标记、聚合命中站）
python bilibili_api.py "https://www.bilibili.com/bangumi/play/ep3854826"

# 走主程序 CLI
python vip_stream_resolver.py --resolve "https://www.bilibili.com/bangumi/play/ep3854826"
```

实测记录（2026-11-30，ep3854826《凡人修仙传》第202话 慕兰之战26）：

```
元数据：凡人修仙传｜《凡人修仙传》第202话 慕兰之战26｜1171s｜会员
playurl(4048) ok：quality=32 is_preview=1
换成 durl 管线：1 段
durl：1 段，合计 180s，480P 标清
官方只给试看（未配置大会员 Cookie），转聚合兜底
[非凡资源] 凡人修仙传 -> 第202集 第202/202 条
聚合命中：非凡资源 / 第202集
→ https://svip.feifei-play.com/20261128/48071_e41fa3d4/index.m3u8（母清单 720P，298 段）
```

---

## 6. 工程说明

| 位置 | 作用 |
|------|------|
| `bilibili_api.py` | 引擎本体：链接识别、season 元数据、playurl、durl/dash 选择、聚合打分兜底 |
| `vip_stream_resolver.py` → `_resolve_bili()` | 主流程分支，B 站链接绕开 789 直解 |
| `vip_stream_resolver.py` → `PlayerHandler._api_resolve_bili()` | 播放器侧：返回 `kind=m3u8` 或 `kind=mp4` |
| `vip_stream_resolver.py` → `PlayerHandler._api_mp4()` | mp4 流式反代，`Range` 透传，可拖拽 |
| `player.html` → `playMp4()` | mp4 分段队列，`ended` 自动接下一段 |

> 为什么必须绕开 789 直解：把 `bilibili.com/bangumi/play/ep...` 交给 789 时，接口会返回 `code=200` 但内容是**完全不相干**的视频（实测返回了一条名为「傻得，是这个嘛，你就这么请求」的 mp4）。只看 `code` 不看内容就会播错片，所以 B 站链接在 `resolve()` 最前面就被分流。
