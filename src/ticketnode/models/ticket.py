from datetime import date, datetime
from enum import StrEnum

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Computed,
    Date,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    Integer,
    Sequence,
    SmallInteger,
    String,
    Text,
    false,
    func,
    text,
    true,
)
from sqlalchemy.dialects.postgresql import JSONB, TSVECTOR
from sqlalchemy.orm import Mapped, mapped_column, relationship

from ..extensions import db
from ..search import indexed_text_sql

# Secuencia de PostgreSQL que genera el identificador público. Es segura ante
# concurrencia: dos tickets creados a la vez nunca reciben el mismo número.
# El valor se guarda como texto (docs/09, 5.3) para poder cambiar de formato
# en el futuro sin tocar la clave primaria.
PUBLIC_ID_SEQUENCE = Sequence("tickets_public_id_seq", metadata=db.metadata)

MAX_TITLE_LENGTH = 200

# Límite de la descripción al crear un ticket (docs/11, UI-004). La columna es
# TEXT: el tope lo aplica la aplicación, no la base de datos.
MAX_DESCRIPTION_LENGTH = 2000


class TicketKind(StrEnum):
    """Qué pide el ticket (docs/06, RN-297). Son dos y fijos: no es un catálogo."""

    INCIDENTE = "INCIDENTE"
    REQUERIMIENTO = "REQUERIMIENTO"

    @property
    def label(self) -> str:
        return self.value.capitalize()


KIND_CHOICES = tuple((kind.value, kind.label) for kind in TicketKind)


# Los niveles de impacto y urgencia (docs/06, RN-298): fijos, de menor a mayor.
IMPACT_LABELS = {
    1: "Bajo: una persona",
    2: "Medio: un equipo o área",
    3: "Alto: gran parte de la organización",
}
URGENCY_LABELS = {
    1: "Baja: puede esperar",
    2: "Media: dificulta el trabajo",
    3: "Alta: impide trabajar",
}


class Ticket(db.Model):
    """Entidad central del dominio (docs/09, sección 13).

    El impacto y la urgencia son opcionales. Los solicitantes y los técnicos no son columnas de esta
    tabla sino asociaciones temporales (`tickets_solicitantes` y
    `tickets_tecnicos`).
    """

    __tablename__ = "tickets"
    __table_args__ = (
        # Un solo ticket por programación y fecha (RN-290).
        Index(
            "uq_tickets_recurrente_ocurrencia",
            "recurrente_id",
            "fecha_ocurrencia",
            unique=True,
            postgresql_where=text("recurrente_id IS NOT NULL"),
        ),
        CheckConstraint(
            "tipo IN ('INCIDENTE', 'REQUERIMIENTO')",
            name="ck_tickets_tipo",
        ),
        CheckConstraint("impacto BETWEEN 1 AND 3", name="ck_tickets_impacto"),
        CheckConstraint("urgencia BETWEEN 1 AND 3", name="ck_tickets_urgencia"),
        CheckConstraint(
            "version >= 1",
            name="ck_tickets_version_gte_1",
        ),
        # Los dos datos del cierre van siempre juntos. Que un ticket en
        # estado CERRADO los tenga lo garantiza el servicio de cierre: la
        # base no puede comprobarlo porque depende del código del estado.
        CheckConstraint(
            "(fecha_cierre IS NULL) = (motivo_cierre_id IS NULL)",
            name="ck_tickets_cierre_coherente",
        ),
        CheckConstraint(
            "NOT cerrado_automaticamente "
            "OR cerrado_por_usuario_id IS NULL",
            name="ck_tickets_cierre_automatico_sin_usuario",
        ),
        Index("ix_tickets_estado_id", "estado_id"),
        Index("ix_tickets_prioridad_id", "prioridad_id"),
        Index("ix_tickets_categoria_id", "categoria_id"),
        Index("ix_tickets_ubicacion_id", "ubicacion_id"),
        Index("ix_tickets_fecha_creacion", "fecha_creacion"),
        Index("ix_tickets_fecha_cierre", "fecha_cierre"),
        Index("ix_tickets_creado_por_usuario_id", "creado_por_usuario_id"),
        Index("ix_tickets_grupo_id", "grupo_id"),
    )

    id: Mapped[int] = mapped_column(
        BigInteger,
        Identity(),
        primary_key=True,
    )

    public_id: Mapped[str] = mapped_column(
        String,
        nullable=False,
        unique=True,
        server_default=text("nextval('tickets_public_id_seq')::text"),
    )

    titulo: Mapped[str] = mapped_column(
        String(MAX_TITLE_LENGTH),
        nullable=False,
    )

    descripcion: Mapped[str] = mapped_column(
        Text,
        nullable=False,
    )

    # Creador original: no cambia aunque cambien los solicitantes.
    creado_por_usuario_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("usuarios.id", ondelete="RESTRICT"),
        nullable=False,
    )

    tipo: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default=TicketKind.INCIDENTE.value,
        server_default=TicketKind.INCIDENTE.value,
    )

    categoria_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("categorias.id", ondelete="RESTRICT"),
        nullable=False,
    )

    prioridad_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("prioridades.id", ondelete="RESTRICT"),
        nullable=False,
    )

    # Opcionales: solo sirven para sugerir una prioridad.
    impacto: Mapped[int | None] = mapped_column(SmallInteger, nullable=True)
    urgencia: Mapped[int | None] = mapped_column(SmallInteger, nullable=True)

    # Del formulario de requerimiento con que se creó, y lo respondido (RN-300).
    formulario_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey(
            "formularios_requerimiento.id", ondelete="RESTRICT", name="fk_tickets_formulario_id"
        ),
        nullable=True,
    )
    datos_formulario: Mapped[list | None] = mapped_column(JSONB, nullable=True)

    estado_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("estados.id", ondelete="RESTRICT"),
        nullable=False,
    )

    ubicacion_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("ubicaciones.id", ondelete="RESTRICT"),
        nullable=True,
    )

    # Grupo de atención (opcional): organiza, no limita quién puede actuar.
    grupo_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("grupos.id", ondelete="RESTRICT"),
        nullable=True,
    )

    resolucion: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
    )

    # Solo para buscar (RN-271): la calcula la base de datos y no se carga al leer un ticket.
    vector_busqueda: Mapped[str] = mapped_column(
        TSVECTOR,
        Computed(
            f"{indexed_text_sql('titulo', 'A')} || "
            + f"{indexed_text_sql('descripcion', 'B')} || "
            + indexed_text_sql("coalesce(resolucion, '')", "C"),
            persisted=True,
        ),
        deferred=True,
    )

    fecha_creacion: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    fecha_modificacion: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    usuario_modificacion_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("usuarios.id", ondelete="RESTRICT"),
        nullable=True,
    )

    fecha_resolucion: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    fecha_cierre: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    # NULL si el cierre fue automático.
    cerrado_por_usuario_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("usuarios.id", ondelete="RESTRICT"),
        nullable=True,
    )

    motivo_cierre_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("motivos_cierre.id", ondelete="RESTRICT"),
        nullable=True,
    )

    cerrado_automaticamente: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default=false(),
    )

    # Control optimista de concurrencia: sube con cada actualización
    # relevante para detectar ediciones simultáneas.
    # De qué ticket programado salió, y por qué fecha.
    recurrente_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("tickets_recurrentes.id", ondelete="RESTRICT", name="fk_tickets_recurrente_id"),
        nullable=True,
    )
    fecha_ocurrencia: Mapped[date | None] = mapped_column(Date, nullable=True)

    version: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=1,
        server_default="1",
    )

    # Desactivación lógica excepcional; no equivale a un ticket cerrado.
    activo: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=True,
        server_default=true(),
    )

    fecha_desactivacion: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    usuario_desactivacion_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("usuarios.id", ondelete="RESTRICT"),
        nullable=True,
    )

    @property
    def fecha_actualizacion(self) -> datetime:
        """Última modificación; la fecha de creación si nunca se modificó."""
        return self.fecha_modificacion or self.fecha_creacion

    @property
    def tipo_nombre(self) -> str:
        return TicketKind(self.tipo).label

    @property
    def impacto_nombre(self) -> str | None:
        return IMPACT_LABELS.get(self.impacto)

    @property
    def urgencia_nombre(self) -> str | None:
        return URGENCY_LABELS.get(self.urgencia)

    creado_por = relationship("User", foreign_keys=[creado_por_usuario_id])
    categoria = relationship("Categoria")
    prioridad = relationship("Prioridad")
    estado = relationship("Estado")
    motivo_cierre = relationship("MotivoCierre")
    ubicacion = relationship("Ubicacion")
    grupo = relationship("Grupo")
    solicitantes = relationship(
        "TicketRequester",
        back_populates="ticket",
        order_by="TicketRequester.id",
    )
    tecnicos = relationship(
        "TicketTechnician",
        back_populates="ticket",
        order_by="TicketTechnician.id",
    )

    @property
    def solicitantes_vigentes(self) -> list:
        """Participaciones actuales (las que no tienen `fecha_retiro`)."""
        return [r for r in self.solicitantes if r.fecha_retiro is None]

    @property
    def tecnicos_vigentes(self) -> list:
        """Asignaciones actuales (las que no tienen `fecha_desasignacion`)."""
        return [a for a in self.tecnicos if a.fecha_desasignacion is None]
