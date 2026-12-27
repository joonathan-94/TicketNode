from datetime import date, datetime

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Identity,
    SmallInteger,
    String,
    UniqueConstraint,
    event,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from ..extensions import db

MAX_BASELINES = 20
MAX_BASELINE_NOTE_LENGTH = 200


class LineaBase(db.Model):
    """Una foto de las fechas planificadas de un proyecto (docs/06, RN-207; docs/09, 13 ter.7).

    De solo añadir: una foto que se pudiera cambiar no serviría para comparar.
    """

    __tablename__ = "lineas_base"
    __table_args__ = (
        UniqueConstraint("proyecto_id", "numero", name="uq_lineas_base_proyecto_numero"),
        # Para que las fechas de cada tarea sean de una línea base de su mismo proyecto.
        UniqueConstraint("proyecto_id", "id", name="uq_lineas_base_proyecto_id"),
        CheckConstraint(f"numero BETWEEN 1 AND {MAX_BASELINES}", name="ck_lineas_base_numero"),
        CheckConstraint("nota ~ '\\S'", name="ck_lineas_base_nota_no_vacia"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    proyecto_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("proyectos.id", ondelete="RESTRICT"), nullable=False
    )
    numero: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    nota: Mapped[str | None] = mapped_column(String(MAX_BASELINE_NOTE_LENGTH), nullable=True)
    # Las previstas del proyecto en ese momento.
    fecha_inicio: Mapped[date | None] = mapped_column(Date, nullable=True)
    fecha_fin: Mapped[date | None] = mapped_column(Date, nullable=True)
    fecha_hora: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    usuario_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("usuarios.id", ondelete="RESTRICT"), nullable=False
    )

    usuario = relationship("User")

    @property
    def nombre(self) -> str:
        return f"Línea base {self.numero}"


class LineaBaseTarea(db.Model):
    """Las fechas de una tarea en una línea base. Una que todavía no tenía fechas también está: así
    se distingue de las que se crearon después."""

    __tablename__ = "lineas_base_tareas"
    __table_args__ = (
        ForeignKeyConstraint(
            ["proyecto_id", "linea_base_id"],
            ["lineas_base.proyecto_id", "lineas_base.id"],
            name="fk_lineas_base_tareas_linea_base",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["proyecto_id", "tarea_id"],
            ["tareas.proyecto_id", "tareas.id"],
            name="fk_lineas_base_tareas_tarea",
            ondelete="RESTRICT",
        ),
    )

    linea_base_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    tarea_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    proyecto_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    fecha_inicio: Mapped[date | None] = mapped_column(Date, nullable=True)
    fecha_fin: Mapped[date | None] = mapped_column(Date, nullable=True)


class BaselineImmutableError(Exception):
    """Se intentó modificar o eliminar una línea base."""


@event.listens_for(LineaBase, "before_update")
@event.listens_for(LineaBase, "before_delete")
@event.listens_for(LineaBaseTarea, "before_update")
@event.listens_for(LineaBaseTarea, "before_delete")
def _reject_baseline_changes(mapper, connection, target):
    raise BaselineImmutableError("Las líneas base no pueden modificarse ni eliminarse.")
