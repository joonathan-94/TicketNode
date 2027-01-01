from datetime import datetime
from enum import StrEnum

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    SmallInteger,
    String,
    false,
    func,
    text,
    true,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from ..extensions import db
from ._modification import ModificationMixin

MAX_TICKET_RULE_NAME_LENGTH = 80
MAX_TICKET_RULE_ORDER = 999
MAX_TICKET_RULE_HOURS = 2000


class RuleTrigger(StrEnum):
    AL_CREAR = "AL_CREAR"
    # Lleva tantas horas laborales en un estado (RN-294).
    TIEMPO_EN_ESTADO = "TIEMPO_EN_ESTADO"


def _key(table: str, *, nullable: bool = True):
    return mapped_column(
        BigInteger, ForeignKey(f"{table}.id", ondelete="RESTRICT"), nullable=nullable
    )


class ReglaTicket(ModificationMixin, db.Model):
    """Lo que TicketNode hace solo cuando entra un ticket que cumple unas condiciones
    (docs/06, RN-293). Las condiciones vacías no cuentan."""

    __tablename__ = "reglas_ticket"
    __table_args__ = (
        CheckConstraint("nombre ~ '\\S'", name="ck_reglas_ticket_nombre_no_vacio"),
        CheckConstraint(
            f"orden BETWEEN 1 AND {MAX_TICKET_RULE_ORDER}", name="ck_reglas_ticket_orden"
        ),
        CheckConstraint(
            "num_nonnulls(grupo_id, tecnico_id) >= 1 OR avisar_supervisores "
            "OR avisar_solicitantes OR avisar_tecnicos",
            name="ck_reglas_ticket_alguna_accion",
        ),
        CheckConstraint(
            "disparador IN ('AL_CREAR', 'TIEMPO_EN_ESTADO')", name="ck_reglas_ticket_disparador"
        ),
        # Por tiempo: con estado y horas, y solo avisa. Al crear: nada de eso.
        CheckConstraint(
            "CASE WHEN disparador = 'TIEMPO_EN_ESTADO' "
            "THEN num_nonnulls(estado_id, horas) = 2 AND num_nonnulls(grupo_id, tecnico_id) = 0 "
            "ELSE num_nonnulls(estado_id, horas) = 0 "
            "AND NOT (avisar_solicitantes OR avisar_tecnicos) END",
            name="ck_reglas_ticket_segun_disparador",
        ),
        CheckConstraint(
            f"horas BETWEEN 1 AND {MAX_TICKET_RULE_HOURS}", name="ck_reglas_ticket_horas"
        ),
        CheckConstraint("activo OR NOT encendida", name="ck_reglas_ticket_encendida"),
        Index(
            "uq_reglas_ticket_nombre_lower",
            text("lower(nombre)"),
            unique=True,
            postgresql_where=text("activo"),
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    nombre: Mapped[str] = mapped_column(String(MAX_TICKET_RULE_NAME_LENGTH), nullable=False)
    # Se evalúan de menor a mayor.
    orden: Mapped[int] = mapped_column(SmallInteger, nullable=False)

    disparador: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default=RuleTrigger.AL_CREAR.value,
        server_default=RuleTrigger.AL_CREAR.value,
    )
    estado_id: Mapped[int | None] = _key("estados")
    horas: Mapped[int | None] = mapped_column(SmallInteger)

    categoria_id: Mapped[int | None] = _key("categorias")
    prioridad_id: Mapped[int | None] = _key("prioridades")
    ubicacion_id: Mapped[int | None] = _key("ubicaciones")

    grupo_id: Mapped[int | None] = _key("grupos")
    tecnico_id: Mapped[int | None] = _key("usuarios")
    avisar_supervisores: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=false()
    )

    avisar_solicitantes: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=false()
    )
    avisar_tecnicos: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=false()
    )

    # Desde cuándo vale: lo que ya había pasado su plazo entonces no se avisa.
    encendida_desde: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    encendida: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=false()
    )
    # En falso, se quitó: el historial de los tickets la sigue nombrando.
    activo: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=true()
    )

    fecha_creacion: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    usuario_creacion_id: Mapped[int] = _key("usuarios", nullable=False)
    fecha_modificacion: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    usuario_modificacion_id: Mapped[int | None] = _key("usuarios")

    estado = relationship("Estado")
    categoria = relationship("Categoria")
    prioridad = relationship("Prioridad")
    ubicacion = relationship("Ubicacion")
    grupo = relationship("Grupo")
    tecnico = relationship("User", foreign_keys=[tecnico_id])
