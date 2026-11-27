"""Web 后端请求体模型 (Pydantic v2) 。"""
from typing import Any, Literal

from pydantic import BaseModel, Field

EntryType = Literal["folder", "file"]


# ---------------------------------------------------------------------- #
# 文件操作
# ---------------------------------------------------------------------- #

class DeleteItem(BaseModel):
    type: EntryType
    name: str
    path: str = "/"


class DeleteRequest(BaseModel):
    content: list[DeleteItem] = Field(min_length=1)


class MoveItem(BaseModel):
    type: EntryType
    name: str
    source_path: str
    target_path: str
    destination: Literal["mount", "local"] | None = None


class MoveRequest(BaseModel):
    content: list[MoveItem] = Field(min_length=1)


class RenameRequest(BaseModel):
    type: EntryType
    name: str
    path: str = "/"
    new_name: str


class CreateFolderRequest(BaseModel):
    path: str = "/"
    name: str
    destination: Literal["mount", "local"] | None = None
    auto_rename: bool = False  # 同名时自动追加 " (N)" 并返回实际名称


# ---------------------------------------------------------------------- #
# 搜索
# ---------------------------------------------------------------------- #

class IncludeExclude(BaseModel):
    include: list[str] = []
    exclusion: list[str] = []


class RangeRule(BaseModel):
    bigger_than: int = 0
    smaller_than: int = 0


class TimeRule(BaseModel):
    after: int = 0
    before: int = 0


class ModelRule(BaseModel):
    name: str
    ver: str = ""


class BasicSearchRequest(BaseModel):
    content: list[str] = []
    path: list[str] = []
    max_quantity: int = 50
    cursor: str | None = None


class AdvancedSearchRequest(BaseModel):
    path: IncludeExclude = IncludeExclude()
    file_name: IncludeExclude = IncludeExclude()
    file_type: list[str] = []
    file_size: list[RangeRule] = []
    width: list[RangeRule] = []
    height: list[RangeRule] = []
    sha256: list[str] = []
    prompt: IncludeExclude = IncludeExclude()
    neg_prompt: IncludeExclude = IncludeExclude()
    ckpt: list[ModelRule] = []
    lora: list[ModelRule] = []
    embed: list[ModelRule] = []
    tool: list[str] = []
    seed: list[int] = []
    sampler: list[str] = []
    scheduler: list[str] = []
    add_time: list[TimeRule] = []
    rating: list[int] = []
    note: list[str] = []
    max_quantity: int = 50
    cursor: str | None = None


# ---------------------------------------------------------------------- #
# 元数据修改
# ---------------------------------------------------------------------- #

class TargetRef(BaseModel):
    name: str
    path: str = "/"


class ModelEntry(BaseModel):
    model_name: str
    version: str = ""
    model_url: str | None = None
    weight: float | None = None
    type: int = 0


class MetadataChange(BaseModel):
    positive_prompt: str | None = None
    negative_prompt: str | None = None
    tool: str | None = None
    seed: int | None = None
    steps: int | None = None
    cfg: float | None = None
    sampler: str | None = None
    scheduler: str | None = None
    rating: int | None = None
    note: str | None = None
    checkpoint: list[ModelEntry] | None = None
    lora: list[ModelEntry] | None = None
    embedding: list[ModelEntry] | None = None
    vae: list[ModelEntry] | None = None
    upscale: list[ModelEntry] | None = None


class MetadataUpdateRequest(BaseModel):
    target: TargetRef
    change: MetadataChange


class BulkMetadataChange(BaseModel):
    """批量编辑只开放工具与分级两个字段。"""
    tool: str | None = None
    rating: int | None = None


class BulkMetadataUpdateRequest(BaseModel):
    targets: list[TargetRef] = Field(min_length=1)
    change: BulkMetadataChange


# ---------------------------------------------------------------------- #
# 上传
# ---------------------------------------------------------------------- #

class UploadFileItem(BaseModel):
    name: str
    mime: str = ""
    sha256: str
    size: int = 0


class PrepareUploadRequest(BaseModel):
    target: str = "/"
    files: list[UploadFileItem] = Field(min_length=1)
    destination: Literal["mount", "local"] | None = None


class FolderCheckRequest(BaseModel):
    target: str = "/"
    paths: list[str] = []


# ---------------------------------------------------------------------- #
# 配置
# ---------------------------------------------------------------------- #

class SettingsUpdateRequest(BaseModel):
    change: dict[str, Any] = Field(min_length=1)


class CivitaiApiKeyRequest(BaseModel):
    api_key: str = ""


class ProxyTestRequest(BaseModel):
    ProxyEnabled: bool = True
    ProxyType: str = "http"
    ProxyHost: str = ""
    ProxyPort: int = 0
    ProxyUsername: str = ""
    ProxyPassword: str = ""


# ---------------------------------------------------------------------- #
# 下载
# ---------------------------------------------------------------------- #

class DownloadFolder(BaseModel):
    name: str
    path: str = "/"


class DownloadFile(BaseModel):
    name: str
    path: str = "/"


class DownloadBatchRequest(BaseModel):
    folders: list[DownloadFolder] = []
    files: list[DownloadFile] = []


# ---------------------------------------------------------------------- #
# Civitai 收藏集下载
# ---------------------------------------------------------------------- #

class CivitaiDownloadRequest(BaseModel):
    collection_id: int = Field(ge=1)
    collection_name: str = ""
    target: str = "/"
    file_policy: Literal["skip", "overwrite", "rename"] = "skip"
    metadata_policy: Literal["overwrite", "keep", "merge"] = "merge"
    media_types: list[Literal["image", "video", "audio"]] = Field(
        default_factory=lambda: ["image", "video", "audio"], min_length=1)
    ratings: list[Literal[0, 1, 2, 3, 4]] = Field(
        default_factory=lambda: [0, 1, 2, 3, 4], min_length=1)
