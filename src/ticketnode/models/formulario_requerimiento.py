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
    String,
    func,
    text,
    true,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from ..extensions import db

MAX_FORM_NAME_LENGTH = 80
MAX_FORM_DESCRIPTION_LENGTH = 200


class RequestFieldType(StrEnum):
    """Los tipos de campo de un formulario: una lista cerrada (docs/06, RN-300)."""

    TEXTO = "TEXTO"
    LISTA = "LISTA"
    FECHA = "FECHA"
    SI_NO = "SI_NO"


REQUEST_FIELD_LABELS = {
    RequestFieldType.TEXTO: "Texto",
    RequestFieldType.LISTA: "Lista de opciones",
    RequestFieldType.FECHA: "Fecha",
    RequestFieldType.SI_NO: "Sí o no",
}


class FormularioRequerimiento(db.Model):
    """Una solicitud habitual con sus preguntas (RN-300). Se desactiva, no se borra."""

    __tablename__ = "formularios_requerimiento"
    __table_args__ = (
        CheckConstraint("nombre ~ '\\S'", name="ck_formularios_requerimiento_nombre"),
        Index("uq_formularios_requerimiento_nombre_lower", text("lower(nombre)"), unique=True),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    nombre: Mapped[str] = mapped_column(String(MAX_FORM_NAME_LENGTH), nullable=False)
    descripcion: Mapped[str | None] = mapped_column(
        String(MAX_FORM_DESCRIPTION_LENGTH), nullable=True
    )
    categoria_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("categorias.id", ondelete="RESTRICT"), nullable=False
    )
    # [{"clave", "etiqueta", "tipo", "obligatorio", "opciones"}]. Cada ticket copia lo que
    # respondió, así que cambiarlas no altera los tickets ya creados.
    campos: Mapped[list] = mapped_column(JSONB, nullable=False)
    activo: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=true()
    )
    usuario_modificacion_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("usuarios.id", ondelete="RESTRICT"), nullable=False
    )
    fecha_modificacion: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    categoria = relationship("Categoria")
