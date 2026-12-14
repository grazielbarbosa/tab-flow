import enum
from datetime import datetime

from sqlalchemy import DateTime, Enum, Float, Integer, JSON, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class TrackStatus(str, enum.Enum):
    PENDING = "PENDING"
    DOWNLOADING = "DOWNLOADING"
    SEPARATING = "SEPARATING"
    TRANSCRIBING = "TRANSCRIBING"
    UPLOADING = "UPLOADING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"


class Track(Base):
    __tablename__ = "tracks"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    youtube_url: Mapped[str | None] = mapped_column(String, unique=True, index=True, nullable=True)
    video_id: Mapped[str | None] = mapped_column(String, nullable=True, index=True)
    cifra_url: Mapped[str | None] = mapped_column(String, unique=True, index=True, nullable=True)
    # Cifra colada manualmente (alternativa sem scraping, #27). O hash
    # (texto normalizado + tom original + tom de execução) deduplica
    # reenvios idênticos sem quebrar a unicidade de cifra_url/youtube_url:
    # NULLs não colidem no índice único do SQLite.
    cifra_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    cifra_text_hash: Mapped[str | None] = mapped_column(
        String(64), unique=True, index=True, nullable=True
    )
    artist: Mapped[str | None] = mapped_column(String, nullable=True)
    title: Mapped[str | None] = mapped_column(String, nullable=True)
    musical_key: Mapped[str | None] = mapped_column(String, nullable=True)
    execution_key: Mapped[str | None] = mapped_column(String, nullable=True)
    capo: Mapped[int | None] = mapped_column(Integer, nullable=True)
    celery_task_id: Mapped[str | None] = mapped_column(String, nullable=True, index=True)
    cifra_sections: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    upload_state: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    # Análises do pipeline de áudio (#19 harmonia, #24 qualidade).
    # Tablatura ASCII do pipeline: persistida para PDF, republicação e
    # regeneração do Doc saírem com [Tablatura] sem reprocessar o áudio.
    tabs_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    harmony_report: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    quality_report: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    # Marcações automáticas de solo (#8) detectadas pelo stem vocal:
    # persistidas para republicação/regeneração/PDF manterem o [Solo]
    # sem reprocessar o áudio. As manuais vivem em
    # cifra_sections["solo_markers"] e vencem em conflito de posição.
    solo_markers: Mapped[list | None] = mapped_column(JSON, nullable=True)
    status: Mapped[TrackStatus] = mapped_column(
        Enum(TrackStatus),
        default=TrackStatus.PENDING,
        nullable=False,
    )
    bpm: Mapped[float | None] = mapped_column(Float, nullable=True)
    chords_data: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    current_attempt: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    error_message: Mapped[str | None] = mapped_column(String, nullable=True)
    google_doc_url: Mapped[str | None] = mapped_column(String, nullable=True)
    google_drive_mxl_url: Mapped[str | None] = mapped_column(String, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime,
        server_default=func.now(),
        onupdate=func.now(),
    )
