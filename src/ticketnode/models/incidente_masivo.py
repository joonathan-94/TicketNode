from datetime import datetime

from sqlalchemy import (
    BigInteger,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    String,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from ..extensions import db

MAX_NOTICE_LENGTH = 300


class IncidenteMasivo(db.Model):
    """El aviso de un incidente que afecta a muchos (docs/06, RN-299). Está vigente mientras no
    tenga `fecha_fin`; un mismo ticket puede declararse otra vez más adelante."""

    __tablename__ = "incidentes_masivos"
    __table_args__ = (
        Index(
            "uq_incidentes_masivos_vigente",
            "ticket_id",
            unique=True,
            postgresql_where=text("fecha_fin IS NULL"),
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    ticket_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("tickets.id", ondelete="RESTRICT"), nullable=False
    )
    # Lo que ven todos: se escribe aparte del ticket, que no todos pueden ver.
    aviso: Mapped[str] = mapped_column(String(MAX_NOTICE_LENGTH), nullable=False)
    creado_por_usuario_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("usuarios.id", ondelete="RESTRICT"), nullable=False
    )
    fecha_inicio: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    fecha_fin: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finalizado_por_usuario_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("usuarios.id", ondelete="RESTRICT"), nullable=True
    )

    ticket = relationship("Ticket")
