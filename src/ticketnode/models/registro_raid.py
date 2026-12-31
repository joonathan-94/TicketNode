from dataclasses import dataclass
from datetime import date, datetime
from enum import IntEnum, StrEnum

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    Integer,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from ..extensions import db
from ._modification import ModificationMixin

MAX_RAID_TITLE_LENGTH = 200
MAX_RAID_TEXT_LENGTH = 2000


class RaidType(StrEnum):
    RIESGO = "RIESGO"
    SUPUESTO = "SUPUESTO"
    PROBLEMA = "PROBLEMA"
    DECISION = "DECISION"


class RaidState(StrEnum):
    ABIERTO = "ABIERTO"
    OCURRIDO = "OCURRIDO"
    CONFIRMADO = "CONFIRMADO"
    RESUELTO = "RESUELTO"
    TOMADO = "TOMADO"
    DESCARTADO = "DESCARTADO"


@dataclass(frozen=True)
class RaidKind:
    """Cómo se habla de cada tipo: sus nombres, qué se pregunta y en qué puede quedar."""

    label: str
    plural: str
    icon: str
    about: str
    # La pregunta de `respuesta`.
    answer: str
    # El estado abierto y, detrás, en qué puede quedar.
    states: dict[RaidState, str]
    # Los tonos de los estados que no son grises.
    tones: dict[RaidState, str]

    @property
    def outcomes(self) -> dict[RaidState, str]:
        return {state: name for state, name in self.states.items() if state != RaidState.ABIERTO}


_S = RaidState

RAID_KINDS = {
    RaidType.RIESGO: RaidKind(
        "Riesgo",
        "Riesgos",
        "shield-exclamation",
        "Algo que podría pasar y afectar al proyecto.",
        "Qué haremos para evitarlo o reducirlo",
        {_S.ABIERTO: "Abierto", _S.OCURRIDO: "Ocurrió", _S.DESCARTADO: "Ya no es un riesgo"},
        {_S.ABIERTO: "blue", _S.OCURRIDO: "red"},
    ),
    RaidType.SUPUESTO: RaidKind(
        "Supuesto",
        "Supuestos",
        "question-circle",
        "Algo que damos por cierto sin haberlo comprobado.",
        "Cómo lo comprobaremos",
        {_S.ABIERTO: "Por comprobar", _S.CONFIRMADO: "Confirmado", _S.DESCARTADO: "No era cierto"},
        {_S.ABIERTO: "blue", _S.CONFIRMADO: "green"},
    ),
    RaidType.PROBLEMA: RaidKind(
        "Problema",
        "Problemas",
        "exclamation-octagon",
        "Algo que ya está pasando y hay que resolver.",
        "Cómo lo estamos resolviendo",
        {_S.ABIERTO: "Abierto", _S.RESUELTO: "Resuelto", _S.DESCARTADO: "Descartado"},
        {_S.ABIERTO: "blue", _S.RESUELTO: "green"},
    ),
    RaidType.DECISION: RaidKind(
        "Decisión",
        "Decisiones",
        "signpost-split",
        "Algo que el equipo decidió o tiene que decidir, y por qué.",
        "Por qué, y qué otras opciones había",
        {_S.ABIERTO: "Por tomar", _S.TOMADO: "Tomada", _S.DESCARTADO: "Descartada"},
        {_S.ABIERTO: "blue", _S.TOMADO: "green"},
    ),
}


class RaidLevel(IntEnum):
    """Los tres niveles de la probabilidad, del impacto y de lo que resulta de las dos."""

    BAJO = 1
    MEDIO = 2
    ALTO = 3

    @property
    def label(self) -> str:
        return ("Bajo", "Medio", "Alto")[self - 1]

    @property
    def tone(self) -> str:
        return ("slate", "amber", "red")[self - 1]

    @property
    def icon(self) -> str:
        return ("arrow-down", "dash", "arrow-up")[self - 1]


PROBABILITY_LABELS = {1: "Baja", 2: "Media", 3: "Alta"}
IMPACT_LABELS = {level.value: level.label for level in RaidLevel}

# Con qué producto de probabilidad por impacto empieza cada nivel.
MEDIUM_FROM = 3
HIGH_FROM = 6

_VALID_STATES = " OR ".join(
    f"(tipo = '{kind.value}' AND estado IN ({', '.join(repr(s.value) for s in info.states)}))"
    for kind, info in RAID_KINDS.items()
)


class RegistroRaid(ModificationMixin, db.Model):
    """Un riesgo, un supuesto, un problema o una decisión de un proyecto (docs/06, RN-246 a RN-249;
    docs/09, 13 ter.17).

    El nivel de un riesgo no se guarda: sale de su probabilidad y su impacto. `respuesta` y
    `resultado` se preguntan distinto en cada tipo (`RAID_KINDS`).
    """

    __tablename__ = "registro_raid"
    __table_args__ = (
        UniqueConstraint("proyecto_id", "numero", name="uq_registro_raid_numero"),
        # Para que su historial pueda exigir «un elemento de este proyecto».
        UniqueConstraint("proyecto_id", "id", name="uq_registro_raid_proyecto_id_id"),
        CheckConstraint(_VALID_STATES, name="ck_registro_raid_estado"),
        CheckConstraint("numero >= 1", name="ck_registro_raid_numero"),
        CheckConstraint("titulo ~ '\\S'", name="ck_registro_raid_titulo_no_vacio"),
        CheckConstraint(
            "coalesce(detalle, 'x') ~ '\\S' AND coalesce(respuesta, 'x') ~ '\\S' "
            "AND coalesce(resultado, 'x') ~ '\\S'",
            name="ck_registro_raid_textos_no_vacios",
        ),
        # Un riesgo tiene las dos medidas; un problema ya ocurrió, así que solo su impacto.
        CheckConstraint(
            "(probabilidad IS NOT NULL) = (tipo = 'RIESGO') "
            "AND (impacto IS NOT NULL) = (tipo IN ('RIESGO', 'PROBLEMA')) "
            "AND coalesce(probabilidad, 1) BETWEEN 1 AND 3 AND coalesce(impacto, 1) BETWEEN 1 AND 3",
            name="ck_registro_raid_medidas",
        ),
        # Lo cerrado sabe quién y cuándo.
        CheckConstraint(
            "CASE WHEN estado = 'ABIERTO' "
            "THEN num_nonnulls(fecha_cierre, cerrado_por_usuario_id, resultado) = 0 "
            "ELSE num_nulls(fecha_cierre, cerrado_por_usuario_id) = 0 END",
            name="ck_registro_raid_cierre",
        ),
        CheckConstraint("version >= 1", name="ck_registro_raid_version_gte_1"),
        # Lo que el planificador busca en cada pasada.
        Index(
            "ix_registro_raid_por_revisar",
            "fecha_revision",
            postgresql_where=text("estado = 'ABIERTO' AND fecha_revision IS NOT NULL"),
        ),
        Index("ix_registro_raid_responsable_id", "responsable_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    proyecto_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("proyectos.id", ondelete="RESTRICT"), nullable=False
    )
    # Dentro del proyecto y común a los cuatro tipos: es el de su dirección.
    numero: Mapped[int] = mapped_column(Integer, nullable=False)
    tipo: Mapped[str] = mapped_column(String(20), nullable=False)
    titulo: Mapped[str] = mapped_column(String(MAX_RAID_TITLE_LENGTH), nullable=False)
    detalle: Mapped[str | None] = mapped_column(Text, nullable=True)
    probabilidad: Mapped[int | None] = mapped_column(SmallInteger, nullable=True)
    impacto: Mapped[int | None] = mapped_column(SmallInteger, nullable=True)
    respuesta: Mapped[str | None] = mapped_column(Text, nullable=True)
    responsable_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("usuarios.id", ondelete="RESTRICT"), nullable=True
    )
    fecha_revision: Mapped[date | None] = mapped_column(Date, nullable=True)
    # Para qué fecha de revisión se avisó: al cambiarla, se vuelve a avisar sin borrar nada.
    revision_avisada: Mapped[date | None] = mapped_column(Date, nullable=True)

    estado: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default=RaidState.ABIERTO.value,
        server_default=RaidState.ABIERTO.value,
    )
    resultado: Mapped[str | None] = mapped_column(Text, nullable=True)
    fecha_cierre: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    cerrado_por_usuario_id: Mapped[int | None] = mapped_column(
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
    responsable = relationship("User", foreign_keys=[responsable_id])
    creado_por = relationship("User", foreign_keys=[usuario_creacion_id])
    cerrado_por = relationship("User", foreign_keys=[cerrado_por_usuario_id])

    @property
    def clase(self) -> RaidKind:
        return RAID_KINDS[RaidType(self.tipo)]

    @property
    def nombre(self) -> str:
        """«Riesgo 3»."""
        return f"{self.clase.label} {self.numero}"

    @property
    def abierto(self) -> bool:
        return self.estado == RaidState.ABIERTO

    @property
    def estado_nombre(self) -> str:
        return self.clase.states[RaidState(self.estado)]

    @property
    def tono(self) -> str:
        return self.clase.tones.get(RaidState(self.estado), "gray")

    @property
    def nivel(self) -> RaidLevel | None:
        """Bajo, Medio o Alto; None en lo que no se mide. `level_expression` (`projects/raid.py`) es
        su equivalente en SQL y un test comprueba que coinciden."""
        if self.impacto is None:
            return None

        if self.probabilidad is None:
            return RaidLevel(self.impacto)

        score = self.probabilidad * self.impacto

        return RaidLevel(1 + (score >= MEDIUM_FROM) + (score >= HIGH_FROM))

    @property
    def probabilidad_nombre(self) -> str | None:
        return PROBABILITY_LABELS.get(self.probabilidad)

    @property
    def impacto_nombre(self) -> str | None:
        return IMPACT_LABELS.get(self.impacto)

    def por_revisar(self, today: date) -> bool:
        return self.abierto and self.fecha_revision is not None and self.fecha_revision <= today
