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
    event,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from ..extensions import db
from .admin_audit_log import ActorType


class ProjectEvent(StrEnum):
    """Lo que cuenta el historial de un proyecto y de sus tareas (docs/09, 13 ter).

    Vive en la aplicación, como `TicketEvent`. Los del proyecto se llaman igual que su acción de
    auditoría (`AuditAction`). Un evento nuevo necesita su frase en `projects/history.py` (un test
    lo exige).
    """

    PROYECTO_MODIFICADO = "PROYECTO_MODIFICADO"
    PROYECTO_ESTADO_CAMBIADO = "PROYECTO_ESTADO_CAMBIADO"
    PROYECTO_ARCHIVADO = "PROYECTO_ARCHIVADO"
    PROYECTO_DESARCHIVADO = "PROYECTO_DESARCHIVADO"
    PROYECTO_MIEMBRO_AGREGADO = "PROYECTO_MIEMBRO_AGREGADO"
    PROYECTO_MIEMBRO_CAMBIADO = "PROYECTO_MIEMBRO_CAMBIADO"
    PROYECTO_MIEMBRO_RETIRADO = "PROYECTO_MIEMBRO_RETIRADO"
    PROYECTO_ESTADOS_MODIFICADOS = "PROYECTO_ESTADOS_MODIFICADOS"
    PROYECTO_ETIQUETAS_MODIFICADAS = "PROYECTO_ETIQUETAS_MODIFICADAS"
    PROYECTO_CAMPOS_MODIFICADOS = "PROYECTO_CAMPOS_MODIFICADOS"
    PROYECTO_REGLAS_MODIFICADAS = "PROYECTO_REGLAS_MODIFICADAS"
    LINEA_BASE_GUARDADA = "LINEA_BASE_GUARDADA"
    ESTADO_PUBLICADO = "ESTADO_PUBLICADO"
    SPRINT_CREADO = "SPRINT_CREADO"
    SPRINT_MODIFICADO = "SPRINT_MODIFICADO"
    SPRINT_INICIADO = "SPRINT_INICIADO"
    SPRINT_CERRADO = "SPRINT_CERRADO"
    SPRINT_DESCARTADO = "SPRINT_DESCARTADO"
    VERSION_CREADA = "VERSION_CREADA"
    VERSION_MODIFICADA = "VERSION_MODIFICADA"
    VERSION_PUBLICADA = "VERSION_PUBLICADA"
    VERSION_DESCARTADA = "VERSION_DESCARTADA"
    DOCUMENTO_CREADO = "DOCUMENTO_CREADO"
    DOCUMENTO_MODIFICADO = "DOCUMENTO_MODIFICADO"
    DOCUMENTO_ARCHIVADO = "DOCUMENTO_ARCHIVADO"
    DOCUMENTO_RESTAURADO = "DOCUMENTO_RESTAURADO"
    RAID_REGISTRADO = "RAID_REGISTRADO"
    RAID_MODIFICADO = "RAID_MODIFICADO"
    RAID_CERRADO = "RAID_CERRADO"
    RAID_REABIERTO = "RAID_REABIERTO"
    ERROR_RECIBIDO = "ERROR_RECIBIDO"
    ERROR_ACEPTADO = "ERROR_ACEPTADO"
    ERROR_RECHAZADO = "ERROR_RECHAZADO"
    RECURRENTE_PROGRAMADA = "RECURRENTE_PROGRAMADA"
    RECURRENTE_MODIFICADA = "RECURRENTE_MODIFICADA"
    RECURRENTE_QUITADA = "RECURRENTE_QUITADA"

    TAREA_CREADA = "TAREA_CREADA"
    TAREA_MODIFICADA = "TAREA_MODIFICADA"
    TAREA_ESTADO_CAMBIADO = "TAREA_ESTADO_CAMBIADO"
    TAREA_AVANCE_CAMBIADO = "TAREA_AVANCE_CAMBIADO"
    TAREA_BLOQUEADA = "TAREA_BLOQUEADA"
    TAREA_DESBLOQUEADA = "TAREA_DESBLOQUEADA"
    TAREA_RESPONSABLES_CAMBIADOS = "TAREA_RESPONSABLES_CAMBIADOS"
    TAREA_VERIFICACION_CAMBIADA = "TAREA_VERIFICACION_CAMBIADA"
    TAREA_SPRINT_CAMBIADO = "TAREA_SPRINT_CAMBIADO"
    TAREA_VERSION_CAMBIADA = "TAREA_VERSION_CAMBIADA"

    DEPENDENCIA_AGREGADA = "DEPENDENCIA_AGREGADA"
    DEPENDENCIA_CAMBIADA = "DEPENDENCIA_CAMBIADA"
    DEPENDENCIA_QUITADA = "DEPENDENCIA_QUITADA"

    TICKET_VINCULADO = "TICKET_VINCULADO"
    TICKET_DESVINCULADO = "TICKET_DESVINCULADO"
    ACTIVO_VINCULADO = "ACTIVO_VINCULADO"
    ACTIVO_DESVINCULADO = "ACTIVO_DESVINCULADO"

    COMENTARIO_AGREGADO = "COMENTARIO_AGREGADO"
    COMENTARIO_EDITADO = "COMENTARIO_EDITADO"
    COMENTARIO_ELIMINADO = "COMENTARIO_ELIMINADO"
    ARCHIVO_ADJUNTADO = "ARCHIVO_ADJUNTADO"
    ARCHIVO_ELIMINADO = "ARCHIVO_ELIMINADO"


class ProjectHistoryImmutableError(Exception):
    """Se intentó modificar o eliminar un evento del historial."""


class ProjectHistory(db.Model):
    """El historial de un proyecto y de sus tareas, de solo añadir.

    Con `tarea_id`, el evento es de esa tarea; con `raid_id`, de ese riesgo, supuesto, problema o
    decisión. Una sola tabla: la actividad del proyecto es siempre la de todo junto.

    Lo que hace una regla o una tarea que se repite lo hace el sistema: no tiene persona, y el
    `contexto` dice cuál fue (`regla` o `recurrente`).
    """

    __tablename__ = "historial_proyecto"
    __table_args__ = (
        ForeignKeyConstraint(
            ["proyecto_id", "tarea_id"],
            ["tareas.proyecto_id", "tareas.id"],
            name="fk_historial_proyecto_tarea_del_proyecto",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["proyecto_id", "raid_id"],
            ["registro_raid.proyecto_id", "registro_raid.id"],
            name="fk_historial_proyecto_raid_del_proyecto",
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "(actor_tipo = 'SISTEMA' AND actor_usuario_id IS NULL) "
            "OR (actor_tipo = 'USUARIO' AND actor_usuario_id IS NOT NULL)",
            name="ck_historial_proyecto_actor_coherente",
        ),
        Index(
            "ix_historial_proyecto_raid_fecha",
            "raid_id",
            "fecha_hora",
            "id",
            postgresql_where=text("raid_id IS NOT NULL"),
        ),
        Index("ix_historial_proyecto_proyecto_fecha", "proyecto_id", "fecha_hora", "id"),
        Index(
            "ix_historial_proyecto_tarea_fecha",
            "tarea_id",
            "fecha_hora",
            "id",
            postgresql_where=text("tarea_id IS NOT NULL"),
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    proyecto_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("proyectos.id", ondelete="RESTRICT"), nullable=False
    )
    tarea_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    raid_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    fecha_hora: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    actor_tipo: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default=ActorType.USUARIO.value,
        server_default=ActorType.USUARIO.value,
    )
    actor_usuario_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("usuarios.id", ondelete="RESTRICT"), nullable=True
    )
    tipo_evento: Mapped[str] = mapped_column(String(50), nullable=False)
    # Lo que cambió, con nombres y no con ids.
    valor_anterior: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    valor_nuevo: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    # Lo demás: el motivo, o de qué comentario o archivo se trata.
    contexto: Mapped[dict | None] = mapped_column(JSONB, nullable=True)

    actor = relationship("User", foreign_keys=[actor_usuario_id])
    tarea = relationship(
        "Tarea",
        primaryjoin="foreign(ProjectHistory.tarea_id) == Tarea.id",
        viewonly=True,
    )
    raid = relationship(
        "RegistroRaid",
        primaryjoin="foreign(ProjectHistory.raid_id) == RegistroRaid.id",
        viewonly=True,
    )


@event.listens_for(ProjectHistory, "before_update")
@event.listens_for(ProjectHistory, "before_delete")
def _reject_history_changes(mapper, connection, target):
    raise ProjectHistoryImmutableError(
        "Los eventos del historial no pueden modificarse ni eliminarse."
    )
