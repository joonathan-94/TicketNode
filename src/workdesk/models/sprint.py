from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Identity,
    Index,
    Integer,
    Numeric,
    String,
    UniqueConstraint,
    false,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from ..extensions import db
from ._modification import ModificationMixin

MAX_SPRINT_NAME_LENGTH = 60
MAX_SPRINT_GOAL_LENGTH = 500
MAX_SPRINT_DAYS = 60
MAX_CAPACITY = Decimal("999999.99")


class SprintState(StrEnum):
    PLANIFICADO = "PLANIFICADO"
    ACTIVO = "ACTIVO"
    CERRADO = "CERRADO"
    # Se creó y nunca empezó. No se borra: las tareas pueden haber pasado por él.
    DESCARTADO = "DESCARTADO"


SPRINT_STATE_LABELS = {
    SprintState.PLANIFICADO: "Planificado",
    SprintState.ACTIVO: "Activo",
    SprintState.CERRADO: "Cerrado",
    SprintState.DESCARTADO: "Descartado",
}
SPRINT_STATE_TONES = {
    SprintState.PLANIFICADO: "slate",
    SprintState.ACTIVO: "blue",
    SprintState.CERRADO: "green",
    SprintState.DESCARTADO: "gray",
}
# Los que admiten tareas.
OPEN_SPRINT_STATES = (SprintState.ACTIVO, SprintState.PLANIFICADO)


class Sprint(ModificationMixin, db.Model):
    """Un período corto de trabajo de un proyecto Scrum (docs/06, RN-211; docs/09, 13 ter.12).

    Hay uno solo activo por proyecto, y lo garantiza la base de datos. `comprometido` y
    `completado` son la suma de las estimaciones al iniciarlo y al cerrarlo: se guardan porque una
    estimación puede cambiar después y lo que pasó no.
    """

    __tablename__ = "sprints"
    __table_args__ = (
        UniqueConstraint("proyecto_id", "numero", name="uq_sprints_proyecto_numero"),
        # Para que otras tablas puedan exigir «un sprint de este proyecto».
        UniqueConstraint("proyecto_id", "id", name="uq_sprints_proyecto_id_id"),
        Index(
            "uq_sprints_activo",
            "proyecto_id",
            unique=True,
            postgresql_where=text("estado = 'ACTIVO'"),
        ),
        CheckConstraint(
            f"estado IN ({', '.join(repr(state.value) for state in SprintState)})",
            name="ck_sprints_estado",
        ),
        CheckConstraint("numero >= 1", name="ck_sprints_numero"),
        CheckConstraint("nombre ~ '\\S'", name="ck_sprints_nombre_no_vacio"),
        CheckConstraint("objetivo ~ '\\S'", name="ck_sprints_objetivo_no_vacio"),
        CheckConstraint("capacidad > 0", name="ck_sprints_capacidad"),
        CheckConstraint(
            f"fecha_fin BETWEEN fecha_inicio AND fecha_inicio + {MAX_SPRINT_DAYS - 1}",
            name="ck_sprints_fechas",
        ),
        CheckConstraint("version >= 1", name="ck_sprints_version_gte_1"),
        # Uno que empezó tiene sus fechas y quién y cuándo lo inició; uno que terminó, además,
        # quién y cuándo.
        CheckConstraint(
            "CASE WHEN estado IN ('ACTIVO', 'CERRADO') "
            "THEN num_nulls(fecha_inicio, fecha_fin, fecha_iniciado, iniciado_por_usuario_id, "
            "comprometido) = 0 "
            "ELSE num_nonnulls(fecha_iniciado, iniciado_por_usuario_id, comprometido) = 0 END",
            name="ck_sprints_iniciado",
        ),
        CheckConstraint(
            "CASE WHEN estado IN ('CERRADO', 'DESCARTADO') "
            "THEN num_nulls(fecha_terminado, terminado_por_usuario_id) = 0 "
            "ELSE num_nonnulls(fecha_terminado, terminado_por_usuario_id) = 0 END",
            name="ck_sprints_terminado",
        ),
        CheckConstraint(
            "(estado = 'CERRADO') = (completado IS NOT NULL)", name="ck_sprints_completado"
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    proyecto_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("proyectos.id", ondelete="RESTRICT"), nullable=False
    )
    # Dentro del proyecto, sin reutilizar: es el de su dirección.
    numero: Mapped[int] = mapped_column(Integer, nullable=False)
    nombre: Mapped[str] = mapped_column(String(MAX_SPRINT_NAME_LENGTH), nullable=False)
    objetivo: Mapped[str | None] = mapped_column(String(MAX_SPRINT_GOAL_LENGTH), nullable=True)
    fecha_inicio: Mapped[date | None] = mapped_column(Date, nullable=True)
    fecha_fin: Mapped[date | None] = mapped_column(Date, nullable=True)
    # Cuánto trabajo cabe, en la unidad del proyecto (`Proyecto.unidad_estimacion`).
    capacidad: Mapped[Decimal | None] = mapped_column(Numeric(8, 2), nullable=True)
    estado: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default=SprintState.PLANIFICADO.value,
        server_default=SprintState.PLANIFICADO.value,
    )

    fecha_iniciado: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    iniciado_por_usuario_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("usuarios.id", ondelete="RESTRICT"), nullable=True
    )
    # Cuándo se cerró o se descartó.
    fecha_terminado: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    terminado_por_usuario_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("usuarios.id", ondelete="RESTRICT"), nullable=True
    )
    comprometido: Mapped[Decimal | None] = mapped_column(Numeric(10, 2), nullable=True)
    completado: Mapped[Decimal | None] = mapped_column(Numeric(10, 2), nullable=True)

    fecha_creacion: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    usuario_creacion_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("usuarios.id", ondelete="RESTRICT"), nullable=False
    )
    fecha_modificacion: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    usuario_modificacion_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("usuarios.id", ondelete="RESTRICT"), nullable=True
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")

    proyecto = relationship("Proyecto")

    @property
    def estado_nombre(self) -> str:
        return SPRINT_STATE_LABELS[SprintState(self.estado)]

    @property
    def tono(self) -> str:
        return SPRINT_STATE_TONES[SprintState(self.estado)]

    @property
    def planificado(self) -> bool:
        return self.estado == SprintState.PLANIFICADO

    @property
    def activo(self) -> bool:
        return self.estado == SprintState.ACTIVO

    @property
    def abierto(self) -> bool:
        return self.estado in OPEN_SPRINT_STATES


_CURRENT = text("fecha_fin IS NULL")


class TareaSprint(db.Model):
    """El paso de una tarea por un sprint, desde cuándo hasta cuándo (RN-212).

    La fila vigente es «el sprint de la tarea», una sola por tarea. Se cierra cuando la tarea sale
    del sprint; una que se terminó en él la conserva para siempre, así que un sprint cerrado sabe
    qué se hizo. `pendiente` marca las que salieron porque el sprint se cerró sin terminarlas.
    """

    __tablename__ = "tareas_sprints"
    __table_args__ = (
        ForeignKeyConstraint(
            ["proyecto_id", "tarea_id"],
            ["tareas.proyecto_id", "tareas.id"],
            name="fk_tareas_sprints_tarea",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["proyecto_id", "sprint_id"],
            ["sprints.proyecto_id", "sprints.id"],
            name="fk_tareas_sprints_sprint",
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "fecha_fin IS NULL OR fecha_fin >= fecha_inicio",
            name="ck_tareas_sprints_fin_posterior",
        ),
        CheckConstraint(
            "(fecha_fin IS NULL) = (quitada_por_usuario_id IS NULL)",
            name="ck_tareas_sprints_fin_con_autor",
        ),
        CheckConstraint(
            "fecha_fin IS NOT NULL OR NOT pendiente", name="ck_tareas_sprints_pendiente"
        ),
        Index("uq_tareas_sprints_vigente", "tarea_id", unique=True, postgresql_where=_CURRENT),
        Index("ix_tareas_sprints_sprint_id", "sprint_id", "tarea_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    proyecto_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("proyectos.id", ondelete="RESTRICT"), nullable=False
    )
    sprint_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    tarea_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    fecha_inicio: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    fecha_fin: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    pendiente: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=false()
    )
    agregada_por_usuario_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("usuarios.id", ondelete="RESTRICT"), nullable=False
    )
    quitada_por_usuario_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("usuarios.id", ondelete="RESTRICT"), nullable=True
    )
