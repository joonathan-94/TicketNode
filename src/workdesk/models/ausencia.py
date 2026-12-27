"""Las ausencias del personal (docs/06, RN-225 a RN-229; docs/09, 10.4)."""

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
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
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from ..extensions import db
from ._modification import ModificationMixin

MAX_ABSENCE_DETAIL_LENGTH = 300


class AbsenceReason(StrEnum):
    VACACIONES = "VACACIONES"
    LICENCIA = "LICENCIA"
    PERMISO = "PERMISO"
    OTRO = "OTRO"


ABSENCE_REASON_LABELS = {
    AbsenceReason.VACACIONES: "Vacaciones",
    AbsenceReason.LICENCIA: "Licencia médica",
    AbsenceReason.PERMISO: "Permiso",
    AbsenceReason.OTRO: "Otro",
}


class DayPart(StrEnum):
    COMPLETA = "COMPLETA"
    MANANA = "MANANA"
    TARDE = "TARDE"


DAY_PART_LABELS = {
    DayPart.COMPLETA: "Todo el día",
    DayPart.MANANA: "Por la mañana",
    DayPart.TARDE: "Por la tarde",
}


@dataclass(frozen=True)
class AwayPeriod:
    """Cuándo falta una persona. No lleva el motivo: es lo que puede ver todo el personal."""

    first: date
    last: date
    part: DayPart = DayPart.COMPLETA

    @property
    def half(self) -> bool:
        return self.part != DayPart.COMPLETA

    @property
    def text(self) -> str:
        """«del 05-01-2027 al 16-01-2027» o «el 05-01-2027 por la mañana»."""
        if self.first != self.last:
            return f"del {self.first:%d-%m-%Y} al {self.last:%d-%m-%Y}"

        part = f" {DAY_PART_LABELS[self.part].lower()}" if self.half else ""

        return f"el {self.first:%d-%m-%Y}{part}"

    def includes(self, day: date) -> bool:
        return self.first <= day <= self.last

    def overlaps(self, other: "AwayPeriod") -> bool:
        """La mañana y la tarde de un mismo día no se pisan."""
        if self.first > other.last or other.first > self.last:
            return False

        return not (self.half and other.half and self.part != other.part)

    def days_off(self, workdays, first: date | None = None, last: date | None = None) -> Decimal:
        """Los días laborales que falta, o solo los que caen entre `first` y `last`."""
        start = max(self.first, first or self.first)
        end = min(self.last, last or self.last)

        if start > end:
            return Decimal(0)

        return Decimal(workdays.length(start, end)) / (2 if self.half else 1)


class Ausencia(ModificationMixin, db.Model):
    """Los días en que alguien del personal no está. No se elimina: se anula.

    El motivo y el detalle son reservados: solo los ve quien puede cambiarla
    (`can_manage_absences_of`).
    """

    __tablename__ = "ausencias"
    __table_args__ = (
        CheckConstraint(
            "motivo IN ('VACACIONES', 'LICENCIA', 'PERMISO', 'OTRO')", name="ck_ausencias_motivo"
        ),
        CheckConstraint(
            "jornada IN ('COMPLETA', 'MANANA', 'TARDE')", name="ck_ausencias_jornada"
        ),
        CheckConstraint("fecha_fin >= fecha_inicio", name="ck_ausencias_fin_posterior"),
        CheckConstraint(
            "jornada = 'COMPLETA' OR fecha_inicio = fecha_fin", name="ck_ausencias_medio_dia"
        ),
        CheckConstraint("detalle ~ '\\S'", name="ck_ausencias_detalle_no_vacio"),
        CheckConstraint("version >= 1", name="ck_ausencias_version_gte_1"),
        CheckConstraint(
            "num_nonnulls(fecha_anulacion, usuario_anulacion_id) IN (0, 2)",
            name="ck_ausencias_anulacion_completa",
        ),
        Index(
            "ix_ausencias_usuario_id_fecha_fin",
            "usuario_id",
            "fecha_fin",
            postgresql_where=text("fecha_anulacion IS NULL"),
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)

    usuario_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("usuarios.id", ondelete="RESTRICT"), nullable=False
    )
    motivo: Mapped[str] = mapped_column(String(20), nullable=False)
    detalle: Mapped[str | None] = mapped_column(String(MAX_ABSENCE_DETAIL_LENGTH), nullable=True)
    fecha_inicio: Mapped[date] = mapped_column(Date, nullable=False)
    fecha_fin: Mapped[date] = mapped_column(Date, nullable=False)
    jornada: Mapped[str] = mapped_column(
        String(10),
        nullable=False,
        default=DayPart.COMPLETA.value,
        server_default=DayPart.COMPLETA.value,
    )

    # Sube con cada cambio: detecta que otra persona la modificó mientras tanto.
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")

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
    fecha_anulacion: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    usuario_anulacion_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("usuarios.id", ondelete="RESTRICT"), nullable=True
    )

    usuario = relationship("User", foreign_keys=[usuario_id])

    @property
    def anulada(self) -> bool:
        return self.fecha_anulacion is not None

    @property
    def periodo(self) -> AwayPeriod:
        return AwayPeriod(self.fecha_inicio, self.fecha_fin, DayPart(self.jornada))

    @property
    def motivo_nombre(self) -> str:
        return ABSENCE_REASON_LABELS[AbsenceReason(self.motivo)]
