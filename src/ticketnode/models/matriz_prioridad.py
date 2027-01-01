from datetime import datetime

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Identity,
    SmallInteger,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from ..extensions import db


class CeldaPrioridad(db.Model):
    """La prioridad que se sugiere para un impacto y una urgencia (docs/06, RN-298).

    Solo se guardan las celdas que el Administrador cambió: las demás usan el valor inicial.
    """

    __tablename__ = "matriz_prioridad"
    __table_args__ = (
        UniqueConstraint("impacto", "urgencia", name="uq_matriz_prioridad_celda"),
        CheckConstraint("impacto BETWEEN 1 AND 3", name="ck_matriz_prioridad_impacto"),
        CheckConstraint("urgencia BETWEEN 1 AND 3", name="ck_matriz_prioridad_urgencia"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    impacto: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    urgencia: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    prioridad_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("prioridades.id", ondelete="RESTRICT"), nullable=False
    )
    usuario_modificacion_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("usuarios.id", ondelete="RESTRICT"), nullable=False
    )
    fecha_modificacion: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    prioridad = relationship("Prioridad")
