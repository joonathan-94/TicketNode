from datetime import date, datetime
from enum import StrEnum

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Identity,
    Index,
    Integer,
    String,
    UniqueConstraint,
    event,
    false,
    func,
    text,
    true,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from ..extensions import db
from ._modification import ModificationMixin
from .proyecto import TaskCategory

MAX_RULE_NAME_LENGTH = 80


class RuleEvent(StrEnum):
    """Lo que pone en marcha una regla: una lista cerrada (docs/06, RN-250)."""

    CATEGORIA = "CATEGORIA"
    ASIGNADA = "ASIGNADA"
    VENCIDA = "VENCIDA"
    DESDE_TICKET = "DESDE_TICKET"


class RuleSprint(StrEnum):
    EN_CURSO = "EN_CURSO"
    PROXIMO = "PROXIMO"


class RuleNotice(StrEnum):
    """A quién avisa una regla."""

    RESPONSABLES = "RESPONSABLES"
    SEGUIDORES = "SEGUIDORES"
    GESTION = "GESTION"


def _in(column: str, codes: type[StrEnum]) -> str:
    return f"{column} IN (" + ", ".join(f"'{code.value}'" for code in codes) + ")"


def _of_project(column: str, table: str, name: str) -> ForeignKeyConstraint:
    return ForeignKeyConstraint(
        ["proyecto_id", column],
        [f"{table}.proyecto_id", f"{table}.id"],
        name=f"fk_automatizaciones_{name}",
        ondelete="RESTRICT",
    )


class Automatizacion(ModificationMixin, db.Model):
    """Una regla de un proyecto: cuando pasa algo con una tarea que cumple unas condiciones, TicketNode
    hace lo que diga (docs/06, RN-250 a RN-254; docs/09, 13 ter.18).

    Cada condición y cada acción es una columna: la base de datos garantiza que el estado o la
    etiqueta son del mismo proyecto. Las vacías no cuentan.
    """

    __tablename__ = "automatizaciones"
    __table_args__ = (
        CheckConstraint("nombre ~ '\\S'", name="ck_automatizaciones_nombre_no_vacio"),
        CheckConstraint(_in("evento", RuleEvent), name="ck_automatizaciones_evento"),
        CheckConstraint(
            f"(evento = 'CATEGORIA') = (categoria IS NOT NULL) AND ({_in('categoria', TaskCategory)})",
            name="ck_automatizaciones_categoria",
        ),
        # El valor de un campo es una opción, una persona o, sin ninguna, la casilla marcada.
        CheckConstraint(
            "num_nonnulls(condicion_opcion_id, condicion_persona_id) <= "
            "num_nonnulls(condicion_campo_id)",
            name="ck_automatizaciones_condicion_campo",
        ),
        CheckConstraint(_in("accion_sprint", RuleSprint), name="ck_automatizaciones_sprint"),
        CheckConstraint(_in("accion_aviso", RuleNotice), name="ck_automatizaciones_aviso"),
        CheckConstraint(
            "num_nonnulls(accion_etiqueta_id, accion_sprint, accion_responsable_id, "
            "accion_estado_id, accion_aviso) >= 1",
            name="ck_automatizaciones_alguna_accion",
        ),
        CheckConstraint(
            "encendida = (encendida_desde IS NOT NULL) AND (activo OR NOT encendida)",
            name="ck_automatizaciones_encendida",
        ),
        CheckConstraint("version >= 1", name="ck_automatizaciones_version_gte_1"),
        _of_project("condicion_etiqueta_id", "etiquetas", "condicion_etiqueta"),
        _of_project("condicion_campo_id", "campos_personalizados", "condicion_campo"),
        ForeignKeyConstraint(
            ["condicion_campo_id", "condicion_opcion_id"],
            ["opciones_campo.campo_id", "opciones_campo.id"],
            name="fk_automatizaciones_condicion_opcion",
            ondelete="RESTRICT",
        ),
        _of_project("accion_etiqueta_id", "etiquetas", "accion_etiqueta"),
        _of_project("accion_estado_id", "estados_tarea_proyecto", "accion_estado"),
        # Para que sus ejecuciones sean de una regla de este proyecto.
        UniqueConstraint("proyecto_id", "id", name="uq_automatizaciones_proyecto_id_id"),
        Index(
            "uq_automatizaciones_nombre_lower",
            "proyecto_id",
            text("lower(nombre)"),
            unique=True,
            postgresql_where=text("activo"),
        ),
        # Lo que se busca con cada cambio de una tarea.
        Index(
            "ix_automatizaciones_encendidas",
            "proyecto_id",
            "evento",
            postgresql_where=text("encendida"),
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    proyecto_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("proyectos.id", ondelete="RESTRICT"), nullable=False
    )
    nombre: Mapped[str] = mapped_column(String(MAX_RULE_NAME_LENGTH), nullable=False)

    evento: Mapped[str] = mapped_column(String(20), nullable=False)
    # A cuál pasa la tarea, si el evento es ese.
    categoria: Mapped[str | None] = mapped_column(String(20), nullable=True)

    condicion_tipo_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("tipos_tarea.id", ondelete="RESTRICT"), nullable=True
    )
    condicion_prioridad_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("prioridades.id", ondelete="RESTRICT"), nullable=True
    )
    condicion_etiqueta_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    condicion_campo_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    condicion_opcion_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    condicion_persona_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("usuarios.id", ondelete="RESTRICT"), nullable=True
    )

    accion_etiqueta_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    accion_sprint: Mapped[str | None] = mapped_column(String(20), nullable=True)
    accion_responsable_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("usuarios.id", ondelete="RESTRICT"), nullable=True
    )
    accion_estado_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    accion_aviso: Mapped[str | None] = mapped_column(String(20), nullable=True)

    encendida: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=false()
    )
    # Lo que venció antes de encenderla o de cambiarla no la pone en marcha.
    encendida_desde: Mapped[date | None] = mapped_column(Date, nullable=True)
    # En falso, se quitó: sus ejecuciones se conservan.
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
    condicion_tipo = relationship("TipoTarea")
    condicion_prioridad = relationship("Prioridad")
    condicion_persona = relationship("User", foreign_keys=[condicion_persona_id])
    accion_responsable = relationship("User", foreign_keys=[accion_responsable_id])
    condicion_etiqueta = relationship(
        "Etiqueta",
        primaryjoin="foreign(Automatizacion.condicion_etiqueta_id) == Etiqueta.id",
        viewonly=True,
    )
    condicion_campo = relationship(
        "CampoPersonalizado",
        primaryjoin="foreign(Automatizacion.condicion_campo_id) == CampoPersonalizado.id",
        viewonly=True,
    )
    condicion_opcion = relationship(
        "OpcionCampo",
        primaryjoin="foreign(Automatizacion.condicion_opcion_id) == OpcionCampo.id",
        viewonly=True,
    )
    accion_etiqueta = relationship(
        "Etiqueta",
        primaryjoin="foreign(Automatizacion.accion_etiqueta_id) == Etiqueta.id",
        viewonly=True,
    )
    accion_estado = relationship(
        "EstadoTareaProyecto",
        primaryjoin="foreign(Automatizacion.accion_estado_id) == EstadoTareaProyecto.id",
        viewonly=True,
    )


class RuleRunImmutableError(Exception):
    """Se intentó modificar o eliminar una ejecución."""


class EjecucionAutomatizacion(db.Model):
    """Una vez que una regla actuó sobre una tarea: qué hizo, qué no y por qué. De solo añadir."""

    __tablename__ = "ejecuciones_automatizacion"
    __table_args__ = (
        ForeignKeyConstraint(
            ["proyecto_id", "automatizacion_id"],
            ["automatizaciones.proyecto_id", "automatizaciones.id"],
            name="fk_ejecuciones_automatizacion_regla_del_proyecto",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["proyecto_id", "tarea_id"],
            ["tareas.proyecto_id", "tareas.id"],
            name="fk_ejecuciones_automatizacion_tarea_del_proyecto",
            ondelete="RESTRICT",
        ),
        Index("ix_ejecuciones_automatizacion_regla", "automatizacion_id", "id"),
        Index("ix_ejecuciones_automatizacion_tarea_id", "tarea_id"),
        # Una tarea vencida pone en marcha cada regla una sola vez por cada fecha de término.
        Index(
            "uq_ejecuciones_automatizacion_vencida",
            "automatizacion_id",
            "tarea_id",
            "fecha_vencida",
            unique=True,
            postgresql_where=text("fecha_vencida IS NOT NULL"),
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    proyecto_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    automatizacion_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    tarea_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    fecha_hora: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    # Quien hizo el cambio que la puso en marcha; nadie, si venció o si la creó una que se repite.
    usuario_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("usuarios.id", ondelete="RESTRICT"), nullable=True
    )
    fecha_vencida: Mapped[date | None] = mapped_column(Date, nullable=True)
    # Lo que hizo, en frases, y lo que no: pares de qué era y por qué.
    hecho: Mapped[list] = mapped_column(JSONB, nullable=False)
    omitido: Mapped[list] = mapped_column(JSONB, nullable=False)

    regla = relationship(
        "Automatizacion",
        primaryjoin="foreign(EjecucionAutomatizacion.automatizacion_id) == Automatizacion.id",
        viewonly=True,
    )
    tarea = relationship(
        "Tarea",
        primaryjoin="foreign(EjecucionAutomatizacion.tarea_id) == Tarea.id",
        viewonly=True,
    )
    usuario = relationship("User")


@event.listens_for(EjecucionAutomatizacion, "before_update")
@event.listens_for(EjecucionAutomatizacion, "before_delete")
def _reject_run_changes(mapper, connection, target):
    raise RuleRunImmutableError("Las ejecuciones de una regla no pueden modificarse ni eliminarse.")
