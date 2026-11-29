# Civitai 集成说明

Genesis 的 Civitai 功能分为三部分：

1. **Civitai 在线工作流解析**：识别 EXIF `UserComment` 中的 Civitai JSON 工作流，并把 AIR URN 自动解析为模型名/版本名；
2. **收藏集下载**：读取当前 API-KEY 用户的 Civitai 收藏集，按向导选择目录、冲突策略与媒体类型后下载入库；
3. **外部服务设置**：API-KEY、代理与下载并发/重试参数。

所有第三方网络请求集中在 `scripts/civitai_api.py`，文件写入全部经由 `scripts/file_manager/`。

## 一、Civitai 解析器与 AIR

`scripts/parsers/civitai.py` 注册在解析器链中（ComfyUI 之后、A1111 之前）。判定条件：JPEG/WEBP 的 EXIF `UserComment` 是 JSON 对象，且含 `resource-stack` / `extraMetadata` / `urn:air:` 特征。

解析流程：

```
UserComment JSON 节点图
  -> 复用 scripts/parsers/comfyui.parse_nodes() 提取提示词/采样参数/模型/放大模型
  -> 对每个 AIR URN 调用 scripts/civitai_api.resolve_air()
```

AIR 格式：`urn:air:{ecosystem}:{type}:{source}:{modelId}@{versionId}`。

- 优先 `GET https://civitai.com/api/v1/model-versions/{versionId}`，取 `model.name` 与 `name`；
- Civitai 返回 404/网络失败时回退 CivArchive：`GET https://civarchive.com/api/v1/civitai/models/{modelId}/versions/{versionId}`；
- 两者都失败时保留 AIR 原文，不阻断入库；
- 解析结果按 `modelId@versionId` 缓存在进程内（成功 24 小时，失败 10 分钟）。

解析器只发网络请求，不读写文件、不访问数据库；网络请求会使用已配置的代理与 API-KEY。

## 二、收藏集下载

### 向导步骤

1. 读取当前 API-KEY 用户的收藏集（`collection.getAllUser`）；
2. 选择目标目录（文件夹选择器：单击选中、双击进入、点击空白取消选中）；
3. 选择冲突策略：
   - 文件同名：跳过（默认）/ 覆盖 / 新文件加 `(N)`；
   - 元数据：远程覆盖 / 保留现有 / 增量更新（默认）；
4. 选择媒体类型（全部 / 图片 / 视频 / 音频）与媒体分级（G / PG-13 / R / X / XXX，默认全选）；
5. 预览清单并确认；
6. 下载（显示最近 50 条进度、成功/跳过/失败计数，可取消）；
7. 结果汇总（完整列出失败条目与跳过条目及其原因）。

### 冲突语义

- **文件同名策略只按文件名判断**。相同 SHA256 但不同文件名的文件不是冲突：`info` 记录复用，目标位置照常新增一份文件。
- 元数据策略仅作用于数据库中已有同 SHA256 记录的 `info`：
  - `overwrite`：用本次解析出的远程元数据覆盖；
  - `keep`：保留现有元数据，不重新解析；
  - `merge`：只补全当前为空/0 的字段；模型绑定仅在没有模型时写入。

### 文件落盘

远端媒体先写入 `data/cache/download`（临时文件），下载完成并计算 SHA256 后，经 `FileManager.import_download()`：

```
cache/download/<uuid>
  -> 文件同名策略处理（skip / overwrite / rename）
  -> os.replace 或跨盘校验复制到 /gallery 目标目录
  -> 写 file/info 记录
  -> 远程生成元数据优先 (image.getGenerationData)，本地解析器补齐缺失字段/模型，再按策略合并
```

只读模式下后端返回 403；前端也会隐藏云端拉取与上传入口。

### 下载参数

| 设置 | 默认 | 范围 | 说明 |
|---|---|---|---|
| 同时下载数 | 2 | 1–16 | 同时执行的文件任务数 |
| 单个下载最大连接数 | 2 | 1–16 | 支持 Range 时按分片连接下载；不支持则回退单连接 |
| 最大重试数 | 16 | 0–10000 | 0 表示无限制 |
| 重试间隔 | 10s | 5–60s | 单次失败后的等待 |
| 下载间隔时间 | 2s | 0–60s | 任务完成后等待多久再启动下一个任务；开始时直接填满并发上限 |

## 三、API-KEY 与代理

- API-KEY 保存在 `data/config.json` 的 `CivitaiApiKey`；`GET /api/v1/settings` 只返回掩码（前 4 位 + `*****` + 后 4 位）。
- `CivitaiSiteDomain` 可选 `civitai.com`（仅 SFW）与 `civitai.red`（无限制）；默认 `civitai.com`。下载 NSFW 内容时建议切换到 `civitai.red`。
- 配置界面点击「确认」时，后端先访问 `GET /api/v1/me` 校验；成功才写入，失败返回 `valid: false`，界面显示错误。
- 代理仅用于第三方请求（Civitai / CivArchive / 图片 CDN），本程序 API 不走代理。
- 代理类型支持 HTTP 与 SOCKS5（SOCKS5 需要 `PySocks`，已列入 `requirements.txt`）。
- 代理草稿在点击「应用配置」后才写入；「测试连接」只测试草稿，不保存。
- 代理密码与 API-KEY 一样，在 API 响应中始终为掩码。

## 四、相关文件

| 文件 | 职责 |
|---|---|
| `scripts/civitai_api.py` | 站点请求、代理、AIR 解析、收藏集 tRPC、媒体 URL 规范化 |
| `scripts/civitai_download.py` | 下载任务注册表、并发调度、Range 分片、重试、进度 |
| `scripts/file_manager/download.py` | cache/download 临时文件、冲突策略、入库、元数据合并 |
| `scripts/parsers/civitai.py` | Civitai JSON 工作流解析器 |
| `scripts/web_backend/routers/civitai.py` | 收藏集/下载 API |
| `scripts/web_backend/routers/settings.py` | API-KEY / 代理设置与掩码 |
| `web/src/components/CivitaiWizard.vue` | 下载向导 |
| `web/src/components/FolderPicker.vue` | 目录选择器（MoveDialog 与向导共用） |

## 五、第三方项目

- [CivitAI-Collection-Downloader](https://github.com/madlaxcb/CivitAI-Collection-Downloader)（MIT）：收藏集枚举、tRPC devalue 解码、媒体下载 URL 处理逻辑的适配来源；许可证见 `THIRD_PARTY_LICENSES/CivitAI-Collection-Downloader/LICENSE`。
- `requests`（Apache-2.0）与 `PySocks`（BSD-3-Clause）：HTTP 客户端与 SOCKS5 支持。
- Civitai 站点 API 文档：<https://github.com/civitai/civitai-developer-docs>。
- CivArchive 非官方 API：<https://civarchive.com/api/v1>。

## 六、已知限制

- 收藏集枚举使用 Civitai 站点的 tRPC 授权接口（非公开 REST API）；站点接口变化时可能需要调整。
- 下载 NSFW 内容需要在 Civitai 账号/API-KEY 权限范围内；`image.getInfinite` 请求使用 `browsingLevel=31`（全部范围）。
- 音频依赖收藏集条目提供可下载 URL；没有 URL 的条目会被跳过。
