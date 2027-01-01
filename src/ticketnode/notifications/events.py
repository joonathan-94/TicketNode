"""Quién recibe un aviso de cada cosa que ocurre en un ticket (docs/06, RN-94 a RN-96,
RN-168; docs/04, RF-068).

`notifications/service.py` solo crea avisos: no sabe a quién avisar. Esa decisión vive
aquí, en un único lugar, y la toman las operaciones de los tickets al terminar
(cambiar el estado, asignar, comentar). Estas son las reglas:

- **Nunca se avisa a quien hizo el cambio.** Ya lo sabe.
- **Un Solicitante solo recibe avisos de lo que también ve en el historial.** Una nota
  interna, un escalamiento, el grupo, el motivo de una espera o de un cierre no llegan
  nunca a un Solicitante, ni en el título ni en el mensaje.
- **Se avisa a las personas vigentes**: los solicitantes que no fueron retirados y los
  técnicos que siguen asignados.
- **Crear un ticket no avisa a nadie.** Quien lo crea ya lo está viendo y el reparto
  del trabajo es de la asignación (decisión de `v0.5.0`).
- **Todo envío pasa por `_send`**, que respeta lo que el Administrador haya apagado
  (`notifications/preferences.py`, RN-172). Un aviso nuevo debe declararse allí.

Nada de aquí hace commit: los avisos se confirman o se revierten junto con la operación
que los provoca, igual que su evento de historial.

Este módulo no importa `tickets`, `assets`, `tasks` ni `absences` (que son quienes lo usan):
trabaja sobre lo que recibe.
"""

from datetime import date

from ..extensions import db
from ..models import (
    Activo,
    Ausencia,
    ErrorEscalado,
    NotificationEvent,
    Proyecto,
    RegistroRaid,
    Role,
    StateAction,
    Tarea,
    Ticket,
    User,
    UsuarioGrupo,
)
from ..security import (
    CLOSED_STATE,
    RESOLVED_STATE,
    STAFF_ROLES,
    RoleCode,
    can_manage_project,
    can_manage_ticket_tasks,
    can_view_project,
    is_responsible_supervisor,
)
from ..system_actor import SystemActor
from ..tickets.watchers import watchers_of
from .preferences import Audience, is_enabled
from .service import MAX_MESSAGE_LENGTH, notify_many

E = NotificationEvent

_STAFF_ROLE_CODES = {role.value for role in STAFF_ROLES}

# Un título largo no cabe en un aviso: se recorta.
_TITLE_LENGTH = 80

# Por acción de estado: el aviso para los solicitantes y el aviso para los técnicos
# asignados, cada uno (evento, título, mensaje); `{t}` es el ticket. Una acción que no
# está aquí no avisa a nadie: la asignación y la desasignación derivadas se avisan en
# su propia operación.
_Notice = tuple[NotificationEvent, str, str]

_IN_PROGRESS: _Notice = (E.ESTADO_CAMBIADO, "Ticket en progreso", "Se empezó a trabajar en el ticket {t}.")
_ON_HOLD: _Notice = (E.TICKET_EN_ESPERA, "Ticket en espera", "El ticket {t} quedó en espera.")
_RESUMED: _Notice = (E.ESTADO_CAMBIADO, "Ticket reactivado", "Se retomó el trabajo en el ticket {t}.")
_CLOSED: _Notice = (E.TICKET_CERRADO, "Ticket cerrado", "Se cerró el ticket {t}.")
_AUTO_CLOSED: _Notice = (
    E.TICKET_CERRADO,
    "Ticket cerrado automáticamente",
    "El ticket {t} se cerró solo porque nadie confirmó la solución a tiempo.",
)

STATE_NOTICES: dict[StateAction, tuple[_Notice, _Notice]] = {
    StateAction.INICIAR: (_IN_PROGRESS, _IN_PROGRESS),
    StateAction.PONER_EN_ESPERA: (_ON_HOLD, _ON_HOLD),
    StateAction.REACTIVAR: (_RESUMED, _RESUMED),
    # RN-95: el solicitante debe poder acceder al ticket y revisar la resolución.
    StateAction.RESOLVER: (
        (
            E.VALIDACION_PENDIENTE,
            "Revisa la solución",
            "El ticket {t} fue resuelto: confirma si la solución te sirvió.",
        ),
        (E.TICKET_RESUELTO, "Ticket resuelto", "El ticket {t} fue resuelto."),
    ),
    StateAction.CIERRE_DIRECTO: (_CLOSED, _CLOSED),
    StateAction.CONFIRMAR: (_CLOSED, _CLOSED),
    StateAction.CIERRE_EXCEPCIONAL: (_CLOSED, _CLOSED),
    # RN-58: lo cierra el planificador cuando nadie validó la solución a tiempo. El
    # aviso no nombra a nadie: no hay persona que lo hiciera.
    StateAction.AUTO_CIERRE: (_AUTO_CLOSED, _AUTO_CLOSED),
    StateAction.RECHAZAR: (
        (
            E.ESTADO_CAMBIADO,
            "Ticket en progreso",
            "La solución del ticket {t} fue rechazada: se retoma el trabajo.",
        ),
        (
            E.ESTADO_CAMBIADO,
            "Solución rechazada",
            "El solicitante rechazó la solución del ticket {t}: hay que retomarlo.",
        ),
    ),
    # RN-96: al reabrir, los técnicos deben saber que el trabajo se retoma.
    StateAction.REABRIR: (
        (
            E.TICKET_REABIERTO,
            "Ticket reabierto",
            "El ticket {t} se reabrió y se retoma el trabajo.",
        ),
        (
            E.TICKET_REABIERTO,
            "Ticket reabierto",
            "Se reabrió el ticket {t}: hay que retomar el trabajo.",
        ),
    ),
}


# --- Operaciones de los tickets -----------------------------------------------


def notify_state_change(
    ticket: Ticket, actor: User | None, action: StateAction
) -> None:
    """Avisa a los solicitantes y a los técnicos asignados (menos a `actor`, que es
    None cuando lo hace el sistema) de una acción de estado."""
    notices = STATE_NOTICES.get(StateAction(action))

    if notices is None:
        return

    for (audience, people), (event, title, message) in zip(
        (
            (Audience.SOLICITANTES, _requesters(ticket)),
            (Audience.TECNICOS, _followers(ticket)),
        ),
        notices,
        strict=True,
    ):
        _send(
            audience,
            event,
            _others(people, actor),
            title=title,
            message=message.format(t=_label(ticket)),
            ticket=ticket,
        )


def notify_assignment(ticket: Ticket, actor: User, technician: User) -> None:
    """Avisa al técnico asignado y a los solicitantes (menos a `actor`)."""
    _send(
        Audience.TECNICOS,
        E.TICKET_ASIGNADO,
        _others([technician], actor),
        title="Ticket asignado",
        message=f"Se te asignó el ticket {_label(ticket)}.",
        ticket=ticket,
    )
    _notify_has_technician(ticket, actor, technician)


def notify_bulk_assignment(actor: User, technician: User, tickets: list[Ticket]) -> None:
    """Un solo aviso al técnico con cuántos recibió; a cada solicitante, el de su ticket."""
    _send(
        Audience.TECNICOS,
        E.TICKET_ASIGNADO,
        _others([technician], actor),
        title="Tickets asignados",
        message=f"Se te asignaron {_count(tickets)}.",
        ticket=tickets[0] if len(tickets) == 1 else None,
    )

    for ticket in tickets:
        _notify_has_technician(ticket, actor, technician)


def _notify_has_technician(ticket: Ticket, actor: User, technician: User) -> None:
    _send(
        Audience.SOLICITANTES,
        E.TICKET_ASIGNADO,
        _others(_requesters(ticket), actor),
        title="Tu ticket ya tiene técnico",
        message=f"El ticket {_label(ticket)} ahora lo atiende {_name(technician)}.",
        ticket=ticket,
    )


def notify_unassignment(ticket: Ticket, actor: User, technician: User) -> None:
    """Avisa al técnico al que se quitó del ticket (si no fue él mismo)."""
    _send(
        Audience.TECNICOS,
        E.TICKET_REASIGNADO,
        _others([technician], actor),
        title="Ya no estás asignado",
        message=f"Se te quitó del ticket {_label(ticket)}.",
        ticket=ticket,
    )


def notify_reassignment_requesters(ticket: Ticket, actor: User, technician: User) -> None:
    """Avisa a los solicitantes de que ahora los atiende otro técnico (una reasignación
    masiva). No dice de dónde viene el ticket ni el motivo."""
    _send(
        Audience.SOLICITANTES,
        E.TICKET_ASIGNADO,
        _others(_requesters(ticket), actor),
        title="Tu ticket cambió de técnico",
        message=f"El ticket {_label(ticket)} ahora lo atiende {_name(technician)}.",
        ticket=ticket,
    )


def notify_bulk_reassignment(
    actor: User, source: User, moved: dict[User, list[Ticket]]
) -> None:
    """Un solo aviso a cada técnico que recibe tickets y otro al técnico de origen, con
    cuántos se movieron: una reasignación masiva no inunda a nadie con un aviso por
    ticket. No incluye el motivo ni los títulos."""
    for destination, tickets in moved.items():
        _send(
            Audience.TECNICOS,
            E.TICKET_REASIGNADO,
            _others([destination], actor),
            title="Tickets reasignados a ti",
            message=(
                f"Se te reasignaron {_count(tickets)} de {_name(source)}."
            ),
            ticket=tickets[0] if len(tickets) == 1 else None,
        )

    total = [ticket for tickets in moved.values() for ticket in tickets]

    if total:
        _send(
            Audience.TECNICOS,
            E.TICKET_REASIGNADO,
            _others([source], actor),
            title="Tus tickets se reasignaron",
            message=f"{_count(total).capitalize()} tuyos se reasignaron a otros técnicos.",
            ticket=total[0] if len(total) == 1 else None,
        )


def _count(tickets: list[Ticket]) -> str:
    return "1 ticket" if len(tickets) == 1 else f"{len(tickets)} tickets"


def notify_escalation(
    ticket: Ticket, actor: User, before: list[User], after: list[User]
) -> None:
    """Avisa a los técnicos nuevos y a los que dejaron de atender el ticket.

    Un escalamiento es interno: no se avisa a los solicitantes ni se dice el motivo ni
    el grupo."""
    before_ids = {user.id for user in before}
    after_ids = {user.id for user in after}

    _send(
        Audience.TECNICOS,
        E.TICKET_REASIGNADO,
        _others([user for user in after if user.id not in before_ids], actor),
        title="Ticket escalado",
        message=f"Se te asignó el ticket {_label(ticket)} por un escalamiento.",
        ticket=ticket,
    )
    _send(
        Audience.TECNICOS,
        E.TICKET_REASIGNADO,
        _others([user for user in before if user.id not in after_ids], actor),
        title="Ya no estás asignado",
        message=f"El ticket {_label(ticket)} se escaló a otro técnico.",
        ticket=ticket,
    )


def notify_priority_lowered(
    ticket: Ticket, actor: User, old_priority, new_priority, sla_label: str
) -> None:
    """Avisa a los Supervisores de que se bajó la prioridad con el SLA en riesgo
    (RN-88): los responsables del grupo del ticket y, si no tiene grupo o ninguno
    está activo, todos los Supervisores activos. `sla_label` es «próximo a vencer»
    o «vencido». No se copia el motivo: se lee en el historial."""
    _send(
        Audience.SUPERVISORES,
        E.SLA_PRIORIDAD_BAJADA,
        _others(_supervisors_of(ticket), actor),
        title="Prioridad bajada con el SLA en riesgo",
        message=(
            f"{_name(actor)} bajó la prioridad del ticket {_label(ticket)} de "
            f"{old_priority.nombre} a {new_priority.nombre} con el SLA {sla_label}."
        ),
        ticket=ticket,
    )


def notify_major_incident(ticket: Ticket, actor: User, notice: str) -> None:
    """Avisa a los Técnicos y Supervisores de que hay un incidente masivo (RN-299)."""
    for audience, role in (
        (Audience.TECNICOS, RoleCode.TECNICO),
        (Audience.SUPERVISORES, RoleCode.SUPERVISOR),
    ):
        _send(
            audience,
            E.INCIDENTE_MASIVO,
            _others(_active_people(role), actor),
            title="Incidente masivo",
            message=f"{_name(actor)} declaró masivo el ticket {_label(ticket)}.",
            ticket=ticket,
        )


def notify_ticket_rule(ticket: Ticket, rule: str) -> None:
    """El aviso que pide una regla (RN-293), a los Supervisores del grupo o a todos."""
    _send(
        Audience.SUPERVISORES,
        E.TICKET_POR_REGLA,
        _supervisors_of(ticket),
        title="Ticket que avisa una regla",
        message=f"Entró el ticket {_label(ticket)}. {rule}.",
        ticket=ticket,
    )


def notify_unbalanced_ticket(ticket: Ticket) -> None:
    """El grupo reparte solo y no había a quién (RN-295). No se dice quién falta ni por qué."""
    _send(
        Audience.SUPERVISORES,
        E.TICKET_SIN_REPARTO,
        _supervisors_of(ticket),
        title="Ticket sin repartir",
        message=f"Nadie estaba disponible para el ticket {_label(ticket)}.",
        ticket=ticket,
    )


def notify_rule_reminder(ticket: Ticket, rule) -> None:
    """El recordatorio de una regla por tiempo (RN-294). Al Solicitante no se le nombra la
    regla, que es del personal."""
    stayed = f"El ticket {_label(ticket)} sigue en «{ticket.estado.nombre_visible}»"
    staff = f"{stayed} pasadas {rule.horas} horas laborales. La regla «{rule.nombre}»."

    for wanted, audience, people, message in (
        (rule.avisar_solicitantes, Audience.SOLICITANTES, _requesters(ticket), f"{stayed}."),
        (rule.avisar_tecnicos, Audience.TECNICOS, _followers(ticket), staff),
        (rule.avisar_supervisores, Audience.SUPERVISORES, _supervisors_of(ticket), staff),
    ):
        if wanted:
            _send(
                audience,
                E.TICKET_RECORDATORIO,
                people,
                title="Recordatorio de un ticket",
                message=message,
                ticket=ticket,
            )


def notify_sla_warning(ticket: Ticket) -> None:
    """Avisa de que el ticket está próximo a vencer su SLA (RN-91): a los técnicos
    asignados y, si no tiene ninguno, a los Supervisores responsables del grupo (o a
    todos). El SLA es interno: los solicitantes nunca lo reciben."""
    technicians = _technicians(ticket)
    # Los Supervisores reciben el aviso solo de un ticket sin técnico: apagar el de los
    # técnicos no lo desvía a ellos.
    audience, people = (
        (Audience.TECNICOS, _followers(ticket))
        if technicians
        else (Audience.SUPERVISORES, _supervisors_of(ticket))
    )
    _send(
        audience,
        E.SLA_PROXIMO_A_VENCER,
        people,
        title="SLA próximo a vencer",
        message=f"El ticket {_label(ticket)} está próximo a vencer su SLA.",
        ticket=ticket,
    )

    # Quien lo sigue se entera también cuando el aviso fue a los Supervisores.
    if not technicians:
        _send(
            Audience.TECNICOS,
            E.SLA_PROXIMO_A_VENCER,
            [p for p in watchers_of(ticket) if p not in people],
            title="SLA próximo a vencer",
            message=f"El ticket {_label(ticket)} está próximo a vencer su SLA.",
            ticket=ticket,
        )


def notify_sla_breach(ticket: Ticket) -> None:
    """Avisa de que el ticket venció su SLA (RN-91): a los técnicos asignados y a los
    Supervisores responsables del grupo (o a todos si no hay ninguno)."""
    for audience, people in (
        (Audience.TECNICOS, _followers(ticket)),
        (Audience.SUPERVISORES, _supervisors_of(ticket)),
    ):
        _send(
            audience,
            E.SLA_VENCIDO,
            people,
            title="SLA vencido",
            message=f"El SLA del ticket {_label(ticket)} venció.",
            ticket=ticket,
        )


def notify_response_overdue(ticket: Ticket) -> None:
    """Avisa de que el ticket sigue sin respuesta pasado su plazo (RN-286): a los mismos que
    el SLA vencido."""
    for audience, people in (
        (Audience.TECNICOS, _followers(ticket)),
        (Audience.SUPERVISORES, _supervisors_of(ticket)),
    ):
        _send(
            audience,
            E.SLA_RESPUESTA_VENCIDA,
            people,
            title="Primera respuesta vencida",
            message=f"El ticket {_label(ticket)} sigue sin respuesta y su plazo venció.",
            ticket=ticket,
        )


def notify_ticket_mention(ticket: Ticket, actor: User, people: list[User]) -> list[User]:
    """Avisa a quien nombra una nota interna (RN-288), sin copiar su texto. Devuelve a quiénes
    se avisó, para no avisarles además de la nota."""
    people = _others(people, actor)

    if not is_enabled(E.TICKET_MENCION, Audience.PROYECTO):
        return []

    _send(
        Audience.PROYECTO,
        E.TICKET_MENCION,
        people,
        title="Te mencionaron",
        message=f"{_name(actor)} te mencionó en el ticket {_label(ticket)}.",
        ticket=ticket,
    )

    return people


def notify_comment(
    ticket: Ticket, actor: User, *, internal: bool, mentioned: list[User] = ()
) -> None:
    """Avisa de un comentario nuevo (RF-068), sin copiar su texto.

    - Nota interna: solo a los técnicos asignados.
    - Comentario público del personal: a los solicitantes.
    - Comentario público de un solicitante: a los técnicos asignados.
    """
    label = _label(ticket)

    if internal:
        _send(
            Audience.TECNICOS,
            E.NOTA_INTERNA,
            [p for p in _others(_followers(ticket), actor) if p not in mentioned],
            title="Nota interna",
            message=f"{_name(actor)} escribió una nota interna en el ticket {label}.",
            ticket=ticket,
        )
    elif _is_staff(actor):
        _send(
            Audience.SOLICITANTES,
            E.COMENTARIO_PUBLICO,
            _others(_requesters(ticket), actor),
            title="Nueva respuesta",
            message=f"{_name(actor)} respondió en el ticket {label}.",
            ticket=ticket,
        )
    else:
        _send(
            Audience.TECNICOS,
            E.COMENTARIO_PUBLICO,
            _others(_followers(ticket), actor),
            title="Respuesta del solicitante",
            message=f"{_name(actor)} comentó en el ticket {label}.",
            ticket=ticket,
        )


# --- Carga alta (RN-287) ------------------------------------------------------


def notify_high_load(person: User, active: int) -> None:
    """A la persona y a los Supervisores de sus grupos (o a todos si no hay ninguno)."""
    supervisors = [
        designation.supervisor
        for membership in db.session.scalars(
            db.select(UsuarioGrupo).where(
                UsuarioGrupo.usuario_id == person.id, UsuarioGrupo.fecha_fin.is_(None)
            )
        )
        if membership.grupo.activo
        for designation in membership.grupo.supervisores_vigentes
        if designation.supervisor.is_active
    ] or _active_people(RoleCode.SUPERVISOR)
    tickets = "ticket activo" if active == 1 else "tickets activos"

    _send(
        Audience.TECNICOS,
        E.CARGA_ALTA,
        [person],
        title="Tienes carga alta",
        message=f"Tienes {active} {tickets}.",
    )
    _send(
        Audience.SUPERVISORES,
        E.CARGA_ALTA,
        [supervisor for supervisor in supervisors if supervisor.id != person.id],
        title="Carga alta en el equipo",
        message=f"{_name(person)} tiene {active} {tickets}.",
    )


# --- Respaldos (RN-285) -------------------------------------------------------


def notify_backup_failed(error: str) -> None:
    """A los Administradores. El motivo es el mismo que queda en la auditoría."""
    _send(
        Audience.ADMINISTRADORES,
        E.RESPALDO_FALLIDO,
        _active_people(RoleCode.ADMINISTRADOR),
        title="Falló el respaldo automático",
        message=f"No se creó el respaldo de hoy. {error}"[:MAX_MESSAGE_LENGTH],
    )


# --- Activos (RN-189) ---------------------------------------------------------


def notify_assets_life_over(assets: list[Activo]) -> None:
    """Avisa de los activos que cumplieron su vida útil estimada."""
    asset = assets[0]
    _send_about_assets(
        assets,
        E.ACTIVO_VIDA_UTIL_CUMPLIDA,
        title="Vida útil cumplida",
        one=(
            f"{asset.codigo} ({asset.descripcion_corta}) cumplió su vida útil estimada el "
            f"{_day(asset.fin_vida_util)}: conviene revisar su reemplazo."
        ),
        many=f"{len(assets)} activos cumplieron su vida útil estimada: {_codes(assets)}.",
    )


def notify_assets_warranty_due(assets: list[Activo]) -> None:
    """Avisa de los activos cuya garantía está por terminar."""
    asset = assets[0]
    _send_about_assets(
        assets,
        E.ACTIVO_GARANTIA_POR_VENCER,
        title="Garantía por vencer",
        one=(
            f"La garantía de {asset.codigo} ({asset.descripcion_corta}) termina el "
            f"{_day(asset.fecha_fin_garantia)}."
        ),
        many=f"La garantía de {len(assets)} activos está por terminar: {_codes(assets)}.",
    )


def _send_about_assets(
    assets: list[Activo], event: NotificationEvent, *, title: str, one: str, many: str
) -> None:
    """Un solo aviso por persona, aunque sean muchos activos: importar un inventario
    antiguo no puede llenar la campana de nadie."""
    alone = len(assets) == 1

    for audience, role in (
        (Audience.SUPERVISORES, RoleCode.SUPERVISOR),
        (Audience.ADMINISTRADORES, RoleCode.ADMINISTRADOR),
    ):
        _send(
            audience,
            event,
            _active_people(role),
            title=title,
            message=one if alone else many,
            asset=assets[0] if alone else None,
        )


# Cuántos códigos se nombran en un aviso de varios activos o tareas.
_NAMED_ITEMS = 3


def _codes(items: list) -> str:
    named = ", ".join(item.codigo for item in items[:_NAMED_ITEMS])
    rest = len(items) - _NAMED_ITEMS

    return f"{named} y {rest} más" if rest > 0 else named


def _day(value: date) -> str:
    return value.strftime("%d-%m-%Y")


# --- Ausencias (RN-227) --------------------------------------------------------


def notify_absence(
    absence: Ausencia, actor: User, *, title: str, own: str, team: str | None
) -> None:
    """Avisa a la persona, si lo hizo otra (`own`), y a los Supervisores de sus grupos (`team`,
    `None` si no les cambia nada). Nunca dice el motivo: es reservado."""
    person = absence.usuario
    words = {"actor": _name(actor), "name": _name(person), "period": absence.periodo.text}

    _send(
        Audience.AUSENTE,
        E.AUSENCIA,
        _others([person], actor),
        title=title,
        message=own.format(**words),
    )

    if team is None:
        return

    supervisors = {
        designation.supervisor_id: designation.supervisor
        for membership in person.membresias_vigentes
        if membership.grupo.activo
        for designation in membership.grupo.supervisores_vigentes
        if is_responsible_supervisor(designation.supervisor, membership.grupo)
    }
    _send(
        Audience.SUPERVISORES,
        E.AUSENCIA,
        _others(list(supervisors.values()), actor),
        title=title,
        message=team.format(**words),
    )


# --- Tareas (RN-195 y RN-197) -------------------------------------------------


def notify_task_assigned(task: Tarea, actor: User, people: list[User]) -> None:
    _send_about_task(
        task,
        E.TAREA_ASIGNADA,
        _others(people, actor),
        title="Tarea asignada",
        message=f"{_name(actor)} te asignó la tarea {_task_label(task)}.",
    )


def notify_tasks_assigned(tasks: list[Tarea], actor: User, person: User) -> None:
    """Un solo aviso a quien recibe las tareas de otra persona."""
    if len(tasks) == 1:
        notify_task_assigned(tasks[0], actor, [person])
    elif tasks:
        _send(
            Audience.PROYECTO,
            E.TAREA_ASIGNADA,
            _others([person], actor),
            title="Tareas asignadas",
            message=(
                f"{_name(actor)} te asignó {len(tasks)} tareas del proyecto "
                f"{tasks[0].proyecto.codigo}: {_codes(tasks)}."
            ),
        )


def notify_task_mention(task: Tarea, actor: User, people: list[User]) -> None:
    _send_about_task(
        task,
        E.TAREA_MENCION,
        _others(people, actor),
        title="Te mencionaron",
        message=f"{_name(actor)} te mencionó en la tarea {_task_label(task)}.",
    )


def notify_task_comment(task: Tarea, actor: User, followers: list[User]) -> None:
    _send_about_task(
        task,
        E.TAREA_COMENTARIO,
        _others(followers, actor),
        title="Comentario en una tarea",
        message=f"{_name(actor)} comentó en la tarea {_task_label(task)}.",
    )


def notify_task_state(task: Tarea, actor: User, followers: list[User]) -> None:
    _send_about_task(
        task,
        E.TAREA_ESTADO_CAMBIADO,
        _others(followers, actor),
        title="Cambio de estado",
        message=f"La tarea {_task_label(task)} pasó a «{task.estado.nombre}».",
    )


def notify_tasks_state(followed: dict[User, list[Tarea]], actor: User) -> None:
    """Varias tareas de un proyecto pasaron juntas a un mismo estado: un solo aviso por persona
    con las que sigue."""
    for person, own in followed.items():
        if len(own) == 1:
            notify_task_state(own[0], actor, [person])
            continue

        _send(
            Audience.PROYECTO,
            E.TAREA_ESTADO_CAMBIADO,
            _others(_viewers(own[0], [person]), actor),
            title="Cambio de estado",
            message=(
                f"{len(own)} tareas del proyecto {own[0].proyecto.codigo} pasaron a "
                f"«{own[0].estado.nombre}»: {_codes(own)}."
            ),
        )


def notify_tasks_due(tasks: list[Tarea], *, overdue: bool) -> None:
    """Las tareas que vencen o ya vencieron: un solo aviso por persona con todas las suyas. Una
    sin responsable se avisa a los Responsables de su proyecto o a los técnicos de su ticket."""
    due: dict[User, list[Tarea]] = {}

    for task in tasks:
        people = [a.usuario for a in task.responsables_vigentes] or _in_charge(task)

        for person in _viewers(task, people):
            due.setdefault(person, []).append(task)

    for person, own in due.items():
        task = own[0]

        if len(own) > 1:
            verb = "vencieron sin terminar" if overdue else "vencen pronto"
            message = f"{len(own)} tareas {verb}: {_codes(own)}."
        elif overdue:
            message = f"La tarea {_task_label(task)} venció el {_day(task.fecha_fin)} sin terminar."
        else:
            message = f"La tarea {_task_label(task)} vence el {_day(task.fecha_fin)}."

        _send(
            Audience.PROYECTO,
            E.TAREA_VENCIDA if overdue else E.TAREA_POR_VENCER,
            [person],
            title=_DUE_TITLES[overdue, len(own) > 1],
            message=message,
            **(_about(task) if len(own) == 1 else {}),
        )


def rule_notice_people(task: Tarea, people: list[User], cause_id: int | None) -> list[User]:
    """A quiénes de `people` les llegaría el aviso de una regla. Nadie, si el Administrador lo
    apagó."""
    if not is_enabled(E.AVISO_DE_REGLA, Audience.PROYECTO):
        return []

    return [person for person in _viewers(task, people) if person.id != cause_id]


def notify_rule(rule: str, what: str, tasks: list[Tarea], person: User) -> None:
    """Lo que una regla pide avisar: a cada persona, uno solo por regla. `what` es lo que pasó con
    la tarea: «venció sin terminar»."""
    one = len(tasks) == 1
    _send(
        Audience.PROYECTO,
        E.AVISO_DE_REGLA,
        [person],
        title=_short(rule),
        message=(
            f"La tarea {_task_label(tasks[0])} {what}."
            if one
            else f"{len(tasks)} tareas del proyecto {tasks[0].proyecto.codigo}: {_codes(tasks)}."
        ),
        **(_about(tasks[0]) if one else {"project": tasks[0].proyecto}),
    )


def _in_charge(task: Tarea) -> list[User]:
    if task.ticket is not None:
        return _technicians(task.ticket)

    return [m.usuario for m in task.proyecto.miembros_vigentes if m.es_responsable]


_DUE_TITLES = {
    (False, False): "Tarea por vencer",
    (False, True): "Tareas por vencer",
    (True, False): "Tarea vencida",
    (True, True): "Tareas vencidas",
}


def _send_about_task(task: Tarea, event, people: list[User], **notice) -> None:
    _send(Audience.PROYECTO, event, _viewers(task, people), **_about(task), **notice)


def _about(task: Tarea) -> dict:
    """De qué trata el aviso. El de una tarea de un ticket abre su ticket."""
    return {"task": task, "ticket": task.ticket}


def _viewers(task: Tarea, people: list[User]) -> list[User]:
    """Quien salió del proyecto puede seguir una tarea en la base de datos, pero ya no la ve."""
    if task.ticket is not None:
        return [user for user in people if can_manage_ticket_tasks(user)]

    return [user for user in people if can_view_project(user, task.proyecto)]


def _task_label(task: Tarea) -> str:
    where = "" if task.ticket is None else f" del ticket #{task.ticket.public_id}"

    return f"{task.codigo} «{_short(task.titulo)}»{where}"


# --- Errores escalados y versiones (RN-218 a RN-220) --------------------------


def notify_error_reported(report: ErrorEscalado, actor: User) -> None:
    """A quienes gestionan el proyecto: alguien tiene que revisarlo."""
    project = report.proyecto
    _send(
        Audience.PROYECTO,
        E.ERROR_RECIBIDO,
        _others([m.usuario for m in project.miembros_vigentes if m.es_responsable], actor),
        title="Error por revisar",
        message=(
            f"{_name(actor)} escaló a «{_short(project.nombre)}» un error desde el ticket "
            f"#{report.ticket.public_id}: «{_short(report.titulo)}»."
        ),
        project=project,
    )


def notify_status_pending(project: Proyecto) -> None:
    """A sus Responsables, que pueden publicarlo: en un proyecto de equipo no basta el papel."""
    _send(
        Audience.PROYECTO,
        E.ESTADO_POR_PUBLICAR,
        [
            m.usuario
            for m in project.miembros_vigentes
            if m.es_responsable and can_manage_project(m.usuario, project)
        ],
        title="Cuenta cómo va el proyecto",
        message=(
            f"«{_short(project.nombre)}» lleva una semana o más sin novedades de su estado. "
            "Basta una frase."
        ),
        project=project,
    )


def notify_raid_assigned(item: RegistroRaid, actor: User, person: User) -> None:
    """A quien queda a cargo de un riesgo, un supuesto, un problema o una decisión (RN-248)."""
    _send(
        Audience.PROYECTO,
        E.RAID_ASIGNADO,
        _others([person], actor),
        title=f"Tienes a cargo: {item.nombre.lower()}",
        message=(
            f"{_name(actor)} te dejó a cargo de «{_short(item.titulo)}» en el proyecto "
            f"«{_short(item.proyecto.nombre)}»."
        ),
        project=item.proyecto,
    )


def notify_raid_reviews(items: list[RegistroRaid]) -> None:
    """Llegó el día de revisarlos: un aviso por persona y proyecto. Lo que no tiene a nadie a cargo
    se avisa a los Responsables del proyecto (RN-249)."""
    due: dict[tuple[User, Proyecto], list[RegistroRaid]] = {}

    for item in items:
        project = item.proyecto
        people = [item.responsable] if item.responsable else []
        people = [user for user in people if user.activo and can_view_project(user, project)] or [
            member.usuario for member in project.miembros_vigentes if member.es_responsable
        ]

        for person in people:
            due.setdefault((person, project), []).append(item)

    for (person, project), own in due.items():
        where = f"en el proyecto «{_short(project.nombre)}»"
        _send(
            Audience.PROYECTO,
            E.RAID_POR_REVISAR,
            [person],
            title="Por revisar",
            message=(
                f"Toca revisar «{_short(own[0].titulo)}» {where}."
                if len(own) == 1
                else f"Hay {len(own)} riesgos, problemas o decisiones por revisar {where}."
            ),
            project=project,
        )


def notify_error_reviewed(report: ErrorEscalado, actor: User) -> None:
    """A quien lo escaló. El motivo de un rechazo se lee en el ticket."""
    result = (
        f"aceptó: es la tarea {report.tarea.codigo}" if report.tarea is not None else "rechazó"
    )
    _send(
        Audience.PROYECTO,
        E.ERROR_REVISADO,
        _others([report.escalado_por], actor),
        title="Error aceptado" if report.tarea is not None else "Error rechazado",
        message=(
            f"El error que escalaste desde el ticket {_label(report.ticket)} se {result}."
        ),
        ticket=report.ticket,
    )


def notify_fix_released(tickets: list[Ticket], actor: User) -> None:
    """A los técnicos de cada ticket que sigue abierto. No nombra el proyecto: pueden no verlo."""
    for ticket in tickets:
        if ticket.estado.codigo not in (RESOLVED_STATE, CLOSED_STATE):
            _send(
                Audience.TECNICOS,
                E.VERSION_PUBLICADA,
                _others(_followers(ticket), actor),
                title="Corrección publicada",
                message=(
                    f"Ya se publicó lo que se hizo por el ticket {_label(ticket)}: revisa si se "
                    "puede resolver."
                ),
                ticket=ticket,
            )


# --- Piezas comunes -----------------------------------------------------------


def _send(
    audience: Audience,
    event: NotificationEvent,
    people: list[User],
    **notice,
) -> None:
    """El único camino de envío: respeta lo que el Administrador haya apagado."""
    if is_enabled(event, audience):
        notify_many(people, event, **notice)


def _requesters(ticket: Ticket) -> list[User]:
    return [participation.solicitante for participation in ticket.solicitantes_vigentes]


def _technicians(ticket: Ticket) -> list[User]:
    return [assignment.tecnico for assignment in ticket.tecnicos_vigentes]


def _followers(ticket: Ticket) -> list[User]:
    """Los técnicos asignados y quienes siguen el ticket (RN-289): reciben lo mismo."""
    technicians = _technicians(ticket)

    return technicians + [p for p in watchers_of(ticket) if p not in technicians]


def _supervisors_of(ticket: Ticket) -> list[User]:
    """Los Supervisores responsables del grupo del ticket que están activos; si no hay
    ninguno (o el ticket no tiene grupo), todos los Supervisores activos."""
    if ticket.grupo is not None:
        responsible = [
            designation.supervisor
            for designation in ticket.grupo.supervisores_vigentes
            if designation.supervisor.is_active
        ]

        if responsible:
            return responsible

    return _active_people(RoleCode.SUPERVISOR)


def _active_people(role: RoleCode) -> list[User]:
    return list(
        db.session.scalars(
            db.select(User)
            .join(Role, Role.id == User.rol_id)
            .where(Role.codigo == role.value, User.activo.is_(True))
            .order_by(User.id)
        )
    )


def _others(people: list[User], actor: User | SystemActor | None) -> list[User]:
    """Las personas menos quien hizo el cambio: lo está viendo en la pantalla. Nadie se excluye si
    fue el sistema por su cuenta; con una regla, quien la puso en marcha."""
    if isinstance(actor, SystemActor):
        done_by = actor.cause_id
    else:
        done_by = None if actor is None else actor.id

    return [person for person in people if person.id != done_by]


def _is_staff(user: User) -> bool:
    return user.rol.codigo in _STAFF_ROLE_CODES


def _name(user: User | SystemActor) -> str:
    if isinstance(user, SystemActor):
        return user.name

    return f"{user.nombre} {user.apellido}".strip()


def _label(ticket: Ticket) -> str:
    return f"#{ticket.public_id} «{_short(ticket.titulo)}»"


def _short(title: str) -> str:
    if len(title) <= _TITLE_LENGTH:
        return title

    return title[: _TITLE_LENGTH - 1].rstrip() + "…"
