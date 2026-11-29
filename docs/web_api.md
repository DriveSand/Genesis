# Web 后端接口说明

FastAPI 实现，启动入口 `main.py`。接口契约以 `construction/前端API.md` 为准，本文补充实现约定与补充端点。前端构建产物位于 `web/dist`，由后端直接托管（访问 `/`）。入口 `index.html` 以 `no-store` 返回，重新构建并重启后浏览器会自动加载新的带哈希资源，无需手动强制刷新。

## 通用约定

- API 前缀：`/api/v1`；交互式文档：`/api/docs`。
- 逻辑路径：图片与目录参数均为 **/gallery 相对逻辑路径**（根为 `/`），如 `/test/a.png`；不接受 `/gallery` 前缀。
- 错误响应：`{"error": {"code": <int>, "message": "<英文描述>"}}`。
  HTTP 状态映射：`404` 不存在（40400/40410/40411）、`400` 参数非法（40000/40001/40002/40003）、`403` 只读拒绝（40301）、`409` 冲突（40901/40902/40903）、`422` 哈希/元数据失败（422xx）、`500` 服务内部错误（421xx/50xxx）。
- 分页：`max_quantity` 最小按 10 计算，上限 200（目录内容 500）；`cursor` 为后端 `current_cursor` 原样回传，不透明。
- `--read_only` 启动时，一切文件写操作返回 403。

## 端点一览

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/v1/status` | 服务状态（`read_only`、`enable_thumbnail`） |
| GET | `/api/v1/client/events` | 浏览器标签页 SSE（连接成功时下发一次资源版本） |
| GET | `/api/v1/images/models` | 图片使用的模型（checkpoint/lora/embedding/vae/upscale） |
| GET | `/api/v1/images/metadata` | 图片生成信息 |
| POST | `/api/v1/images/metadata/update` | 修改元数据（仅改数据库） |
| POST | `/api/v1/images/metadata/bulk-update` | 批量统一修改所选文件的工具与分级 |
| POST | `/api/v1/images/metadata/refresh?image_path=&mode=` | 重新解析图片元数据并写回数据库；`mode=incremental` 只补全空字段/追加模型，`overwrite` 整体覆盖（默认）；分辨率/文件大小总刷新，响应含 `has_metadata` |
| POST | `/api/v1/images/metadata/refresh-folder?folder_path=&recursive=&mode=` | 重新读取文件夹内全部图片的元数据（`recursive=true` 时含子目录），返回 `files/updated/failed` |
| GET | `/api/v1/images/model-names?kind=` | 某种模型的去重名称（编辑联想） |
| GET | `/api/v1/images/thumbnail?image_sha256=` | 缩略图（缺失时按需生成并等待） |
| POST | `/api/v1/images/thumbnail/regenerate?image_sha256=` | 重新生成单张缩略图 |
| GET | `/api/v1/images/original?image_path=` | 原图 |
| GET | `/api/v1/directories/contents` | 目录内容（游标分页；`sort_by` / `sort_order` / `folders_first` 可选，缺省取配置） |
| GET | `/api/v1/directories/scan` | 目录变更 SSE（`event: change` / `data: true`） |
| POST | `/api/v1/search/basic` | 基本搜索（`$p:` 后接引号包裹的目录模式） |
| POST | `/api/v1/search/advanced` | 高级搜索 |
| GET | `/api/v1/downloads/single` | 单文件下载 |
| POST | `/api/v1/downloads/batch` | 多文件/目录流式 ZIP（仅存储，重名追加 `(N)`） |
| POST | `/api/v1/files/delete` | 批量删除（文件夹递归删除） |
| POST | `/api/v1/files/move` | 批量跨目录移动 |
| POST | `/api/v1/files/copy` | 批量跨目录复制（文件保留元数据与模型关联） |
| POST | `/api/v1/files/rename` | 重命名 |
| POST | `/api/v1/files/folder` | 新建文件夹（`auto_rename: true` 时同名自动追加 `(N)`） |
| GET | `/api/v1/settings` | 获取配置（API-KEY / 代理密码以掩码返回） |
| POST | `/api/v1/settings/update` | 更新配置（只发送变化字段） |
| POST | `/api/v1/settings/civitai-key` | 校验并保存 Civitai API-KEY（校验失败不保存） |
| GET | `/api/v1/settings/proxy/system` | 读取系统代理配置（密码以掩码返回） |
| POST | `/api/v1/settings/proxy/test` | 测试代理草稿（不写入配置） |
| GET | `/api/v1/settings/thumbnail-cache` | 缩略图缓存占用 |
| POST | `/api/v1/settings/thumbnail-cache/clear` | 清空缩略图缓存 |
| POST | `/api/v1/settings/regenerate-thumbnails` | 全库重新生成缩略图（后台执行） |
| GET | `/api/v1/civitai/collections` | 当前 API-KEY 用户的 Civitai 收藏集 |
| GET | `/api/v1/civitai/collections/{id}/items` | 收藏集媒体分页（`cursor`、`types`） |
| POST | `/api/v1/civitai/download` | 创建收藏集下载任务（后台执行） |
| GET | `/api/v1/civitai/download/{job_id}` | 下载任务进度 |
| POST | `/api/v1/civitai/download/{job_id}/cancel` | 取消下载任务 |
| POST | `/api/v1/uploads/check-folders` | 检查目标目录下已存在的相对文件夹路径（树状上传冲突处理） |
| POST | `/api/v1/uploads/prepare` | 上传准备：秒传判定 + 分块大小 + 任务/文件 token |
| POST | `/api/v1/uploads/execute` | 分块上传（Form-Data：task_id/token/chunk_index/total_chunks/file） |

## 行为说明

- **标签页 SSE 与自动打开浏览器**：主页面建立 `/api/v1/client/events` 长连接。服务端仅在连接（首次或重连）成功时下发一次 `resource` 事件，包含 `frontend_version`（`web/dist/index.html` 内容哈希）与程序版本；连接建立后不再发送周期性数据。客户端断开后每秒重连，断开期间持续显示“与服务器连接断开”，重连成功后提示“与服务器重新连接”；发现资源版本变化时自动刷新。程序启动时最多等待 4 秒，若已有标签页重新连接则不再自动打开新标签页。
- **目录内容**：响应额外携带当前目录 `uuid`（供 SSE 使用）；`scanned_path` 表示目录物理位置可访问。
- **排序**：`sort_by` 取 `name` / `add_time` / `file_size`，`sort_order` 取 `asc` / `desc`；缺省时使用配置中的 `SortBy` / `SortOrder`。`folders_first` 可覆盖配置中的 `FoldersFirst`：为 `true` 时文件夹排在文件之前，为 `false` 时文件排在文件夹之前。文件夹按名称排序，文件按所选字段排序，同值时按名称升序。非法参数返回 400。
- **批量编辑**：`metadata/bulk-update` 请求体为 `{"targets": [{"name","path"}], "change": {"tool"?, "rating"?}}`，只修改工具与分级；逐项返回 `updated` / `failed`，单个失败不影响其余文件。
- **缩略图生成**：前端按需请求的缩略图任务优先于批量预生成（`--generate_image_cache`）任务；请求通过异步 Future 等待结果，不占用工作线程，因此大量缩略图积压时目录浏览仍可正常响应。
- **目录扫描 (SSE)**：服务端每 2 秒比对子目录数/文件数/时间戳，变化时推送 `change`；前端在 `AutoRefresh` 开启时自动订阅。程序退出时无需客户端断开：收到停止信号后事件流会主动结束（0.2 秒内响应）；若仍有长连接未结束，FastAPI 的优雅关闭最多等待 3 秒，随后强制关闭。
- **搜索**：同一条件数组内多元素取 OR，条件之间取 AND；include 为"包含"、exclusion 为"不得包含"；模型名称大小写不敏感，版本留空匹配全部版本；文件大小按字节、区间为开区间，`0` 表示该侧不设限。
- **基本搜索目录模式**：前端把 `$p:` 后连续的引号字符串解析为 `path` 数组（`$p:"/123" "*/test"` 表示组内 OR）；目录名含空格时必须写在引号内。各模式语义：
  - `/123`：仅根目录下 `123` 目录内的文件（不含子目录）；
  - `*/123`：任意层级下 `123` 目录内的文件（不含子目录，`*` 可跨层级）；
  - `/123/*`：根目录下 `123` 目录及其全部子目录内的文件；
  - `123`：未以 `/` 或 `*` 开头时保持旧的目录路径模糊匹配。
  直接调用 API 时 `path` 传入去除引号后的模式字符串即可。
- **启动对账**：程序启动后在后台比对 `/gallery` 与各在线挂载点的磁盘内容与数据库记录，补齐程序关闭期间新增的文件/目录，移除已删除的记录；已存在但大小变化的文件视为内容被替换并重新入库。
- **入库竞态**：新文件在写入完成后才计算 SHA256、探测分辨率并解析元数据；空文件不会入库，避免把 0 字节快照写成正式记录。
- **文件夹上传**：前端按"扁平 / 树状"结构选择后进入等待上传阶段（树状模式展示目录层级与各文件大小），由用户确认后开始；树状模式逐级创建目录（冲突时选择合并或新建 `(N)`），并按目标目录分组调用 `prepare/execute`。
- **分辨率**：入库时用 Pillow 独立探测图片宽高（与元数据解析无关），无生成元数据的图片也能得到分辨率；重新读取元数据时同样始终刷新分辨率与文件大小，解析不到生成参数时 `has_metadata` 为 `false`。
- **采样器 / 调度器归一**：解析结果传出前统一为对照表中的最终记录名（如 `Euler a` / `euler_ancestral` → `Euler ancestral`，`DPM++ 2M Karras` 拆为 `DPMPP 2M` + `Karras`）；表外值保留原文。
- **秒传**：`prepare` 时若同 SHA256 已有可读副本，后端直接复制并返回 `duplicate: true`（失败自动回退为真实上传）。
- **分块上传**：按 `chunk_size`（10 MiB）切片；最后一块到达后合并、校验 SHA256、移动入库；返回 `status: success | fail`（失败附 `error` 字段），`saved_path` 为 `/gallery` 相对路径。
- **配置**：键集合取自 `config_manager.DEFAULT_CONFIG`；尺寸类 64–1024、分级 0–4（`BlurLevel` 额外允许 `-1`=None）、`ShowLevel` 为 0–4 列表、`SortBy` / `SortOrder` 取固定枚举、`FoldersFirst` 为布尔值，非法值返回 400。代理与下载项的范围见 `docs/config_manager.md`。
- **机密字段掩码**：`CivitaiApiKey` 与 `ProxyPassword` 在 `GET /settings` 与 `POST /settings/update` 响应中均为「前 4 位 + `*****` + 后 4 位」（长度不足 8 时全部为 `*`）。前端把掩码原样回传视为未修改，不会覆盖配置文件。设置 API-KEY 建议使用 `POST /settings/civitai-key`：后端访问 `/api/v1/me` 校验成功后才保存。
- **代理**：仅 Civitai / CivArchive 等第三方请求使用代理；本程序 API 与媒体 CDN 之外的内部访问不走代理。`proxy/test` 接收前端草稿，依次检查代理主机 TCP 可访问性与通过代理访问 Civitai 的 HTTP 状态；系统代理通过 `urllib.request.getproxies()` 读取，密码以掩码返回。
- **Civitai 站点**：配置项 `CivitaiSiteDomain` 取 `civitai.com` / `civitai.red`，默认 `civitai.com`；前者仅官方 API 正常响应 NSFW 资源，下载 NSFW 内容建议使用 `civitai.red`。请求优先使用所选域名，连接失败时回退另一域名。
- **Civitai 收藏集**：使用 Civitai 站点 tRPC（`collection.getAllUser` / `image.getInfinite`）枚举用户收藏集；`image.getInfinite` 返回 superjson/devalue 序列化数据，由后端解码。`types` 取 `image,video,audio` 逗号列表，`ratings` 取 `0,1,2,3,4` 逗号列表（G / PG-13 / R / X / XXX），未提供时返回全部。需要已配置 API-KEY；未配置返回 400。
- **Civitai 下载**：请求体为 `{"collection_id","collection_name","target","file_policy","metadata_policy","media_types","ratings"}`；`media_types` 与 `ratings` 至少各一项。`file_policy` 取 `skip` / `overwrite` / `rename`（只按**文件名**判断冲突；相同 SHA256 不特殊处理，info 记录复用、文件照常新增），`metadata_policy` 取 `overwrite` / `keep` / `merge`（`merge` 只补全数据库中的空字段）。文件先写入 `data/cache/download`，完成后经 FileManager 移动到 `/gallery` 目标目录并写入数据库。开始时立即填满 `DownloadMaxConcurrent` 个任务；之后每完成一个任务等待 `DownloadInterval` 再启动下一个。进度接口的 `results` 只保留最近 50 条状态，`errors` / `skipped_items` 另存完整条目。入库元数据优先使用 Civitai `image.getGenerationData` 返回的远程提示词/模型，缺失字段由本地解析器补齐。只读模式下返回 403。
- **AIR 解析**：Civitai 在线工作流的 EXIF JSON 中模型以 AIR URN 表示（如 `urn:air:sdxl:checkpoint:civitai:681901@2086698`）。解析器调用 `GET /api/v1/model-versions/{versionId}` 获取模型名与版本名，失败时回退 CivArchive（`/api/v1/civitai/models/{modelId}/versions/{versionId}`），仍失败则保留 AIR 原文。结果在进程内缓存。
- **数据库空闲合并**：`DatabaseIdleCheckpointMinutes` 为 0–1440 的整数（0=关闭），写入配置文件后需重启程序才会应用到数据库后台任务。
- **模型归属**：模型按**文件**关联（file N—N checkpoint/lora/embedding/vae/upscale）。`images/models` 返回指定文件绑定的模型；`images/metadata/update` 中的模型数组只修改该文件；`images/model-names` 返回仍被文件引用的去重名称及 `file_count`。`kind` 可取 `checkpoint` / `lora` / `embedding` / `vae` / `upscale`。
- **移动 / 复制**：仅支持 `/gallery` 内；源侧操作固定作用于挂载实际位置；目标同名冲突返回 409；文件夹不得移入/复制到自身子树。复制会保留文件级元数据与模型关联；批量接口与移动一致，逐项返回结果。
