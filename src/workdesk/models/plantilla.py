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
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from ..extensions import db
from ._modification import ModificationMixin
from .proyecto import PROJECT_METHOD_LABELS, ProjectMethod

MAX_TEMPLATE_NAME_LENGTH = 100
MAX_TEMPLATE_DESCRIPTION_LENGTH = 300


class PlantillaProyecto(ModificationMixin, db.Model):
    """Una estructura de la que parten proyectos nuevos (docs/06, RN-209; docs/09, 13 ter.7).

    La `estructura` se lee y se copia entera, nunca por partes: la escribe y la valida
    `projects/template_content.py`. Un proyecto es una copia, así que no apunta a su plantilla.
    """

    __tablename__ = "plantillas_proyecto"
    __table_args__ = (
        CheckConstraint("nombre ~ '\\S'", name="ck_plantillas_proyecto_nombre_no_vacio"),
        CheckConstraint("descripcion ~ '\\S'", name="ck_plantillas_proyecto_descripcion_no_vacia"),
        CheckConstraint(
            "metodologia IN (" + ", ".join(f"'{code.value}'" for code in ProjectMethod) + ")",
            name="ck_plantillas_proyecto_metodologia",
        ),
        CheckConstraint(
            "jsonb_typeof(estructura) = 'object'", name="ck_plantillas_proyecto_estructura"
        ),
        CheckConstraint("version >= 1", name="ck_plantillas_proyecto_version_gte_1"),
        Index(
            "uq_plantillas_proyecto_nombre_lower",
            text("lower(nombre)"),
            unique=True,
            postgresql_where=text("activo"),
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    nombre: Mapped[str] = mapped_column(String(MAX_TEMPLATE_NAME_LENGTH), nullable=False)
    descripcion: Mapped[str | None] = mapped_column(
        String(MAX_TEMPLATE_DESCRIPTION_LENGTH), nullable=True
    )
    metodologia: Mapped[str] = mapped_column(String(20), nullable=False)
    estructura: Mapped[dict] = mapped_column(JSONB, nullable=False)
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

    creador = relationship("User", foreign_keys=[usuario_creacion_id])

    @property
    def metodologia_nombre(self) -> str:
        return PROJECT_METHOD_LABELS[ProjectMethod(self.metodologia)]
