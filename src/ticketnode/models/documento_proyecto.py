from datetime import datetime
from enum import StrEnum

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Identity,
    Integer,
    String,
    Text,
    UniqueConstraint,
    event,
    func,
    true,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from ..extensions import db
from ._modification import ModificationMixin

MAX_DOCUMENT_TITLE_LENGTH = 200
MAX_DOCUMENT_CONTENT_LENGTH = 20_000


class DocumentType(StrEnum):
    ACTA = "ACTA"
    ESPECIFICACION = "ESPECIFICACION"
    MANUAL = "MANUAL"
    OTRO = "OTRO"


DOCUMENT_TYPE_LABELS = {
    DocumentType.ACTA: "Acta",
    DocumentType.ESPECIFICACION: "Especificación",
    DocumentType.MANUAL: "Manual",
    DocumentType.OTRO: "Otro",
}
DOCUMENT_TYPE_ICONS = {
    DocumentType.ACTA: "people",
    DocumentType.ESPECIFICACION: "card-checklist",
    DocumentType.MANUAL: "book",
    DocumentType.OTRO: "file-text",
}

_TYPES = ", ".join(f"'{code.value}'" for code in DocumentType)
_CONTENT_CHECK = (
    f"contenido ~ '\\S' AND char_length(contenido) <= {MAX_DOCUMENT_CONTENT_LENGTH}"
)


class DocumentVersionImmutableError(Exception):
    """Se intentó modificar o eliminar una versión guardada de un documento."""


class _DocumentText:
    """Lo que dicen por igual un documento y cada una de sus versiones."""

    @property
    def tipo_nombre(self) -> str:
        return DOCUMENT_TYPE_LABELS[DocumentType(self.tipo)]

    @property
    def icono(self) -> str:
        return DOCUMENT_TYPE_ICONS[DocumentType(self.tipo)]


class DocumentoProyecto(_DocumentText, ModificationMixin, db.Model):
    """Una página escrita dentro de un proyecto: un acta, una especificación o un manual (docs/06,
    RN-243 a RN-245; docs/09, 13 ter.16).

    `version` es a la vez el número de la última guardada y el control de quien edita con un texto
    viejo. Archivar no la sube: no cambia lo que dice.
    """

    __tablename__ = "documentos_proyecto"
    __table_args__ = (
        UniqueConstraint("proyecto_id", "numero", name="uq_documentos_proyecto_numero"),
        CheckConstraint(f"tipo IN ({_TYPES})", name="ck_documentos_proyecto_tipo"),
        CheckConstraint("numero >= 1", name="ck_documentos_proyecto_numero"),
        CheckConstraint("titulo ~ '\\S'", name="ck_documentos_proyecto_titulo_no_vacio"),
        CheckConstraint(_CONTENT_CHECK, name="ck_documentos_proyecto_contenido"),
        CheckConstraint("version >= 1", name="ck_documentos_proyecto_version_gte_1"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    proyecto_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("proyectos.id", ondelete="RESTRICT"), nullable=False
    )
    # Dentro del proyecto, sin reutilizar: es el de su dirección.
    numero: Mapped[int] = mapped_column(Integer, nullable=False)
    tipo: Mapped[str] = mapped_column(String(20), nullable=False)
    titulo: Mapped[str] = mapped_column(String(MAX_DOCUMENT_TITLE_LENGTH), nullable=False)
    contenido: Mapped[str] = mapped_column(Text, nullable=False)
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
    creado_por = relationship("User", foreign_keys=[usuario_creacion_id])
    modificado_por = relationship("User", foreign_keys=[usuario_modificacion_id])


class DocumentoVersion(_DocumentText, db.Model):
    """Cómo quedó un documento cada vez que se guardó, también la primera. De solo añadir."""

    __tablename__ = "documentos_proyecto_versiones"
    __table_args__ = (
        CheckConstraint(f"tipo IN ({_TYPES})", name="ck_documentos_versiones_tipo"),
        CheckConstraint("numero >= 1", name="ck_documentos_versiones_numero"),
        CheckConstraint(_CONTENT_CHECK, name="ck_documentos_versiones_contenido"),
    )

    documento_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("documentos_proyecto.id", ondelete="RESTRICT"), primary_key=True
    )
    numero: Mapped[int] = mapped_column(Integer, primary_key=True)
    tipo: Mapped[str] = mapped_column(String(20), nullable=False)
    titulo: Mapped[str] = mapped_column(String(MAX_DOCUMENT_TITLE_LENGTH), nullable=False)
    contenido: Mapped[str] = mapped_column(Text, nullable=False)
    fecha_hora: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    usuario_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("usuarios.id", ondelete="RESTRICT"), nullable=False
    )

    usuario = relationship("User")


@event.listens_for(DocumentoVersion, "before_update")
@event.listens_for(DocumentoVersion, "before_delete")
def _reject_version_changes(mapper, connection, target):
    raise DocumentVersionImmutableError(
        "Las versiones de un documento no pueden modificarse ni eliminarse."
    )
