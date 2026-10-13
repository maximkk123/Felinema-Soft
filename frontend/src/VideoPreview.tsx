import { useEffect, useRef, useState } from "react";
import { Pause, Play, Volume2, VolumeX, Maximize2 } from "lucide-react";
import { duration } from "./api";
import { Empty } from "./StudioIdentity";
export function VideoPreview({
  src,
  mediaId,
  label = "Исходник",
  poster,
  image = false,
}: {
  src?: string;
  mediaId?: string;
  label?: string;
  poster?: string;
  image?: boolean;
}) {
  const video = useRef<HTMLVideoElement>(null);
  const [position, setPosition] = useState(0);
  const [total, setTotal] = useState(0);
  const [playing, setPlaying] = useState(false);
  const [muted, setMuted] = useState(false);
  const [error, setError] = useState("");
  const last = useRef(0);
  useEffect(() => {
    setPosition(0);
    setTotal(0);
    setPlaying(false);
    setError("");
  }, [src, mediaId]);
  const seek = (value: number) => {
    if (video.current && Number.isFinite(value)) {
      video.current.currentTime = Math.max(0, Math.min(total, value));
      setPosition(video.current.currentTime);
    }
  };
  const toggle = () => {
    const element = video.current;
    if (!element) return;
    if (element.paused)
      element
        .play()
        .catch(() =>
          setError(
            "Не удалось воспроизвести видео. Скачайте MP4 и откройте в системном плеере.",
          ),
        );
    else element.pause();
  };
  return (
    <div className="video-preview">
      <div className="monitor-label">
        <span className="record-dot" />
        {label}
        <span className="monitor-extra">МОНИТОР</span>
      </div>
      <div className="video-stage">
        {!src ? (
          <Empty title="Здесь начинается ваша история" state="welcome">
            Добавьте материал или создайте видео. Здесь появится настоящий
            предпросмотр.
          </Empty>
        ) : image ? (
          <img src={src} alt="Выбранное изображение" />
        ) : (
          <video
            key={`${mediaId}:${src}`}
            ref={video}
            src={src}
            poster={poster}
            playsInline
            preload="metadata"
            onLoadedMetadata={() => setTotal(video.current?.duration || 0)}
            onDurationChange={() => {
              const value = video.current?.duration;
              if (value && Number.isFinite(value)) setTotal(value);
            }}
            onTimeUpdate={() => {
              const now = performance.now();
              if (now - last.current > 95) {
                setPosition(video.current?.currentTime || 0);
                last.current = now;
              }
            }}
            onPlay={() => setPlaying(true)}
            onPause={() => setPlaying(false)}
            onEnded={() => {
              setPlaying(false);
              setPosition(total);
            }}
            onError={() =>
              setError(
                "Этот файл не воспроизводится во встроенном мониторе. Результат можно скачать.",
              )
            }
            onClick={toggle}
          />
        )}
      </div>
      {error && (
        <p role="alert" className="notice error">
          {error}
        </p>
      )}
      <div className="player-controls">
        <button
          className="icon-button"
          onClick={toggle}
          disabled={!src || image}
          aria-label={playing ? "Пауза" : "Воспроизвести"}
        >
          {playing ? <Pause size={17} /> : <Play size={17} />}
        </button>
        <span className="timecode">{duration(position)}</span>
        <input
          aria-label="Позиция видео"
          type="range"
          min="0"
          max={total || 0}
          step="0.1"
          value={position}
          disabled={!src || image || !total}
          onChange={(e) => seek(Number(e.target.value))}
          onKeyDown={(e) => {
            const amount: Record<string, number> = {
              ArrowLeft: -1,
              ArrowRight: 1,
              PageDown: -10,
              PageUp: 10,
            };
            if (e.key in amount) {
              e.preventDefault();
              seek(position + amount[e.key]);
            } else if (e.key === "Home" || e.key === "End") {
              e.preventDefault();
              seek(e.key === "Home" ? 0 : total);
            } else if (e.code === "Space") {
              e.preventDefault();
              toggle();
            }
          }}
        />
        <span className="timecode">{duration(total)}</span>
        <button
          className="icon-button"
          aria-label={muted ? "Включить звук" : "Выключить звук"}
          aria-pressed={muted}
          disabled={!src || image}
          onClick={() => {
            if (video.current) {
              video.current.muted = !muted;
              setMuted(!muted);
            }
          }}
        >
          {muted ? <VolumeX size={17} /> : <Volume2 size={17} />}
        </button>
        <button
          className="icon-button"
          aria-label="Полный экран"
          disabled={!src || image}
          onClick={() => video.current?.requestFullscreen?.()}
        >
          <Maximize2 size={15} />
        </button>
      </div>
    </div>
  );
}
