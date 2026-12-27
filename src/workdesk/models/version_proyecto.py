from datetime import date, datetime
from enum import StrEnum

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from ..extensions import db
from ._modification import ModificationMixin

MAX_RELEASE_NAME_LENGTH = 40
MAX_RELEASE_DESCRIPTION_LENGTH = 500
MAX_RELEASE_NOTES_LENGTH = 20000


class ReleaseState(StrEnum):
    PLANIFICADA = "PLANIFICADA"
    PUBLICADA = "PUBLICADA"
    # No se borra: queda en el historial que existió.
    DESCARTADA = "DESCARTADA"


RELEASE_STATE_LABELS = {
    ReleaseState.PLANIFICADA: "Planificada",
    ReleaseState.PUBLICADA: "Publicada",
    ReleaseState.DESCARTADA: "Descartada",
}
RELEASE_STATE_TONES = {
    ReleaseState.PLANIFICADA: "slate",
    ReleaseState.PUBLICADA: "green",
    ReleaseState.DESCARTADA: "gray",
}


class VersionProyecto(ModificationMixin, db.Model):
    """Una versión de lo que hace un proyecto, por ejemplo «1.3» (docs/06, RN-216; docs/09,
    13 ter.13).

    `notas` es lo que se escribió; mientras no haya nada, se generan con sus tareas hechas. Al
    publicarla quedan guardadas y ya no cambian.
    """

    __tablename__ = "versiones"
    __table_args__ = (
        UniqueConstraint("proyecto_id", "numero", name="uq_versiones_proyecto_numero"),
        # Para que una tarea pueda exigir «una versión de este proyecto».
        UniqueConstraint("proyecto_id", "id", name="uq_versiones_proyecto_id_id"),
        Index(
            "uq_versiones_proyecto_nombre",
            "proyecto_id",
            text("lower(nombre)"),
            unique=True,
            postgresql_where=text("estado <> 'DESCARTADA'"),
        ),
        CheckConstraint(
            f"estado IN ({', '.join(repr(state.value) for state in ReleaseState)})",
            name="ck_versiones_estado",
        ),
        CheckConstraint("numero >= 1", name="ck_versiones_numero"),
        CheckConstraint("nombre ~ '\\S'", name="ck_versiones_nombre_no_vacio"),
        CheckConstraint("descripcion ~ '\\S'", name="ck_versiones_descripcion_no_vacia"),
        CheckConstraint("notas ~ '\\S'", name="ck_versiones_notas_no_vacias"),
        CheckConstraint("version >= 1", name="ck_versiones_version_gte_1"),
        # Una publicada o descartada sabe quién y cuándo.
        CheckConstraint(
            "CASE WHEN estado = 'PLANIFICADA' "
            "THEN num_nonnulls(fecha_terminada, terminada_por_usuario_id) = 0 "
            "ELSE num_nulls(fecha_terminada, terminada_por_usuario_id) = 0 END",
            name="ck_versiones_terminada",
        ),
        CheckConstraint(
            "estado <> 'PUBLICADA' OR notas IS NOT NULL", name="ck_versiones_publicada_con_notas"
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    proyecto_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("proyectos.id", ondelete="RESTRICT"), nullable=False
    )
    # Dentro del proyecto, sin reutilizar: es el de su dirección.
    numero: Mapped[int] = mapped_column(Integer, nullable=False)
    nombre: Mapped[str] = mapped_column(String(MAX_RELEASE_NAME_LENGTH), nullable=False)
    descripcion: Mapped[str | None] = mapped_column(
        String(MAX_RELEASE_DESCRIPTION_LENGTH), nullable=True
    )
    fecha_prevista: Mapped[date | None] = mapped_column(Date, nullable=True)
    estado: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default=ReleaseState.PLANIFICADA.value,
        server_default=ReleaseState.PLANIFICADA.value,
    )
    notas: Mapped[str | None] = mapped_column(Text, nullable=True)

    # Cuándo se publicó o se descartó.
    fecha_terminada: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    terminada_por_usuario_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("usuarios.id", ondelete="RESTRICT"), nullable=True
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
    terminada_por = relationship("User", foreign_keys=[terminada_por_usuario_id])

    @property
    def estado_nombre(self) -> str:
        return RELEASE_STATE_LABELS[ReleaseState(self.estado)]

    @property
    def tono(self) -> str:
        return RELEASE_STATE_TONES[ReleaseState(self.estado)]

    @property
    def planificada(self) -> bool:
        return self.estado == ReleaseState.PLANIFICADA

    @property
    def publicada(self) -> bool:
        return self.estado == ReleaseState.PUBLICADA
