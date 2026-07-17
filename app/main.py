from __future__ import annotations

from bootstrap import create_app, jlog
from core.config import settings

app = create_app()
services = app.state.services

# Compatibility exports for operational scripts.
dbc = services.db
worker = services.worker
TENANT_ID = settings.tenant_id
