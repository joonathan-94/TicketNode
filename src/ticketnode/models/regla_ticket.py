from datetime import datetime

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
            "num_nonnulls(grupo_id, tecnico_id) >= 1 OR avisar_supervisores",
            name="ck_reglas_ticket_alguna_accion",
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

    categoria_id: Mapped[int | None] = _key("categorias")
    prioridad_id: Mapped[int | None] = _key("prioridades")
    ubicacion_id: Mapped[int | None] = _key("ubicaciones")

    grupo_id: Mapped[int | None] = _key("grupos")
    tecnico_id: Mapped[int | None] = _key("usuarios")
    avisar_supervisores: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=false()
    )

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

    categoria = relationship("Categoria")
    prioridad = relationship("Prioridad")
    ubicacion = relationship("Ubicacion")
    grupo = relationship("Grupo")
    tecnico = relationship("User", foreign_keys=[tecnico_id])
