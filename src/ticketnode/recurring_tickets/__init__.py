from flask import Blueprint

# Tickets programados (EVO-45). Como las respuestas predefinidas, los gestionan el Supervisor
# y el Administrador.
bp = Blueprint("recurring_tickets", __name__, url_prefix="/recurring-tickets")

from . import routes as routes
