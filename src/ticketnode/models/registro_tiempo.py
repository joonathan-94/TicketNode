from datetime import date, datetime

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    Integer,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from ..extensions import db

MAX_ENTRY_MINUTES = 24 * 60
MAX_TIME_NOTE_LENGTH = 200


def _key(table: str, *, nullable: bool = False):
    return mapped_column(
        BigInteger, ForeignKey(f"{table}.id", ondelete="RESTRICT"), nullable=nullable
    )


class RegistroTiempo(db.Model):
    """Tiempo dedicado a un ticket (docs/06, RN-292). De solo añadir: corregir o anular es
    otro registro que reemplaza al anterior (anular, con cero minutos)."""

    __tablename__ = "registros_tiempo"
    __table_args__ = (
        CheckConstraint(
            f"minutos BETWEEN 0 AND {MAX_ENTRY_MINUTES}", name="ck_registros_tiempo_minutos"
        ),
        CheckConstraint(
            "minutos > 0 OR reemplaza_id IS NOT NULL", name="ck_registros_tiempo_anulacion"
        ),
        UniqueConstraint("reemplaza_id", name="uq_registros_tiempo_reemplaza"),
        Index("ix_registros_tiempo_ticket_id", "ticket_id"),
        Index("ix_registros_tiempo_usuario_fecha", "usuario_id", "fecha"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    ticket_id: Mapped[int] = _key("tickets")
    # De quién es el tiempo; quien escribió este registro puede ser otra persona.
    usuario_id: Mapped[int] = _key("usuarios")
    registrado_por_usuario_id: Mapped[int] = _key("usuarios")
    minutos: Mapped[int] = mapped_column(Integer, nullable=False)
    fecha: Mapped[date] = mapped_column(Date, nullable=False)
    nota: Mapped[str | None] = mapped_column(String(MAX_TIME_NOTE_LENGTH), nullable=True)
    reemplaza_id: Mapped[int | None] = _key("registros_tiempo", nullable=True)
    fecha_registro: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    usuario = relationship("User", foreign_keys=[usuario_id])
    reemplaza = relationship("RegistroTiempo", remote_side=[id])
