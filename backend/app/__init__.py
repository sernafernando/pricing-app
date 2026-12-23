# Every internal caller of the app's own endpoints (crons, workers, the API) imports `app`: give their loopback
# calls the internal service token (app/core/internal_auth.py).
from app.core.internal_auth import instalar as _instalar_token_interno

_instalar_token_interno()
