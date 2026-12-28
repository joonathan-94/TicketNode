from datetime import date, datetime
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
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
    true,
)
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Mapped, mapped_column, relationship

from ..extensions import db
from ._modification import ModificationMixin
from .tarea import MAX_TASK_TITLE_LENGTH

MAX_REPEAT_EVERY = 12
MAX_REPEAT_WORKDAYS = 60


class Frequency(StrEnum):
    DIARIA = "DIARIA"
    SEMANAL = "SEMANAL"
    MENSUAL = "MENSUAL"


FREQUENCY_LABELS = {
    Frequency.DIARIA: "Cada día laboral",
    Frequency.SEMANAL: "Por semanas",
    Frequency.MENSUAL: "Por meses",
}


class TareaRecurrente(ModificationMixin, db.Model):
    """Una tarea que se repite: el planificador la crea en cada fecha (docs/06, RN-255 a RN-257;
    docs/09, 13 ter.19)."""

    __tablename__ = "tareas_recurrentes"
    __table_args__ = (
        CheckConstraint("titulo ~ '\\S'", name="ck_tareas_recurrentes_titulo_no_vacio"),
        CheckConstraint(
            "frecuencia IN (" + ", ".join(f"'{code.value}'" for code in Frequency) + ")",
            name="ck_tareas_recurrentes_frecuencia",
        ),
        CheckConstraint(
            f"cada BETWEEN 1 AND {MAX_REPEAT_EVERY} AND (frecuencia <> 'DIARIA' OR cada = 1)",
            name="ck_tareas_recurrentes_cada",
        ),
        # Los días de la semana van del 1, el lunes, al 7.
        CheckConstraint(
            "(frecuencia = 'SEMANAL') = (dias_semana IS NOT NULL) "
            "AND cardinality(dias_semana) >= 1 AND dias_semana <@ ARRAY[1,2,3,4,5,6,7]::smallint[]",
            name="ck_tareas_recurrentes_dias_semana",
        ),
        CheckConstraint(
            "(frecuencia = 'MENSUAL') = (dia_mes IS NOT NULL) AND dia_mes BETWEEN 1 AND 31",
            name="ck_tareas_recurrentes_dia_mes",
        ),
        CheckConstraint(
            f"plazo BETWEEN 0 AND {MAX_REPEAT_WORKDAYS}", name="ck_tareas_recurrentes_plazo"
        ),
        CheckConstraint(
            "fecha_fin IS NULL OR fecha_fin >= fecha_inicio", name="ck_tareas_recurrentes_fechas"
        ),
        CheckConstraint("activo OR NOT en_marcha", name="ck_tareas_recurrentes_en_marcha"),
        CheckConstraint("version >= 1", name="ck_tareas_recurrentes_version_gte_1"),
        # Para que sus tareas sean de este proyecto.
        UniqueConstraint("proyecto_id", "id", name="uq_tareas_recurrentes_proyecto_id_id"),
        # Lo que el planificador busca en cada pasada.
        Index(
            "ix_tareas_recurrentes_proxima_fecha",
            "proxima_fecha",
            postgresql_where=text("en_marcha"),
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    proyecto_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("proyectos.id", ondelete="RESTRICT"), nullable=False
    )

    titulo: Mapped[str] = mapped_column(String(MAX_TASK_TITLE_LENGTH), nullable=False)
    descripcion: Mapped[str | None] = mapped_column(Text, nullable=True)
    tipo_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("tipos_tarea.id", ondelete="RESTRICT"), nullable=True
    )
    prioridad_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("prioridades.id", ondelete="RESTRICT"), nullable=True
    )
    # Cuántos días laborales hay para hacerla después del primero.
    plazo: Mapped[int] = mapped_column(SmallInteger, nullable=False, default=0, server_default="0")

    frecuencia: Mapped[str] = mapped_column(String(20), nullable=False)
    # Cada cuántas semanas o meses.
    cada: Mapped[int] = mapped_column(SmallInteger, nullable=False, default=1, server_default="1")
    dias_semana: Mapped[list[int] | None] = mapped_column(ARRAY(SmallInteger), nullable=True)
    # El 31 es el último de cada mes.
    dia_mes: Mapped[int | None] = mapped_column(SmallInteger, nullable=True)
    fecha_inicio: Mapped[date] = mapped_column(Date, nullable=False)
    fecha_fin: Mapped[date | None] = mapped_column(Date, nullable=True)
    # La que sigue, sin mirar si es laboral. Vacía: ya no queda ninguna.
    proxima_fecha: Mapped[date | None] = mapped_column(Date, nullable=True)

    en_marcha: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=true()
    )
    # En falso, se quitó: las tareas que creó se conservan.
    activo: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=true()
    )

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
    tipo = relationship("TipoTarea")
    prioridad = relationship("Prioridad")
    creado_por = relationship("User", foreign_keys=[usuario_creacion_id])
    responsables = relationship(
        "User",
        secondary="tareas_recurrentes_responsables",
        primaryjoin="TareaRecurrente.id == TareaRecurrenteResponsable.recurrente_id",
        secondaryjoin="TareaRecurrenteResponsable.usuario_id == User.id",
        order_by="User.id",
        viewonly=True,
    )
    # Sin las archivadas, como las de una tarea.
    etiquetas = relationship(
        "Etiqueta",
        secondary="tareas_recurrentes_etiquetas",
        primaryjoin="TareaRecurrente.id == TareaRecurrenteEtiqueta.recurrente_id",
        secondaryjoin="and_(TareaRecurrenteEtiqueta.etiqueta_id == Etiqueta.id, Etiqueta.activo)",
        order_by="func.lower(Etiqueta.nombre)",
        viewonly=True,
    )


class TareaRecurrenteResponsable(db.Model):
    """A quién se asignará cada tarea."""

    __tablename__ = "tareas_recurrentes_responsables"

    recurrente_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("tareas_recurrentes.id", ondelete="RESTRICT"), primary_key=True
    )
    usuario_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("usuarios.id", ondelete="RESTRICT"), primary_key=True, index=True
    )


class TareaRecurrenteEtiqueta(db.Model):
    """Con qué etiquetas nacerá cada tarea."""

    __tablename__ = "tareas_recurrentes_etiquetas"
    __table_args__ = (
        ForeignKeyConstraint(
            ["proyecto_id", "recurrente_id"],
            ["tareas_recurrentes.proyecto_id", "tareas_recurrentes.id"],
            name="fk_tareas_recurrentes_etiquetas_recurrente",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["proyecto_id", "etiqueta_id"],
            ["etiquetas.proyecto_id", "etiquetas.id"],
            name="fk_tareas_recurrentes_etiquetas_etiqueta",
            ondelete="RESTRICT",
        ),
        Index("ix_tareas_recurrentes_etiquetas_etiqueta_id", "etiqueta_id"),
    )

    recurrente_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    etiqueta_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    proyecto_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
