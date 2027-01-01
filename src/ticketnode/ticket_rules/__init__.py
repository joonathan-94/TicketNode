from flask import Blueprint

# Reglas automáticas de los tickets (EVO-07): las configura el Administrador.
bp = Blueprint("ticket_rules", __name__, url_prefix="/admin/rules")

from . import routes as routes
