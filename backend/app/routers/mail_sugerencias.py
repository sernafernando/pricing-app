"""Address suggestions while typing in the composer's Para / CC / CCO. What each user gets: `services.mail.sugerencias`."""

from __future__ import annotations

from typing import List, Literal, Optional

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict
from sqlalchemy.orm import Session

from app.api.deps import require_permiso
from app.core.database import get_db
from app.models.usuario import Usuario
from app.services.mail import sugerencias

router = APIRouter(prefix="/mail/sugerencias", tags=["mail"])


class SugerenciaOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    direccion: str
    nombre: Optional[str]
    empresa: Optional[str]
    tipo: Literal["mail", "cliente", "proveedor", "usuario"]


@router.get("", response_model=List[SugerenciaOut])
def sugerir(
    q: str = Query(..., min_length=2, max_length=100),
    db: Session = Depends(get_db),
    usuario: Usuario = Depends(require_permiso("mail.ver")),
) -> List[SugerenciaOut]:
    return [SugerenciaOut.model_validate(s) for s in sugerencias.buscar(db, usuario, q)]
