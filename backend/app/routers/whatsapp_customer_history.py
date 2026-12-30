"""The history of a chat's customer in the WhatsApp inbox: which sources this user may see, and each one on its own, so
a slow or failed one never holds the others. Read only. Rules in `app.services.whatsapp_customer_history`."""

from fastapi import APIRouter, Depends, HTTPException, Path, Query
from sqlalchemy.orm import Session

from app.api.deps import require_permiso
from app.core.database import get_db
from app.models.usuario import Usuario
from app.schemas.whatsapp_customer_history import HistoryPageOut, HistorySourcesOut
from app.services import whatsapp_accesos, whatsapp_bandeja
from app.services import whatsapp_customer_history as history
from app.services.cliente_contacto import ContactoError

router = APIRouter(prefix="/whatsapp", tags=["whatsapp"])


def _customer(db: Session, chat_id: int, user: Usuario) -> int:
    """The customer linked to a chat this user may read; 404 without one or for a chat that is not theirs to read."""
    try:
        chat, _ = whatsapp_bandeja.chat(db, chat_id, whatsapp_accesos.lector_de(db, user))
    except ContactoError as error:
        raise HTTPException(status_code=error.status, detail=str(error)) from error
    if chat.cust_id is None:
        raise HTTPException(status_code=404, detail="El chat no tiene un cliente vinculado")
    return chat.cust_id


@router.get("/chats/{chat_id}/history", response_model=HistorySourcesOut)
def history_sources(
    chat_id: int = Path(..., ge=1),
    user: Usuario = Depends(require_permiso("whatsapp.ver")),
    db: Session = Depends(get_db),
) -> HistorySourcesOut:
    """The sources of the customer's history this user may see: those whose own screen they may open."""
    generic = _customer(db, chat_id, user) in history.GENERIC_CUSTOMERS
    return HistorySourcesOut(generic=generic, sources=[] if generic else list(history.access(db, user).sources))


@router.get("/chats/{chat_id}/history/{source}", response_model=HistoryPageOut)
def history_page(
    source: history.Source,
    chat_id: int = Path(..., ge=1),
    recent: bool = Query(False, description="Only the last 12 months"),
    limit: int = Query(50, ge=1, le=50),
    offset: int = Query(0, ge=0, lt=2**31),
    user: Usuario = Depends(require_permiso("whatsapp.ver")),
    db: Session = Depends(get_db),
) -> HistoryPageOut:
    """A page of one source, newest first. 403 without that source's own permission."""
    cust_id = _customer(db, chat_id, user)
    allowed = history.access(db, user)
    if source not in allowed.sources:
        raise HTTPException(status_code=403, detail="No tenés permiso para ver esa parte del historial")
    if cust_id in history.GENERIC_CUSTOMERS:
        raise HTTPException(status_code=404, detail="Ese número de cliente lo comparten muchas personas")
    page = history.read(db, user, allowed, source, cust_id, recent=recent, limit=limit, offset=offset)
    return HistoryPageOut.model_validate(page)
