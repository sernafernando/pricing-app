import hmac

from fastapi import Depends, HTTPException, Request
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from sqlalchemy.orm import Session, joinedload, raiseload
from typing import Optional

from app.core.config import settings
from app.core.database import get_async_db, get_background_db, release_connection
from app.core.exceptions import api_error, ErrorCode
from app.core.security import decode_token
from app.models.usuario import Usuario, RolUsuario

security = HTTPBearer()
security_optional = HTTPBearer(auto_error=False)

LOCALHOST_IPS = {"127.0.0.1", "::1", "localhost"}
INTERNAL_TOKEN_HEADER = "X-Internal-Token"
# Headers a reverse proxy (nginx, cloudflared) adds to what it forwards: such a request came from outside, whatever
# its peer address says (in production every internet request reaches uvicorn from nginx on localhost).
_PROXY_HEADERS = ("x-forwarded-for", "x-forwarded-host", "x-forwarded-proto", "x-real-ip", "forwarded", "via")
_PROXY_HEADER_PREFIXES = ("cf-",)


def get_current_user(
    credentials: HTTPAuthorizationCredentials = Depends(security), db: Session = Depends(get_async_db)
) -> Usuario:
    """Obtiene el usuario actual desde el token JWT.

    Plain ``def`` on purpose, like every auth dependency in this module: the
    queries below are synchronous, so FastAPI must run them in the threadpool.
    As ``async def`` they ran on the event loop, and with the pool exhausted the
    connection checkout froze the whole worker for up to ``pool_timeout``
    (incident 2026-11-11).
    """
    token = credentials.credentials
    payload = decode_token(token)

    if payload is None:
        raise api_error(401, ErrorCode.INVALID_TOKEN, "Token inválido o expirado")

    username: str = payload.get("sub")
    if username is None:
        raise api_error(401, ErrorCode.INVALID_TOKEN, "Token inválido")

    # Buscar por username (nuevo) o email (backward compatibility)
    # Eager-load rol_obj to avoid lazy load on es_superadmin check.
    # raiseload: any other relationship on the auth user raises instead of
    # lazy loading, which would reopen a transaction on this session and hold
    # a second pooled connection for the rest of the request.
    usuario = (
        db.query(Usuario)
        .options(joinedload(Usuario.rol_obj).raiseload("*"), raiseload("*"))
        .filter((Usuario.username == username) | (Usuario.email == username))
        .first()
    )

    if usuario is None:
        raise api_error(401, ErrorCode.INVALID_TOKEN, "Usuario no encontrado")

    if not usuario.activo:
        raise api_error(401, ErrorCode.INACTIVE_USER, "Usuario inactivo")

    # Pre-load permissions once so downstream checks use the cache
    from app.services.permisos_service import PermisosService

    svc = PermisosService(db)
    usuario._permisos_cache = svc.obtener_permisos_usuario(usuario)

    # Most endpoints use get_db, a different session than auth's get_async_db:
    # end auth's read transaction so each request holds one connection at a time.
    release_connection(db)

    return usuario


def get_current_user_transient(
    credentials: HTTPAuthorizationCredentials = Depends(security),
) -> Usuario:
    """
    Autentica al usuario SIN retener una sesión de DB abierta.

    Usa get_background_db() para abrir, consultar y CERRAR la sesión
    inmediatamente. Ideal para endpoints long-lived (SSE, WebSocket)
    donde el dependency injection de FastAPI mantendría la sesión
    de get_db() abierta durante toda la vida de la conexión.

    El objeto Usuario retornado es DETACHED — no tiene sesión activa.
    Solo usar para leer atributos ya cargados: columnas propias (username,
    activo, etc.) y `rol_obj` (eager-loaded aquí explícitamente, por eso
    `es_superadmin`/`rol_codigo` funcionan sin sesión). Cualquier OTRA
    relación lazy (no eager-loaded acá) SÍ lanza DetachedInstanceError.

    IMPORTANTE (get_background_db hace commit al salir, y SessionLocal usa
    expire_on_commit=True): hay que expulsar TODO lo cargado —el Usuario Y su
    `rol_obj`— ANTES de que ese commit expire sus atributos. Un `expunge`
    solo del Usuario deja al `Rol` en la sesión, el commit lo expira, y leer
    `rol_obj.codigo` después del detach tira DetachedInstanceError (bug de
    prod en /reporte). El `joinedload` no alcanza por sí solo: carga el Rol,
    pero el commit lo expira igual si sigue adjunto.
    """
    token = credentials.credentials
    payload = decode_token(token)

    if payload is None:
        raise api_error(401, ErrorCode.INVALID_TOKEN, "Token inválido o expirado")

    username: str = payload.get("sub")
    if username is None:
        raise api_error(401, ErrorCode.INVALID_TOKEN, "Token inválido")

    with get_background_db() as db:
        # Eager-load rol_obj (mirrors get_current_user) — without it,
        # `usuario.es_superadmin`/`rol_codigo` (both read `self.rol_obj`)
        # raise DetachedInstanceError the moment anything touches them after
        # this function returns, since the object is expunged below. Any
        # caller doing a permission check on a transient-auth user (e.g.
        # `verificar_permiso`'s fallback path for cache-less users) needs
        # this to actually work per this function's own contract ("solo
        # usar para leer atributos ya cargados").
        usuario = (
            db.query(Usuario)
            .options(joinedload(Usuario.rol_obj))
            .filter((Usuario.username == username) | (Usuario.email == username))
            .first()
        )

        if usuario is None:
            raise api_error(401, ErrorCode.INVALID_TOKEN, "Usuario no encontrado")

        if not usuario.activo:
            raise api_error(401, ErrorCode.INACTIVE_USER, "Usuario inactivo")

        # Expulsar el Usuario Y su rol_obj (expunge_all) para que ambos
        # sobrevivan al cierre de la sesión con sus atributos intactos.
        # expunge(usuario) NO cascadea al Rol relacionado, y el commit de
        # get_background_db lo expiraría (expire_on_commit) dejándolo
        # irrefrescable tras el detach.
        db.expunge_all()

    return usuario


def require_dev_or_test() -> None:
    """Env-gate-404: hide testing-only routes outside development/testing.

    Raises a bare 404 (no detail) so the response is byte-identical to the
    framework's unmatched-route response — clients cannot tell the route exists.
    """
    if not settings.is_dev_or_test:
        raise HTTPException(status_code=404)


def require_role(allowed_roles: list[RolUsuario]):
    """Decorator para requerir roles específicos"""

    def role_checker(current_user: Usuario = Depends(get_current_user)) -> Usuario:
        if current_user.rol not in allowed_roles:
            raise api_error(403, ErrorCode.INSUFFICIENT_PERMISSIONS, "No tienes permisos para realizar esta acción")
        return current_user

    return role_checker


def require_permiso(codigo: str):
    """FastAPI dependency que exige el permiso `codigo` sobre el usuario actual.

    Unifica el patrón `require_permission(...)` que está duplicado inline
    en varios routers (alertas.py, document_templates.py, rrhh_horarios.py).
    Reusa `PermisosService.tiene_permiso` — la misma función usada por
    `verificar_permiso(db, user, codigo)` en los endpoints legacy.

    Levanta HTTP 403 con el error-code estándar `INSUFFICIENT_PERMISSIONS`
    (contrato `app.core.exceptions`). El detail incluye el `codigo` del
    permiso para facilitar debugging en frontend.

    Uso::

        @router.post(
            "/pedidos",
            dependencies=[Depends(require_permiso("administracion.gestionar_ordenes_compra"))],
        )

    Args:
        codigo: Código del permiso en la tabla `permisos` (ej.
            "administracion.gestionar_ordenes_compra").

    Returns:
        Callable que FastAPI inyectará como dependency.
    """
    from sqlalchemy.orm import Session

    from app.core.database import get_async_db
    from app.services.permisos_service import PermisosService

    def _check(
        current_user: Usuario = Depends(get_current_user),
        db: Session = Depends(get_async_db),
    ) -> Usuario:
        svc = PermisosService(db)
        if not svc.tiene_permiso(current_user, codigo):
            raise api_error(
                403,
                ErrorCode.INSUFFICIENT_PERMISSIONS,
                f"Permiso requerido: {codigo}",
            )
        return current_user

    return _check


def require_algun_permiso(codigos: list[str]):
    """FastAPI dependency that requires at least one of the given permission codes.

    Mirrors ``require_permiso`` but accepts a list and uses
    ``PermisosService.tiene_algun_permiso``.  Raises HTTP 403 with
    ``INSUFFICIENT_PERMISSIONS`` if the user has none of the codes.

    Usage::

        @router.get(
            "/ranking",
            dependencies=[Depends(require_algun_permiso(["a.ver", "a.ver_propio"]))],
        )

    Args:
        codigos: List of permission codes; the user must have at least one.

    Returns:
        Callable that FastAPI will inject as a dependency.
    """
    from sqlalchemy.orm import Session

    from app.core.database import get_async_db
    from app.services.permisos_service import PermisosService

    def _check(
        current_user: Usuario = Depends(get_current_user),
        db: Session = Depends(get_async_db),
    ) -> Usuario:
        svc = PermisosService(db)
        if not svc.tiene_algun_permiso(current_user, codigos):
            raise api_error(
                403,
                ErrorCode.INSUFFICIENT_PERMISSIONS,
                f"Requiere alguno de: {codigos}",
            )
        return current_user

    return _check


# Dependencias específicas por rol
def get_current_admin(current_user: Usuario = Depends(get_current_user)) -> Usuario:
    if current_user.rol not in [RolUsuario.ADMIN, RolUsuario.SUPERADMIN]:
        raise api_error(403, ErrorCode.INSUFFICIENT_PERMISSIONS, "Solo administradores pueden realizar esta acción")
    return current_user


def get_current_pricing_manager(current_user: Usuario = Depends(get_current_user)) -> Usuario:
    if current_user.rol not in [RolUsuario.ADMIN, RolUsuario.PRICING_MANAGER]:
        raise api_error(403, ErrorCode.INSUFFICIENT_PERMISSIONS, "Necesitas permisos de pricing manager")
    return current_user


def _token_interno_valido(esperado: Optional[str], recibido: Optional[str]) -> bool:
    """True when the internal service token is configured and `recibido` matches it (constant-time compare)."""
    if not esperado or not recibido:
        return False
    return hmac.compare_digest(esperado.encode(), recibido.encode())


def _viene_del_proxy(request: Request) -> bool:
    return any(name in _PROXY_HEADERS or name.startswith(_PROXY_HEADER_PREFIXES) for name in request.headers.keys())


def es_servicio_interno(request: Request) -> bool:
    """A script or cron of this host: a direct localhost connection (no proxy header) carrying the internal token.

    The peer address alone proves nothing: nginx is on localhost too, so every internet request has one.
    """
    client_ip = request.client.host if request.client else None
    if client_ip not in LOCALHOST_IPS or _viene_del_proxy(request):
        return False
    return _token_interno_valido(settings.INTERNAL_SERVICE_TOKEN, request.headers.get(INTERNAL_TOKEN_HEADER))


def _usuario_del_token(credentials: HTTPAuthorizationCredentials, db: Session) -> Usuario:
    payload = decode_token(credentials.credentials)
    if payload is None:
        raise api_error(401, ErrorCode.INVALID_TOKEN, "Token inválido o expirado")

    username: str = payload.get("sub")
    if username is None:
        raise api_error(401, ErrorCode.INVALID_TOKEN, "Token inválido")

    usuario = db.query(Usuario).filter((Usuario.username == username) | (Usuario.email == username)).first()

    if usuario is None:
        raise api_error(401, ErrorCode.INVALID_TOKEN, "Usuario no encontrado")

    if not usuario.activo:
        raise api_error(401, ErrorCode.INACTIVE_USER, "Usuario inactivo")

    return usuario


def get_user_or_localhost(
    request: Request,
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(security_optional),
    db: Session = Depends(get_async_db),
) -> Optional[Usuario]:
    """
    A logged-in user (valid JWT), or None for an internal script/cron (`es_servicio_interno`: direct localhost
    connection with the `X-Internal-Token` secret). Anything else is 401.
    """
    if credentials:
        return _usuario_del_token(credentials, db)
    if es_servicio_interno(request):
        return None
    raise api_error(401, ErrorCode.MISSING_TOKEN, "Token requerido")


def get_admin_or_localhost(
    request: Request,
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(security_optional),
    db: Session = Depends(get_async_db),
) -> Optional[Usuario]:
    """
    An admin (valid JWT with an admin role), or None for an internal script/cron (see `get_user_or_localhost`).
    """
    usuario = get_user_or_localhost(request, credentials, db)
    if usuario is None:
        return None

    if usuario.rol not in [RolUsuario.ADMIN, RolUsuario.SUPERADMIN]:
        raise api_error(403, ErrorCode.INSUFFICIENT_PERMISSIONS, "Solo administradores pueden realizar esta acción")

    return usuario


def exigir_combos_sincronizados(db: Session) -> None:
    """503 while `combo_componentes` is empty: an unsynced table would call every
    real combo a plain item (prearmado) or let combos back into rankings."""
    from app.services.combos.componentes import DETALLE_COMBOS_NO_SINCRONIZADOS, combos_disponibles

    if not combos_disponibles(db):
        raise HTTPException(status_code=503, detail=DETALLE_COMBOS_NO_SINCRONIZADOS)
