from flask import Blueprint

from .access import require_module_on

# Proyectos del personal (docs/06, RN-190 a RN-192). Un proyecto no cambia nada de los tickets.
bp = Blueprint("projects", __name__, url_prefix="/projects")
bp.before_request(require_module_on)


from . import automation_routes as automation_routes
from . import content_routes as content_routes
from . import data_routes as data_routes
from . import document_routes as document_routes
from . import export_routes as export_routes
from . import flow_routes as flow_routes
from . import planning_routes as planning_routes
from . import portfolio_routes as portfolio_routes
from . import raid_routes as raid_routes
from . import release_routes as release_routes
from . import routes as routes
from . import saved_view_routes as saved_view_routes
from . import settings_routes as settings_routes
from . import sprint_routes as sprint_routes
from . import status_routes as status_routes
from . import template_routes as template_routes
from . import triage_routes as triage_routes
from . import view_routes as view_routes
