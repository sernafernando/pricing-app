import asyncio
import sys
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, BackgroundTasks
from fastapi.responses import StreamingResponse
from app.core.database import get_background_db
from app.core.exceptions import ErrorCode, api_error
from app.services.permisos_service import PermisosService
from app.services.sync_precios_ml import sincronizar_precios_ml, PRICELISTS
from app.api.deps import get_admin_or_localhost, get_current_user_transient, require_permiso

router = APIRouter()

# The backend asks for a permission too (security, same class as #2742), not only the frontend route:
# - the full sync is the button of Items sin MLA -> Comparacion de listas (that tab's permission);
# - the price lists are read only by the assistant (MCP), under the admin panel's permission;
# - the price sync has no screen: the gate of its sibling sync POSTs (`sync.py`), an admin or a localhost script.
PERMISO_SYNC_FULL = "admin.ver_comparacion_listas_ml"
PERMISO_LISTAS = "admin.ver_panel"


class QueueWriter:
    """
    Reemplaza sys.stdout para capturar print() y enviar cada línea
    a un asyncio.Queue en tiempo real. Esto permite que el StreamingResponse
    yieldee progreso mientras las funciones de sync están corriendo.

    Funciona porque las funciones de sync corren como asyncio tasks en el mismo
    event loop, así que put_nowait es seguro (mismo thread).
    """

    def __init__(self, queue: asyncio.Queue):
        self._queue = queue

    def write(self, text: str) -> int:
        if text:
            self._queue.put_nowait(text)
        return len(text) if text else 0

    def flush(self) -> None:
        pass


@router.post("/sync-ml/precios")
def sincronizar_precios(
    background_tasks: BackgroundTasks,
    pricelist_id: int = None,
    current_user=Depends(get_admin_or_localhost),
):
    """
    Sincroniza precios de MercadoLibre.
    Si pricelist_id es None, sincroniza todas las listas.

    La función de sync maneja su propia sesión de DB internamente
    (get_background_db), así no retiene la sesión del endpoint.
    """
    background_tasks.add_task(sincronizar_precios_ml, pricelist_id)

    return {
        "message": "Sincronización iniciada",
        "listas": list(PRICELISTS.keys()) if not pricelist_id else [pricelist_id],
    }


@router.get("/sync-ml/listas")
def listar_listas(current_user=Depends(require_permiso(PERMISO_LISTAS))):
    """Lista las pricelists disponibles"""
    return {"listas": PRICELISTS}


@router.post("/sync-ml/publicaciones-full")
async def sincronizar_publicaciones_full(
    current_user=Depends(get_current_user_transient),
):
    """
    Ejecuta sync_ml_items_publicados_full (GBP) + sync_ml_publications_incremental (API ML).
    Usa asyncio.Queue + QueueWriter para capturar print() en tiempo real
    y streamear el progreso al frontend línea por línea.
    The permission is checked with a short session of its own: nothing is held across the stream.
    """
    with get_background_db() as db:
        permitido = PermisosService(db).tiene_permiso(current_user, PERMISO_SYNC_FULL)
    if not permitido:
        raise api_error(403, ErrorCode.INSUFFICIENT_PERMISSIONS, f"Permiso requerido: {PERMISO_SYNC_FULL}")
    from app.scripts.sync_ml_items_publicados_full import sync_items_publicados_full
    from app.scripts.sync_ml_publications_incremental import sync_ml_publications_incremental

    queue: asyncio.Queue = asyncio.Queue()

    async def run_sync():
        """Corre ambas funciones de sync con stdout redirigido a la queue."""
        old_stdout = sys.stdout
        writer = QueueWriter(queue)
        sys.stdout = writer

        # Fail-closed: cada paso que falla se registra acá para que la línea
        # final NO anuncie éxito cuando alguno (o los dos) reventó.
        pasos_fallidos: list[str] = []

        try:
            # Paso 1: Sync items publicados desde GBP
            print(f"[{datetime.now(UTC).strftime('%H:%M:%S')}] === PASO 1/2: Sincronizar Items Publicados (GBP) ===")
            try:
                with get_background_db() as db:
                    await sync_items_publicados_full(db)
            except Exception as e:
                pasos_fallidos.append("items publicados (GBP)")
                print(f"ERROR en items publicados: {e}")

            # Paso 2: Sync publications incremental (API ML)
            print(f"\n[{datetime.now(UTC).strftime('%H:%M:%S')}] === PASO 2/2: Sincronizar Publications (API ML) ===")
            try:
                with get_background_db() as db2:
                    await sync_ml_publications_incremental(db2)
            except Exception as e:
                pasos_fallidos.append("publications (API ML)")
                print(f"ERROR en publications: {e}")

            timestamp = datetime.now(UTC).strftime("%H:%M:%S")
            if pasos_fallidos:
                print(f"\n[{timestamp}] === SINCRONIZACIÓN FALLIDA: {', '.join(pasos_fallidos)} ===")
            else:
                print(f"\n[{timestamp}] === SINCRONIZACIÓN COMPLETA ===")
        finally:
            sys.stdout = old_stdout
            # Señal de fin: None indica que no hay más output
            await queue.put(None)

    async def generate_log():
        """Generador que pollea la queue y yieldea cada chunk al frontend."""
        # Lanzar la tarea de sync en paralelo
        task = asyncio.create_task(run_sync())

        try:
            while True:
                # Esperar hasta 1 segundo por nuevo output
                try:
                    chunk = await asyncio.wait_for(queue.get(), timeout=1.0)
                except asyncio.TimeoutError:
                    # No hay output nuevo, pero la tarea sigue corriendo.
                    # Yieldear string vacío para mantener la conexión viva.
                    if task.done():
                        break
                    continue

                if chunk is None:
                    # Señal de fin
                    break

                yield chunk
        finally:
            # Asegurar que la tarea termine si el cliente se desconecta
            if not task.done():
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    pass

    return StreamingResponse(generate_log(), media_type="text/plain")
