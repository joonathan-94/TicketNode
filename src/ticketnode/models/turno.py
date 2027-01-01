from datetime import date, datetime, time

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
    Time,
    false,
    func,
    text,
    true,
)
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Mapped, mapped_column, relationship

from ..extensions import db
from ._modification import ModificationMixin

MAX_SHIFT_NAME_LENGTH = 80
MAX_ROTATION_WEEKS = 12


def _key(table: str, *, nullable: bool = False):
    return mapped_column(
        BigInteger, ForeignKey(f"{table}.id", ondelete="RESTRICT"), nullable=nullable
    )


class Turno(ModificationMixin, db.Model):
    """Un turno de soporte de un grupo (docs/06, RN-296). Las horas son las locales del
    calendario laboral; si el fin no es posterior al inicio, termina al día siguiente."""

    __tablename__ = "turnos"
    __table_args__ = (
        CheckConstraint("nombre ~ '\\S'", name="ck_turnos_nombre_no_vacio"),
        CheckConstraint(
            "cardinality(dias) >= 1 AND dias <@ ARRAY[1,2,3,4,5,6,7]::smallint[]",
            name="ck_turnos_dias",
        ),
        CheckConstraint(
            f"rota_cada BETWEEN 1 AND {MAX_ROTATION_WEEKS}", name="ck_turnos_rota_cada"
        ),
        CheckConstraint("num_nonnulls(rota_cada, fecha_inicio) IN (0, 2)", name="ck_turnos_rotacion"),
        Index("ix_turnos_grupo_id", "grupo_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    grupo_id: Mapped[int] = _key("grupos")
    nombre: Mapped[str] = mapped_column(String(MAX_SHIFT_NAME_LENGTH), nullable=False)
    # Días en que empieza: 1 es lunes.
    dias: Mapped[list[int]] = mapped_column(ARRAY(SmallInteger), nullable=False)
    hora_inicio: Mapped[time] = mapped_column(Time, nullable=False)
    hora_fin: Mapped[time] = mapped_column(Time, nullable=False)
    cubre_feriados: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=false()
    )
    # Vacío: trabajan todas las personas. Si no, una cada tantas semanas, en orden.
    rota_cada: Mapped[int | None] = mapped_column(SmallInteger)
    fecha_inicio: Mapped[date | None] = mapped_column(Date)
    activo: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default=true())

    fecha_creacion: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    usuario_creacion_id: Mapped[int] = _key("usuarios")
    fecha_modificacion: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    usuario_modificacion_id: Mapped[int | None] = _key("usuarios", nullable=True)

    grupo = relationship("Grupo")
    personas = relationship(
        "TurnoPersona", order_by="TurnoPersona.posicion", cascade="all, delete-orphan"
    )
    reemplazos = relationship("ReemplazoTurno", order_by="ReemplazoTurno.fecha")


class TurnoPersona(db.Model):
    __tablename__ = "turnos_personas"

    turno_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("turnos.id", ondelete="RESTRICT"), primary_key=True
    )
    usuario_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("usuarios.id", ondelete="RESTRICT"), primary_key=True
    )
    posicion: Mapped[int] = mapped_column(SmallInteger, nullable=False)

    usuario = relationship("User")


class ReemplazoTurno(db.Model):
    """Un día concreto en que una persona cubre a otra."""

    __tablename__ = "reemplazos_turno"
    __table_args__ = (
        CheckConstraint("titular_id <> reemplazo_id", name="ck_reemplazos_turno_distintos"),
        Index(
            "uq_reemplazos_turno_vigente",
            "turno_id",
            "fecha",
            "titular_id",
            unique=True,
            postgresql_where=text("activo"),
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    turno_id: Mapped[int] = _key("turnos")
    fecha: Mapped[date] = mapped_column(Date, nullable=False)
    titular_id: Mapped[int] = _key("usuarios")
    reemplazo_id: Mapped[int] = _key("usuarios")
    activo: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default=true())
    fecha_creacion: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    usuario_creacion_id: Mapped[int] = _key("usuarios")

    titular = relationship("User", foreign_keys=[titular_id])
    reemplazo = relationship("User", foreign_keys=[reemplazo_id])
