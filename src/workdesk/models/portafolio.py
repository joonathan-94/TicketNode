from datetime import datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    Integer,
    String,
    func,
    text,
    true,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from ..extensions import db
from ._modification import ModificationMixin

MAX_PORTFOLIO_NAME_LENGTH = 100
MAX_PORTFOLIO_DESCRIPTION_LENGTH = 500


class Portafolio(ModificationMixin, db.Model):
    """Varios proyectos que persiguen algo en común (docs/06, RN-239; docs/09, 13 ter.15).

    No guarda ninguna cifra: su avance, su salud y su hoja de ruta se calculan al mostrarlo, con los
    proyectos que ve cada persona (`projects/portfolio_view.py`).
    """

    __tablename__ = "portafolios"
    __table_args__ = (
        CheckConstraint("nombre ~ '\\S'", name="ck_portafolios_nombre_no_vacio"),
        CheckConstraint("descripcion ~ '\\S'", name="ck_portafolios_descripcion_no_vacia"),
        CheckConstraint("version >= 1", name="ck_portafolios_version_gte_1"),
        Index(
            "uq_portafolios_nombre_lower",
            text("lower(nombre)"),
            unique=True,
            postgresql_where=text("activo"),
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    nombre: Mapped[str] = mapped_column(String(MAX_PORTFOLIO_NAME_LENGTH), nullable=False)
    descripcion: Mapped[str | None] = mapped_column(
        String(MAX_PORTFOLIO_DESCRIPTION_LENGTH), nullable=True
    )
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

    # Sin los personales: uno que pasó a serlo deja de contar aquí mientras lo sea (RN-239).
    proyectos = relationship(
        "Proyecto",
        secondary="portafolios_proyectos",
        secondaryjoin="and_(Proyecto.id == PortafolioProyecto.proyecto_id, "
        "Proyecto.metodologia != 'PERSONAL')",
        order_by="Proyecto.id",
        viewonly=True,
    )


class PortafolioProyecto(db.Model):
    """Qué proyectos tiene un portafolio. Uno puede estar en varios. Quién lo agregó o lo quitó
    queda en la auditoría."""

    __tablename__ = "portafolios_proyectos"

    portafolio_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("portafolios.id", ondelete="RESTRICT"), primary_key=True
    )
    proyecto_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("proyectos.id", ondelete="RESTRICT"), primary_key=True, index=True
    )
