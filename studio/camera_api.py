"""Local composition preview from registered media; never accepts a disk path."""
from pathlib import Path
from urllib.parse import quote

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .camera import CameraTransform, resolve_auto_camera
from .camera_analysis import capabilities
from .store import Conflict, NotFound


class CameraAnalysisRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    asset_id: str | None = Field(default=None, max_length=200)
    job_id: str | None = Field(default=None, max_length=200)
    block_id: str | None = Field(default=None, max_length=200)
    expected_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    camera: CameraTransform = Field(default_factory=CameraTransform)
    width: int = Field(default=1280, ge=32, le=8192, strict=True)
    height: int = Field(default=720, ge=32, le=8192, strict=True)
    fit: str = Field(default="pad", pattern=r"^(pad|crop)$")
    duration: float = Field(default=10, gt=0, le=7200)
    scene_index: int = Field(default=0, ge=0, le=199, strict=True)
    is_video: bool = False
    previous_path: dict | None = None

    @model_validator(mode="after")
    def source(self):
        if bool(self.asset_id) == bool(self.job_id) or (self.job_id and not self.block_id) or (self.asset_id and self.block_id):
            raise ValueError("Выберите изображение медиатеки либо конкретную сцену сохранённого задания.")
        return self


def register_camera_api(app, directory, store):
    @app.get("/api/camera/capabilities")
    def camera_capabilities():
        return capabilities()

    @app.get("/api/camera/assets/{ident}")
    def camera_asset(ident: str):
        from .story_editor import _path
        asset = store.asset(ident)
        if asset["category"] != "image":
            raise ValueError("Выберите зарегистрированное изображение.")
        _path(directory, Path(directory)/"assets", {"path": asset["path"], "sha256": asset["hash"]}, verify_hash=True)
        return {key: asset[key] for key in ("id", "name", "hash", "metadata")} | {"url": f"/api/assets/{quote(ident, safe='')}/file", "category": "image"}

    @app.post("/api/camera/analyze")
    def analyze(body: CameraAnalysisRequest):
        from .story_editor import _document, _path
        if body.asset_id:
            asset = store.asset(body.asset_id)
            if asset["category"] != "image":
                raise ValueError("Для анализа композиции выберите изображение.")
            reference = {"path": asset["path"], "sha256": asset["hash"]}
            root = Path(directory) / "assets"
        else:
            _, root, document = _document(directory, store, body.job_id)
            scene = next((item for item in document.get("scenes", []) if (item.get("block_id") or item.get("id")) == body.block_id), None)
            if scene is None or not scene.get("image"):
                raise NotFound("Изображение выбранного блока ещё не готово.")
            reference = scene["image"]
        if reference["sha256"] != body.expected_sha256:
            raise Conflict("Изображение изменилось; обновите выбранную сцену перед анализом.")
        source = _path(directory, root, reference, verify_hash=True)
        selected, report = resolve_auto_camera(body.camera, source=source, data_dir=directory, width=body.width,
                                               height=body.height, fit=body.fit, duration=body.duration,
                                               scene_index=body.scene_index, previous_path=body.previous_path, is_video=body.is_video)
        return {"source_sha256": reference["sha256"], "resolved_camera": selected.model_dump(), **report}
