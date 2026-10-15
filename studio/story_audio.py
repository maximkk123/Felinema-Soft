"""Explicit Story commentary and local music mixing, independent of generation."""
from __future__ import annotations

import hashlib
from pathlib import Path
from pydantic import BaseModel, ConfigDict, Field, model_validator


class StoryCommentary(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    id: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]{0,79}$")
    after_block_id: str = Field(min_length=1, max_length=80)
    text: str = Field(min_length=1, max_length=10000)
    heading: str = Field(default="", max_length=200)


class StoryAudioConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    music_asset_id: str | None = Field(default=None, min_length=1, max_length=200)
    music_volume: float = Field(default=.18, ge=0, le=1)
    ducking: bool = True
    commentary: list[StoryCommentary] = Field(default_factory=list, max_length=100)

    @model_validator(mode="after")
    def unique_comments(self):
        if len({item.id for item in self.commentary}) != len(self.commentary):
            raise ValueError("Идентификаторы авторских комментариев должны быть уникальными.")
        if any(not item.text.strip() for item in self.commentary):
            raise ValueError("Авторский комментарий не может быть пустым.")
        return self


def digest(path: Path) -> str:
    value = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024*1024), b""): value.update(chunk)
    return value.hexdigest()


def resolve_story_music(settings: StoryAudioConfig, ctx) -> dict | None:
    """Decode the chosen imported source before any generation is authorized."""
    if not settings.music_asset_id:
        return None
    from .media import probe
    from .runtime import ffmpeg
    asset = ctx.asset(settings.music_asset_id)
    if not asset or asset.get("category") not in {"audio", "video"}:
        raise ValueError("Выберите импортированный аудиофайл для музыки Story.")
    path = Path(asset["path"])
    if not path.is_file(): raise ValueError("Файл музыки Story отсутствует.")
    sha = digest(path)
    if asset.get("hash") and asset["hash"] != sha:
        raise ValueError("Музыка Story изменилась; импортируйте новую версию.")
    metadata = probe(path)
    if not metadata.get("has_audio") or metadata.get("duration", 0) <= 0:
        raise ValueError("В музыкальном материале отсутствует непустой звук.")
    ctx.run([ffmpeg(), "-nostdin", "-v", "error", "-xerror", "-i", str(path), "-map", "0:a:0", "-f", "null", "-"], timeout=7200)
    return {"asset_id":settings.music_asset_id, "path":str(path), "sha256":sha, "metadata":metadata}


def mix_story_music(settings: StoryAudioConfig, source: dict, narration: Path, output: Path,
                    duration: float, ctx, *, within_hook=None) -> dict:
    """Mix from original PCM, preserving speech and the established timeline."""
    from .runtime import ffmpeg
    command = [ffmpeg(), "-nostdin", "-v", "error", "-y", "-filter_complex_threads", "1", "-i", str(narration),
               "-stream_loop", "-1", "-i", source["path"], "-i", str(narration)]
    filters = ["[0:a]aresample=48000,asetpts=N/SR/TB,pan=stereo|c0=c0|c1=c0[base]"]
    speech = "base"
    if within_hook:
        command += ["-i", str(within_hook["path"])]
        filters += [f"[base]volume={within_hook['source_volume']}:enable='between(t,0,{within_hook['duration']})'[duckedvoice]",
                    "[3:a]aresample=48000,asetpts=N/SR/TB,pan=stereo|c0=c0|c1=c0[hook]",
                    "[duckedvoice][hook]amix=inputs=2:duration=first:normalize=0[spoken]"]
        speech = "spoken"
    filters += [f"[1:a]aresample=48000,asetpts=N/SR/TB,aformat=channel_layouts=stereo,volume={settings.music_volume},"
                f"atrim=duration={duration},afade=t=in:d=0.08,afade=t=out:st={max(0,duration-.15)}:d=0.15[music]"]
    if settings.ducking:
        # Independent PCM reader avoids an asplit/amix EOF scheduling race
        # that can silence the music before the final source samples.
        # sidechaincompress can stop its main input as soon as the key reports
        # EOF, even while another demuxer still has music packets pending.
        # Keep the key alive with silence; the finite music trim and first
        # (full narration) amix input determine the output endpoint instead.
        filters += ["[2:a]aresample=48000,asetpts=N/SR/TB,pan=stereo|c0=c0|c1=c0,apad[key]",
                    "[music][key]sidechaincompress=threshold=.025:ratio=10:attack=10:release=350[bed]",
                    f"[{speech}][bed]amix=inputs=2:duration=first:normalize=0[mixed]"]
    else:
        filters += [f"[{speech}][music]amix=inputs=2:duration=first:normalize=0[mixed]"]
    # No trim on narration. Its original PCM remains a separate source artifact.
    command += ["-filter_complex", ";".join(filters), "-map", "[mixed]", "-c:a", "pcm_f32le", "-ar", "48000", str(output)]
    ctx.run(command, timeout=7200)
    return {"music":source, "gain":settings.music_volume, "ducking":settings.ducking,
            "narration_source":str(narration), "narration_sha256":digest(narration), "mixed_pcm":str(output),
            "mixed_sha256":digest(output), "duration_seconds":duration, "music_loops_locally":True,
            "new_paid_calls":0, "speech_not_trimmed":True, "human_intelligibility_review":False}
