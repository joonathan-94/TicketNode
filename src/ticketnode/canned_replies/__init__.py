from flask import Blueprint

# Respuestas predefinidas (EVO-36). No cuelgan de /admin porque también las gestiona el
# Supervisor, como los grupos.
bp = Blueprint("replies", __name__, url_prefix="/replies")

from . import routes as routes
