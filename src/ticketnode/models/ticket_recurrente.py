from datetime import date, datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    SmallInteger,
    String,
    Text,
    func,
    text,
    true,
)
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Mapped, mapped_column, relationship

from ..extensions import db
from ._modification import ModificationMixin
from .tarea_recurrente import MAX_REPEAT_EVERY, Frequency

MAX_RECURRING_TITLE_LENGTH = 200


def _key(table: str, *, nullable: bool = False):
    return mapped_column(
        BigInteger, ForeignKey(f"{table}.id", ondelete="RESTRICT"), nullable=nullable
    )


class TicketRecurrente(ModificationMixin, db.Model):
    """Un ticket que se programa: el planificador lo crea en cada fecha (docs/06, RN-290)."""

    __tablename__ = "tickets_recurrentes"
    __table_args__ = (
        CheckConstraint("titulo ~ '\\S'", name="ck_tickets_recurrentes_titulo_no_vacio"),
        CheckConstraint(
            "frecuencia IN (" + ", ".join(f"'{code.value}'" for code in Frequency) + ")",
            name="ck_tickets_recurrentes_frecuencia",
        ),
        CheckConstraint(
            f"cada BETWEEN 1 AND {MAX_REPEAT_EVERY} AND (frecuencia <> 'DIARIA' OR cada = 1)",
            name="ck_tickets_recurrentes_cada",
        ),
        CheckConstraint(
            "(frecuencia = 'SEMANAL') = (dias_semana IS NOT NULL) "
            "AND cardinality(dias_semana) >= 1 AND dias_semana <@ ARRAY[1,2,3,4,5,6,7]::smallint[]",
            name="ck_tickets_recurrentes_dias_semana",
        ),
        CheckConstraint(
            "(frecuencia = 'MENSUAL') = (dia_mes IS NOT NULL) AND dia_mes BETWEEN 1 AND 31",
            name="ck_tickets_recurrentes_dia_mes",
        ),
        CheckConstraint(
            "fecha_fin IS NULL OR fecha_fin >= fecha_inicio", name="ck_tickets_recurrentes_fechas"
        ),
        CheckConstraint("activo OR NOT en_marcha", name="ck_tickets_recurrentes_en_marcha"),
        Index(
            "ix_tickets_recurrentes_proxima_fecha",
            "proxima_fecha",
            postgresql_where=text("en_marcha"),
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    titulo: Mapped[str] = mapped_column(String(MAX_RECURRING_TITLE_LENGTH), nullable=False)
    descripcion: Mapped[str] = mapped_column(Text, nullable=False)
    categoria_id: Mapped[int] = _key("categorias")
    prioridad_id: Mapped[int] = _key("prioridades")
    ubicacion_id: Mapped[int | None] = _key("ubicaciones", nullable=True)
    grupo_id: Mapped[int | None] = _key("grupos", nullable=True)

    frecuencia: Mapped[str] = mapped_column(String(20), nullable=False)
    cada: Mapped[int] = mapped_column(SmallInteger, nullable=False, default=1, server_default="1")
    dias_semana: Mapped[list[int] | None] = mapped_column(ARRAY(SmallInteger), nullable=True)
    dia_mes: Mapped[int | None] = mapped_column(SmallInteger, nullable=True)
    fecha_inicio: Mapped[date] = mapped_column(Date, nullable=False)
    fecha_fin: Mapped[date | None] = mapped_column(Date, nullable=True)
    proxima_fecha: Mapped[date | None] = mapped_column(Date, nullable=True)

    en_marcha: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default=true())
    # Quitado: deja de verse; los tickets que creó lo siguen nombrando.
    activo: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default=true())

    fecha_creacion: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    usuario_creacion_id: Mapped[int] = _key("usuarios")
    fecha_modificacion: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    usuario_modificacion_id: Mapped[int | None] = _key("usuarios", nullable=True)

    categoria = relationship("Categoria")
    prioridad = relationship("Prioridad")
    grupo = relationship("Grupo")
    creado_por = relationship("User", foreign_keys=[usuario_creacion_id])
