"""Repertório/setlist do culto (issue #17).

Um ``Setlist`` agrupa músicas (``Track``) já processadas, na ordem de
execução, cada uma podendo ter tom de execução e capotraste próprios —
a mesma música pode entrar em cultos diferentes em tons diferentes sem
duplicar o processamento.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import TYPE_CHECKING

from sqlalchemy import Date, DateTime, ForeignKey, Integer, String, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base

if TYPE_CHECKING:
    from app.models.track import Track


class Setlist(Base):
    __tablename__ = "setlists"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String, nullable=False)
    event_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime,
        server_default=func.now(),
        onupdate=func.now(),
    )

    items: Mapped[list["SetlistItem"]] = relationship(
        back_populates="setlist",
        cascade="all, delete-orphan",
        order_by="SetlistItem.position",
    )


class SetlistItem(Base):
    __tablename__ = "setlist_items"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    setlist_id: Mapped[int] = mapped_column(
        ForeignKey("setlists.id", ondelete="CASCADE"), nullable=False, index=True
    )
    track_id: Mapped[int] = mapped_column(
        ForeignKey("tracks.id"), nullable=False, index=True
    )
    # Posição 0-based na ordem do culto; a API mantém a sequência contígua.
    position: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    # Tom em que a música será executada neste culto (ex.: "Eb", "F#m").
    # None = tom original da cifra.
    execution_key: Mapped[str | None] = mapped_column(String, nullable=True)
    # Casa do capotraste; com capo, os acordes do documento saem nas formas
    # tocadas (tom de execução menos o capo). None/0 = sem capotraste.
    capo: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

    setlist: Mapped[Setlist] = relationship(back_populates="items")
    track: Mapped["Track"] = relationship()
