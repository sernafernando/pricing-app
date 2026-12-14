"""Tasks proxy schemas (study §8.4). Deadlines are ISO with a timezone in and out.

No schema or field name here contains "odoo": the P1 guard test treats such names as possible key leaks.
"""

from __future__ import annotations

from typing import Annotated, List, Literal, Optional

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints, field_validator

MAX_ASIGNADOS = 20
MAX_MIEMBROS = 200
MAX_ETAPAS = 50
UsuarioId = Annotated[int, Field(ge=1)]
NombreProyecto = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
NombreEtapa = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=60)]


class PersonaTarea(BaseModel):
    """An assignee: the Pricing user when he has an Odoo twin, otherwise Odoo's name."""

    usuario_id: Optional[int] = None
    nombre: Optional[str] = None


class ProyectoTarea(BaseModel):
    """The project a task belongs to."""

    id: int
    nombre: Optional[str] = None


class TareaOut(BaseModel):
    """One task as the logged-in person sees it in Odoo."""

    id: int
    nombre: str
    proyecto: Optional[ProyectoTarea] = None
    etapa_id: Optional[int] = None
    asignados: List[PersonaTarea] = Field(default_factory=list)
    vence: Optional[AwareDatetime] = None
    vencida: bool = False
    prioridad: int = 0
    estado: Optional[str] = None
    etiquetas: List[str] = Field(default_factory=list)
    descripcion: Optional[str] = None
    cust_id: Optional[int] = None
    ref: Optional[str] = None
    orden: int = 0


class ProyectoOut(BaseModel):
    """An active project and how many of the person's open tasks it holds."""

    id: int
    nombre: str
    mis_abiertas: int = 0


class TareaEtapaOut(BaseModel):
    """A board column (Odoo stage); `plegada` is Odoo's folded flag."""

    id: int
    nombre: str
    plegada: bool = False


class TableroOut(BaseModel):
    """A project's board: its columns in order and its tasks (those in folded columns only when asked)."""

    etapas: List[TareaEtapaOut]
    tareas: List[TareaOut]


class TareaCrear(BaseModel):
    """A new task. `asignados` are Pricing usuario_ids with an Odoo twin; `etapa_id` defaults to the first column."""

    model_config = ConfigDict(extra="forbid")

    proyecto_id: int = Field(ge=1)
    nombre: str = Field(min_length=1, max_length=500)
    etapa_id: Optional[int] = Field(None, ge=1)
    asignados: List[UsuarioId] = Field(default_factory=list, max_length=MAX_ASIGNADOS)
    vence: Optional[AwareDatetime] = None
    prioridad: Optional[Literal[0, 1]] = None
    descripcion: Optional[str] = Field(None, max_length=20000, description="Plain text; stored as escaped HTML")
    cust_id: Optional[int] = Field(None, ge=1)
    ref: Optional[str] = Field(None, max_length=100)


class TareaEditar(BaseModel):
    """A change to a task: only the fields sent are written; `vence`, `descripcion`, `cust_id`, `ref` may be cleared."""

    model_config = ConfigDict(extra="forbid")

    proyecto_id: Optional[int] = Field(None, ge=1)
    nombre: Optional[str] = Field(None, min_length=1, max_length=500)
    etapa_id: Optional[int] = Field(None, ge=1)
    asignados: Optional[List[UsuarioId]] = Field(None, max_length=MAX_ASIGNADOS)
    vence: Optional[AwareDatetime] = None
    prioridad: Optional[Literal[0, 1]] = None
    descripcion: Optional[str] = Field(None, max_length=20000)
    cust_id: Optional[int] = Field(None, ge=1)
    ref: Optional[str] = Field(None, max_length=100)

    @field_validator("proyecto_id", "nombre", "etapa_id", "asignados", "prioridad", mode="after")
    @classmethod
    def _no_null(cls, valor: object) -> object:
        """These fields can be left out, but not cleared."""
        if valor is None:
            raise ValueError("no puede ser null")
        return valor


class ProyectoEquipo(BaseModel):
    """A Pricing team as a member picker shortcut: its members that have an Odoo user."""

    id: int
    nombre: str
    usuario_ids: List[int] = Field(default_factory=list)


class ProyectoMiembro(BaseModel):
    """A project follower: the Pricing user when he has an Odoo twin, otherwise Odoo's name (`usuario_id` null)."""

    usuario_id: Optional[int] = None
    nombre: str


class ProyectoDetalle(BaseModel):
    """A project as its administrator edits it: name, who sees it (Odoo followers) and its stages in order."""

    id: int
    nombre: str
    miembros: List[ProyectoMiembro] = Field(default_factory=list)
    etapas: List[TareaEtapaOut] = Field(default_factory=list)


class ProyectoCrear(BaseModel):
    """A new project only its followers see. `miembros` are Pricing usuario_ids with an Odoo twin; the creator is
    always added."""

    model_config = ConfigDict(extra="forbid")

    nombre: NombreProyecto
    miembros: List[UsuarioId] = Field(default_factory=list, max_length=MAX_MIEMBROS)


class ProyectoEditar(BaseModel):
    """A change to a project: only the fields sent. `miembros` replaces the followers that are Pricing users."""

    model_config = ConfigDict(extra="forbid")

    nombre: Optional[NombreProyecto] = None
    miembros: Optional[List[UsuarioId]] = Field(None, max_length=MAX_MIEMBROS)

    @field_validator("nombre", "miembros", mode="after")
    @classmethod
    def _no_null(cls, valor: object) -> object:
        """These fields can be left out, but not cleared."""
        if valor is None:
            raise ValueError("no puede ser null")
        return valor


class ProyectoEtapaIn(BaseModel):
    """A stage in the desired order: an existing one by `id`, or a new one with `id` null."""

    model_config = ConfigDict(extra="forbid")

    id: Optional[int] = Field(None, ge=1)
    nombre: NombreEtapa


class ProyectoEtapas(BaseModel):
    """Every stage of the project in its new order (none may be left out: stages are not deleted from Pricing)."""

    model_config = ConfigDict(extra="forbid")

    etapas: List[ProyectoEtapaIn] = Field(min_length=1, max_length=MAX_ETAPAS)


class TareaMover(BaseModel):
    """A drag on the board: the target column and the card it lands after (none = first in the column)."""

    model_config = ConfigDict(extra="forbid")

    etapa_id: int = Field(ge=1)
    despues_de_id: Optional[int] = Field(None, ge=1)
