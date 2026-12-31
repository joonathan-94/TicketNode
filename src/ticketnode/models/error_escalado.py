from datetime import datetime
from enum import StrEnum

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Identity,
    Index,
    String,
    Text,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from ..extensions import db
from .tarea import MAX_TASK_TITLE_LENGTH


class ReportState(StrEnum):
    PENDIENTE = "PENDIENTE"
    ACEPTADO = "ACEPTADO"
    RECHAZADO = "RECHAZADO"


REPORT_STATE_LABELS = {
    ReportState.PENDIENTE: "Por revisar",
    ReportState.ACEPTADO: "Aceptado",
    ReportState.RECHAZADO: "Rechazado",
}
REPORT_STATE_TONES = {
    ReportState.PENDIENTE: "amber",
    ReportState.ACEPTADO: "green",
    ReportState.RECHAZADO: "gray",
}


class ErrorEscalado(db.Model):
    """Un error que un ticket reveló y espera que un proyecto lo revise (docs/06, RN-219;
    docs/09, 13 ter.13).

    Todavía no es una tarea: no está en el backlog ni en ninguna vista, y no cuenta en el avance.
    Al aceptarlo se crea la tarea, o se vincula el ticket a una que ya existía, y queda en `tarea`.
    """

    __tablename__ = "errores_escalados"
    __table_args__ = (
        ForeignKeyConstraint(
            ["proyecto_id", "tarea_id"],
            ["tareas.proyecto_id", "tareas.id"],
            name="fk_errores_escalados_tarea_del_proyecto",
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            f"estado IN ({', '.join(repr(state.value) for state in ReportState)})",
            name="ck_errores_escalados_estado",
        ),
        CheckConstraint("titulo ~ '\\S'", name="ck_errores_escalados_titulo_no_vacio"),
        CheckConstraint("motivo_rechazo ~ '\\S'", name="ck_errores_escalados_motivo_no_vacio"),
        # Uno revisado sabe quién y cuándo; uno aceptado tiene su tarea, y uno rechazado, su motivo.
        CheckConstraint(
            "CASE WHEN estado = 'PENDIENTE' "
            "THEN num_nonnulls(fecha_revision, revisado_por_usuario_id) = 0 "
            "ELSE num_nulls(fecha_revision, revisado_por_usuario_id) = 0 END",
            name="ck_errores_escalados_revision",
        ),
        CheckConstraint(
            "(estado = 'ACEPTADO') = (tarea_id IS NOT NULL)", name="ck_errores_escalados_tarea"
        ),
        CheckConstraint(
            "(estado = 'RECHAZADO') = (motivo_rechazo IS NOT NULL)",
            name="ck_errores_escalados_motivo",
        ),
        # Un mismo ticket no espera dos veces en el mismo proyecto.
        Index(
            "uq_errores_escalados_pendiente",
            "proyecto_id",
            "ticket_id",
            unique=True,
            postgresql_where=text("estado = 'PENDIENTE'"),
        ),
        Index("ix_errores_escalados_proyecto", "proyecto_id", "estado", "id"),
        Index("ix_errores_escalados_ticket_id", "ticket_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    proyecto_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("proyectos.id", ondelete="RESTRICT"), nullable=False
    )
    ticket_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("tickets.id", ondelete="RESTRICT"), nullable=False
    )
    titulo: Mapped[str] = mapped_column(String(MAX_TASK_TITLE_LENGTH), nullable=False)
    descripcion: Mapped[str | None] = mapped_column(Text, nullable=True)
    estado: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default=ReportState.PENDIENTE.value,
        server_default=ReportState.PENDIENTE.value,
    )
    escalado_por_usuario_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("usuarios.id", ondelete="RESTRICT"), nullable=False
    )
    fecha_creacion: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    tarea_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    motivo_rechazo: Mapped[str | None] = mapped_column(Text, nullable=True)
    revisado_por_usuario_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("usuarios.id", ondelete="RESTRICT"), nullable=True
    )
    fecha_revision: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    proyecto = relationship("Proyecto")
    ticket = relationship("Ticket")
    escalado_por = relationship("User", foreign_keys=[escalado_por_usuario_id])
    revisado_por = relationship("User", foreign_keys=[revisado_por_usuario_id])
    tarea = relationship(
        "Tarea", primaryjoin="foreign(ErrorEscalado.tarea_id) == Tarea.id", viewonly=True
    )

    @property
    def pendiente(self) -> bool:
        return self.estado == ReportState.PENDIENTE

    @property
    def estado_nombre(self) -> str:
        return REPORT_STATE_LABELS[ReportState(self.estado)]

    @property
    def tono(self) -> str:
        return REPORT_STATE_TONES[ReportState(self.estado)]
