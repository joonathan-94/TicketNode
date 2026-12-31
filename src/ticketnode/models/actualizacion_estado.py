from datetime import datetime
from enum import StrEnum

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    SmallInteger,
    String,
    Text,
    event,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from ..extensions import db

MAX_STATUS_TEXT_LENGTH = 2000


class ProjectHealth(StrEnum):
    """Cómo va un proyecto: lo que declara quien lo gestiona y lo que calcula TicketNode
    (`projects/health.py`) se dicen con las mismas tres palabras."""

    EN_PLAZO = "EN_PLAZO"
    EN_RIESGO = "EN_RIESGO"
    ATRASADO = "ATRASADO"

    @property
    def label(self) -> str:
        return HEALTH_LABELS[self]

    @property
    def tone(self) -> str:
        return HEALTH_TONES[self]

    @property
    def icon(self) -> str:
        return HEALTH_ICONS[self]


HEALTH_LABELS = {
    ProjectHealth.EN_PLAZO: "En plazo",
    ProjectHealth.EN_RIESGO: "En riesgo",
    ProjectHealth.ATRASADO: "Atrasado",
}
HEALTH_TONES = {
    ProjectHealth.EN_PLAZO: "green",
    ProjectHealth.EN_RIESGO: "amber",
    ProjectHealth.ATRASADO: "red",
}
# El color nunca va solo: cada una tiene su icono y su nombre.
HEALTH_ICONS = {
    ProjectHealth.EN_PLAZO: "check-circle",
    ProjectHealth.EN_RIESGO: "exclamation-circle",
    ProjectHealth.ATRASADO: "exclamation-triangle",
}

_CODES = ", ".join(f"'{code.value}'" for code in ProjectHealth)


class StatusUpdateImmutableError(Exception):
    """Se intentó modificar o eliminar una actualización de estado."""


class ActualizacionEstado(db.Model):
    """Cómo iba un proyecto, contado por quien lo gestiona (docs/06, RN-234; docs/09, 13 ter.14).

    De solo añadir: si algo cambió, se publica otra. Guarda también lo que TicketNode calculaba en
    ese momento, para poder comparar después las dos.
    """

    __tablename__ = "actualizaciones_estado"
    __table_args__ = (
        CheckConstraint(f"salud IN ({_CODES})", name="ck_actualizaciones_estado_salud"),
        CheckConstraint(
            f"salud_calculada IN ({_CODES})", name="ck_actualizaciones_estado_calculada"
        ),
        CheckConstraint(
            f"texto ~ '\\S' AND char_length(texto) <= {MAX_STATUS_TEXT_LENGTH}",
            name="ck_actualizaciones_estado_texto",
        ),
        CheckConstraint("avance BETWEEN 0 AND 100", name="ck_actualizaciones_estado_avance"),
        Index("ix_actualizaciones_estado_proyecto_id", "proyecto_id", "id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    proyecto_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("proyectos.id", ondelete="RESTRICT"), nullable=False
    )
    salud: Mapped[str] = mapped_column(String(20), nullable=False)
    texto: Mapped[str] = mapped_column(Text, nullable=False)
    # None si entonces no se calculaba: el proyecto no estaba en curso o no tenía fechas.
    salud_calculada: Mapped[str | None] = mapped_column(String(20), nullable=True)
    avance: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    fecha_hora: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    usuario_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("usuarios.id", ondelete="RESTRICT"), nullable=False
    )

    usuario = relationship("User")

    @property
    def nivel(self) -> ProjectHealth:
        return ProjectHealth(self.salud)

    @property
    def nivel_calculado(self) -> ProjectHealth | None:
        return ProjectHealth(self.salud_calculada) if self.salud_calculada else None


@event.listens_for(ActualizacionEstado, "before_update")
@event.listens_for(ActualizacionEstado, "before_delete")
def _reject_update_changes(mapper, connection, target):
    raise StatusUpdateImmutableError(
        "Las actualizaciones de estado no pueden modificarse ni eliminarse."
    )
