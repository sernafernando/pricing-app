"""Schema of the personal sidebar menu (`routers/menu_personal.py`, ODD menu-personal S4).

Paths are the app's own sidebar paths, query included (`/metricas-ml?canal=fuera`): they start with a single `/`,
hold no whitespace or backslash and fit the 255-char column, so a stored home can never send the browser to another
site (`//host`, `/\\host`, `https://...`). At most 200 hidden entries, repeated ones kept once in their first
position. Unknown fields are refused. Every violation is a 422 before anything is written.
"""

from __future__ import annotations

from typing import Annotated, Optional

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator

RutaMenu = Annotated[str, StringConstraints(pattern=r"^/([^/\s\\][^\s\\]{0,253})?$")]


class MenuPersonal(BaseModel):
    """The caller's hidden sidebar entries and chosen home page (`None` = the first permitted page)."""

    model_config = ConfigDict(extra="forbid")

    ocultos: list[RutaMenu] = Field(max_length=200)
    inicio: Optional[RutaMenu] = None

    @field_validator("ocultos")
    @classmethod
    def _sin_repetidos(cls, ocultos: list[str]) -> list[str]:
        return list(dict.fromkeys(ocultos))
