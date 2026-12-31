from sqlalchemy import BigInteger, Identity, Index, String, Text, text
from sqlalchemy.orm import Mapped, mapped_column

from ..extensions import db
from ._catalog import CatalogAuditMixin


class RespuestaPredefinida(CatalogAuditMixin, db.Model):
    """Un texto que el personal inserta en el compositor de un ticket (EVO-36).

    Es una lista común a todo el equipo. Insertarla solo copia su texto: el comentario
    que se publica no guarda de cuál salió. Como los catálogos, no se borra: se desactiva.
    """

    __tablename__ = "respuestas_predefinidas"
    __table_args__ = (
        Index("uq_respuestas_predefinidas_titulo_lower", text("lower(titulo)"), unique=True),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)

    titulo: Mapped[str] = mapped_column(String, nullable=False)

    # Texto plano, como los comentarios. Admite los marcadores de `canned_replies.service`.
    texto: Mapped[str] = mapped_column(Text, nullable=False)
