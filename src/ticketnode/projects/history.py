"""El historial de un proyecto y de sus tareas: escribirlo, leerlo y contarlo con palabras.

Empieza con el primer contenido del proyecto. Antes, sus cambios quedan solo en la auditoría
administrativa: así un proyecto creado por error se puede eliminar sin borrar ningún historial
(docs/06, RN-192). Nada de aquí hace commit.
"""

from dataclasses import dataclass
from datetime import date

from sqlalchemy.orm import joinedload

from ..extensions import db
from ..models import ProjectEvent, ProjectHistory
from ..models.admin_audit_log import ActorType
from ..system_actor import SystemActor

PAGE_SIZE = 30

E = ProjectEvent


@dataclass(frozen=True)
class EventStyle:
    """Cómo se cuenta un evento: «Ana Díaz **comentó en** T-112», con su icono y su tono."""

    phrase: str
    icon: str
    tone: str = "blue"


STYLES = {
    E.PROYECTO_MODIFICADO: EventStyle("editó los datos del proyecto", "pencil"),
    E.PROYECTO_ESTADO_CAMBIADO: EventStyle("cambió el estado del proyecto", "arrow-repeat"),
    E.PROYECTO_ARCHIVADO: EventStyle("archivó el proyecto", "archive", "gray"),
    E.PROYECTO_DESARCHIVADO: EventStyle("desarchivó el proyecto", "archive"),
    E.PROYECTO_MIEMBRO_AGREGADO: EventStyle("agregó a una persona", "person-plus", "purple"),
    E.PROYECTO_MIEMBRO_CAMBIADO: EventStyle("cambió el papel de una persona", "person-gear", "purple"),
    E.PROYECTO_MIEMBRO_RETIRADO: EventStyle("quitó a una persona", "person-dash", "gray"),
    E.PROYECTO_ESTADOS_MODIFICADOS: EventStyle("cambió los estados de las tareas", "sliders"),
    E.PROYECTO_ETIQUETAS_MODIFICADAS: EventStyle("cambió las etiquetas del proyecto", "tags"),
    E.PROYECTO_CAMPOS_MODIFICADOS: EventStyle("cambió los campos del proyecto", "input-cursor-text"),
    E.PROYECTO_REGLAS_MODIFICADAS: EventStyle("cambió las reglas del proyecto", "lightning"),
    E.LINEA_BASE_GUARDADA: EventStyle("guardó una línea base", "layers", "purple"),
    E.ESTADO_PUBLICADO: EventStyle("contó cómo va el proyecto", "megaphone", "purple"),
    E.SPRINT_CREADO: EventStyle("creó un sprint", "arrow-repeat", "green"),
    E.SPRINT_MODIFICADO: EventStyle("editó un sprint", "pencil"),
    E.SPRINT_INICIADO: EventStyle("inició un sprint", "play-circle", "purple"),
    E.SPRINT_CERRADO: EventStyle("cerró un sprint", "flag", "purple"),
    E.SPRINT_DESCARTADO: EventStyle("descartó un sprint", "x-circle", "gray"),
    E.VERSION_CREADA: EventStyle("creó una versión", "box-seam", "green"),
    E.VERSION_MODIFICADA: EventStyle("editó una versión", "pencil"),
    E.VERSION_PUBLICADA: EventStyle("publicó una versión", "box-seam", "purple"),
    E.VERSION_DESCARTADA: EventStyle("descartó una versión", "x-circle", "gray"),
    E.DOCUMENTO_CREADO: EventStyle("escribió un documento", "file-text", "green"),
    E.DOCUMENTO_MODIFICADO: EventStyle("cambió un documento", "file-text"),
    E.DOCUMENTO_ARCHIVADO: EventStyle("archivó un documento", "archive", "gray"),
    E.DOCUMENTO_RESTAURADO: EventStyle("volvió a usar un documento", "file-text"),
    E.RAID_REGISTRADO: EventStyle("registró", "shield-exclamation", "orange"),
    E.RAID_MODIFICADO: EventStyle("editó", "pencil"),
    E.RAID_CERRADO: EventStyle("cerró", "check-circle", "green"),
    E.RAID_REABIERTO: EventStyle("volvió a abrir", "arrow-counterclockwise"),
    E.ERROR_RECIBIDO: EventStyle("escaló un error desde un ticket", "bug", "orange"),
    E.ERROR_ACEPTADO: EventStyle("aceptó un error escalado:", "bug", "green"),
    E.ERROR_RECHAZADO: EventStyle("rechazó un error escalado", "bug", "gray"),
    E.RECURRENTE_PROGRAMADA: EventStyle("programó una tarea que se repite", "repeat", "green"),
    E.RECURRENTE_MODIFICADA: EventStyle("cambió una tarea que se repite", "repeat"),
    E.RECURRENTE_QUITADA: EventStyle("quitó una tarea que se repite", "repeat", "gray"),
    E.TAREA_CREADA: EventStyle("creó", "plus-circle", "green"),
    E.TAREA_MODIFICADA: EventStyle("editó", "pencil"),
    E.TAREA_ESTADO_CAMBIADO: EventStyle("cambió el estado de", "arrow-repeat"),
    E.TAREA_AVANCE_CAMBIADO: EventStyle("actualizó el avance de", "graph-up"),
    E.TAREA_BLOQUEADA: EventStyle("bloqueó", "slash-circle", "red"),
    E.TAREA_DESBLOQUEADA: EventStyle("desbloqueó", "unlock", "green"),
    E.TAREA_RESPONSABLES_CAMBIADOS: EventStyle("cambió los responsables de", "person-check", "purple"),
    E.TAREA_VERIFICACION_CAMBIADA: EventStyle("actualizó la verificación de", "list-check"),
    E.TAREA_SPRINT_CAMBIADO: EventStyle("cambió el sprint de", "arrow-repeat"),
    E.TAREA_VERSION_CAMBIADA: EventStyle("cambió la versión de", "box-seam"),
    E.DEPENDENCIA_AGREGADA: EventStyle("agregó una dependencia a", "diagram-2"),
    E.DEPENDENCIA_CAMBIADA: EventStyle("cambió una dependencia de", "diagram-2"),
    E.DEPENDENCIA_QUITADA: EventStyle("quitó una dependencia de", "diagram-2", "gray"),
    E.TICKET_VINCULADO: EventStyle("vinculó un ticket a", "ticket-perforated", "slate"),
    E.TICKET_DESVINCULADO: EventStyle("desvinculó un ticket de", "ticket-perforated", "gray"),
    E.ACTIVO_VINCULADO: EventStyle("vinculó un equipo a", "pc-display", "slate"),
    E.ACTIVO_DESVINCULADO: EventStyle("desvinculó un equipo de", "pc-display", "gray"),
    E.COMENTARIO_AGREGADO: EventStyle("comentó en", "chat-left-text", "slate"),
    E.COMENTARIO_EDITADO: EventStyle("editó un comentario en", "chat-left-text", "slate"),
    E.COMENTARIO_ELIMINADO: EventStyle("eliminó un comentario en", "chat-left", "gray"),
    E.ARCHIVO_ADJUNTADO: EventStyle("adjuntó un archivo en", "paperclip", "slate"),
    E.ARCHIVO_ELIMINADO: EventStyle("eliminó un archivo de", "paperclip", "gray"),
}

# Cómo se llama cada dato. Uno que no está aquí no se muestra (por ejemplo, el texto de un
# comentario, que se guarda solo para poder reconstruirlo).
FIELD_LABELS = {
    "titulo": "Título",
    "nombre": "Nombre",
    "descripcion": "Descripción",
    "documento": "Documento",
    "regla": "Regla",
    "cuando": "Cuándo",
    "condiciones": "Si",
    "acciones": "Qué hace",
    "recurrente": "Tarea",
    "cadencia": "Se repite",
    "proxima": "La próxima",
    "situacion": "Situación",
    "recuperada": "Recuperó la versión",
    "detalle": "Detalle",
    "respuesta": "Qué se hará",
    "sprint": "Sprint",
    "version": "Versión",
    "error": "Error",
    "objetivo": "Objetivo",
    "dentro_de": "Dentro de",
    "tipo_id": "Tipo",
    "metodologia": "Forma de trabajo",
    "recibe_errores": "Recibe errores",
    "prioridad_id": "Prioridad",
    "visibilidad": "Quién lo ve",
    "grupo_id": "Grupo",
    "estado": "Estado",
    "estado_id": "Estado",
    "avance": "Avance",
    "resultado": "En qué quedó",
    "probabilidad": "Probabilidad",
    "impacto": "Impacto",
    "responsable": "A cargo de",
    "fecha_revision": "Revisar el",
    "fecha_inicio": "Inicio previsto",
    "fecha_fin": "Término previsto",
    "fecha_prevista": "Fecha prevista",
    "fecha_fija": "Fecha fija",
    "movida_con": "Se movió con",
    "linea_base": "Línea base",
    "nota": "Nota",
    "salud": "Cómo va",
    "notas": "Notas",
    "estimacion": "Estimación",
    "capacidad": "Capacidad",
    "comprometido": "Comprometido",
    "completado": "Terminado",
    "sin_terminar": "Sin terminar",
    "destino": "Pasaron a",
    "etiquetas": "Etiquetas",
    "bloqueo": "Motivo",
    "agregados": "Ahora también",
    "quitados": "Ya no",
    "paso_agregado": "Agregó el paso",
    "paso_hecho": "Marcó",
    "paso_pendiente": "Desmarcó",
    "paso_quitado": "Quitó el paso",
    "archivo": "Archivo",
    "dependencia": "Dependencia",
    "ticket": "Ticket",
    "equipo": "Equipo",
    "username": "Usuario",
    "papel": "Papel",
    "creado": "Estado nuevo",
    "categoria": "Categoría",
    "desactivado": "Desactivó",
    "reactivado": "Reactivó",
    "orden": "Orden",
    "limite_en_curso": "Límite en curso",
    "etiqueta": "Etiqueta",
    "campo": "Campo",
    "tipo": "Tipo",
    "opciones": "Opciones",
    "archivado": "Archivó",
    "restaurado": "Restauró",
}

# De un texto largo se dice que cambió, no qué decía.
_LONG_TEXTS = {"descripcion", "objetivo", "detalle", "respuesta"}
# Dicen de cuál se trata aunque lo que cambió sea otro de sus datos.
_NAMES = {"sprint", "version", "documento", "regla", "recurrente"}


def record_event(
    event: ProjectEvent,
    *,
    project,
    actor,
    task=None,
    raid=None,
    old: dict | None = None,
    new: dict | None = None,
    context: dict | None = None,
) -> ProjectHistory:
    """Anota un evento. Con un `SystemActor` lo hizo el sistema, y su contexto dice por qué."""
    system = isinstance(actor, SystemActor)

    if system:
        context = {**(context or {}), **actor.context}

    entry = ProjectHistory(
        proyecto_id=project.id,
        tarea_id=None if task is None else task.id,
        raid_id=None if raid is None else raid.id,
        actor_tipo=(ActorType.SISTEMA if system else ActorType.USUARIO).value,
        actor_usuario_id=None if system else actor.id,
        tipo_evento=ProjectEvent(event).value,
        valor_anterior=old or None,
        valor_nuevo=new or None,
        contexto=context or None,
    )
    db.session.add(entry)

    return entry


def category_context(state) -> dict:
    """Con qué se anota que una tarea quedó en `state`. Un estado se puede renombrar; su categoría
    no cambia nunca, y de ella salen las métricas."""
    return {"categoria": state.categoria}


def has_content(project) -> bool:
    """Si el proyecto tuvo alguna vez una tarea o un archivo: todo contenido deja su evento."""
    return db.session.scalar(
        db.select(db.exists().where(ProjectHistory.proyecto_id == project.id))
    )


# --- Leer ------------------------------------------------------------------------------------


def _events(project):
    return (
        db.select(ProjectHistory)
        .where(ProjectHistory.proyecto_id == project.id)
        .options(
            joinedload(ProjectHistory.actor),
            joinedload(ProjectHistory.tarea),
            joinedload(ProjectHistory.raid),
        )
        .order_by(ProjectHistory.fecha_hora.desc(), ProjectHistory.id.desc())
    )


def recent_events(project, count: int) -> list[ProjectHistory]:
    return list(db.session.scalars(_events(project).limit(count)))


def project_events(project, page: int):
    return db.paginate(
        _events(project), page=page, per_page=PAGE_SIZE, max_per_page=PAGE_SIZE, error_out=False
    )


def task_events(task) -> list[ProjectHistory]:
    return list(
        db.session.scalars(_events(task.proyecto).where(ProjectHistory.tarea_id == task.id))
    )


def raid_events(item) -> list[ProjectHistory]:
    return list(
        db.session.scalars(_events(item.proyecto).where(ProjectHistory.raid_id == item.id))
    )


# --- Contarlo con palabras -------------------------------------------------------------------


def shown_event(entry: ProjectHistory) -> dict:
    """Un evento como lo muestran las pantallas."""
    style = STYLES[ProjectEvent(entry.tipo_evento)]
    actor = entry.actor

    return {
        "entry": entry,
        "author": "Sistema" if actor is None else f"{actor.nombre} {actor.apellido}",
        "phrase": style.phrase,
        "icon": style.icon,
        "tone": style.tone,
        "lines": describe(entry) + _cause(entry.contexto or {}),
        "reason": (entry.contexto or {}).get("motivo"),
    }


def _cause(context: dict) -> list[str]:
    """Qué regla o qué tarea que se repite hizo que el sistema actuara."""
    causes = {"regla": "Por la regla", "recurrente": "Por la tarea que se repite"}

    return [f"{label} «{context[key]}»" for key, label in causes.items() if key in context]


def describe(entry: ProjectHistory) -> list[str]:
    old, new = entry.valor_anterior or {}, entry.valor_nuevo or {}
    lines = []

    for field, label in FIELD_LABELS.items():
        if field not in old and field not in new:
            continue

        if field in _NAMES and old.get(field) == new.get(field):
            lines.append(f"{label}: {new[field]}")
        elif field in _LONG_TEXTS:
            lines.append(f"{label}: texto actualizado")
        elif field in old and field in new:
            lines.append(f"{label}: {_shown(old[field])} → {_shown(new[field])}")
        else:
            lines.append(f"{label}: {_shown(new.get(field, old.get(field)))}")

    # Los campos personalizados, con el nombre que tenían entonces.
    before = old.get("campos", {})
    lines += [
        f"{name}: {before.get(name) or 'sin definir'} → {value or 'sin definir'}"
        for name, value in new.get("campos", {}).items()
    ]

    return lines


def _shown(value) -> str:
    if value is None:
        return "sin definir"

    if isinstance(value, list):
        return ", ".join(value) or "ninguna"

    try:
        return date.fromisoformat(value).strftime("%d-%m-%Y")
    except (TypeError, ValueError):
        return str(value)
