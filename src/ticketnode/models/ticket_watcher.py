from sqlalchemy import BigInteger, ForeignKey
from sqlalchemy.orm import Mapped, mapped_column

from ..extensions import db


class TicketObservador(db.Model):
    """Quién sigue un ticket sin estar asignado (docs/06, RN-289): una preferencia de cada
    persona, sin historia."""

    __tablename__ = "tickets_observadores"

    ticket_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("tickets.id", ondelete="RESTRICT"), primary_key=True
    )
    usuario_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("usuarios.id", ondelete="RESTRICT"), primary_key=True, index=True
    )
