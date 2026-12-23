"""Router: the personal sidebar menu (ODD menu-personal S1-S5).

- `GET /menu-personal`: the caller's hidden sidebar entries and chosen home page; `{ocultos: [], inicio: null}`
  when nothing is saved.
- `PUT /menu-personal`: replaces them (one row per user).
- `DELETE /menu-personal` (204): "Restablecer", back to the defaults; deleting nothing is not an error.

Any logged-in user reads and writes only their own menu. Nothing here touches permissions: hiding an entry only
shortens the sidebar, and the frontend falls back to the first permitted page when the chosen home is no longer
permitted. Payloads are validated by `app.schemas.menu_personal` (422, nothing stored).
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Response, status
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.core.database import get_db
from app.models.usuario import Usuario
from app.models.usuario_menu_preferencias import UsuarioMenuPreferencias
from app.schemas.menu_personal import MenuPersonal

router = APIRouter(prefix="/menu-personal", tags=["menu-personal"])


@router.get("", response_model=MenuPersonal)
def get_menu_personal(db: Session = Depends(get_db), user: Usuario = Depends(get_current_user)) -> MenuPersonal:
    """The caller's menu, or the defaults when nothing is saved."""
    row = db.get(UsuarioMenuPreferencias, user.id)
    if row is None:
        return MenuPersonal(ocultos=[], inicio=None)
    return MenuPersonal(ocultos=list(row.ocultos or []), inicio=row.inicio)


@router.put("", response_model=MenuPersonal)
def put_menu_personal(
    body: MenuPersonal, db: Session = Depends(get_db), user: Usuario = Depends(get_current_user)
) -> MenuPersonal:
    """Save the caller's menu (upsert of the caller's single row)."""
    row = db.get(UsuarioMenuPreferencias, user.id)
    if row is None:
        row = UsuarioMenuPreferencias(usuario_id=user.id)
        db.add(row)
    row.ocultos = list(body.ocultos)
    row.inicio = body.inicio
    db.commit()
    return body


@router.delete("", status_code=status.HTTP_204_NO_CONTENT)
def delete_menu_personal(db: Session = Depends(get_db), user: Usuario = Depends(get_current_user)) -> Response:
    """ "Restablecer": forget the caller's menu, so the sidebar shows every permitted entry and home is the default."""
    db.query(UsuarioMenuPreferencias).filter(UsuarioMenuPreferencias.usuario_id == user.id).delete()
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
