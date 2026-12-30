"""Schemas of the Publicaciones ML column layouts and presets (`routers/ml_publications_presets.py`, S2-S4).

Every body forbids unknown fields. Keys (column keys and URL param names) match `^[a-z0-9_]{1,64}$`. A column
layout holds at most 200 entries in `visibility`, `order` and `widths`, `order` without duplicates, each width a whole
number of px from 40 to 2000. `widths` is optional: a layout saved before it existed (or without any column sized)
leaves it out, and it is left out of what is stored and returned too, so those rows read exactly as before. A preset's `params`
are the page's URL search params as strings (at most 80, values up to 2000 chars), never the navigation ones
(`vista`, `pagina`, `sel`, `tab`, `prod`); the backend stores them opaquely. A serialized payload over 32 KB is
refused. Every violation is a 422 before anything is written.

`opciones` (optional, metricas-fuera-iva) holds the view's display choices that are not columns: today only
`con_iva` (Métricas' Por fuera "Con IVA" button). Like `widths`, a layout without it stores and returns no such key.
"""

from __future__ import annotations

import json
from datetime import datetime
from typing import Annotated, Literal, Optional

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    SerializerFunctionWrapHandler,
    StrictBool,
    StrictInt,
    StringConstraints,
    field_validator,
    model_serializer,
    model_validator,
)

# The Publicaciones ML views, Métricas ML's board (one view: its columns do not change with the grouping) and
# Tienda's product table (handoffs/tienda-a-pubml-plan.md) and the Métricas por fuera "Clientes" ranking (its column
# widths, metricas-fuera-ranking-clientes L3). "whatsapp" (the inbox's sections) keeps only its layout: no presets.
# "whatsapp_ventana" is each user's "Abrir los chats en ventana flotante" (`visibility.flotante` false = no)
# and the window's size (`widths`: `ancho` and `alto`).
# "etiquetas_ml" is Preparación → Etiquetas ML: filter presets only (no columns), shared only, each with an optional
# mensajería in its params (handoffs/etiquetas-presets-mensajeria-tarea.md S1-S2).
Vista = Literal[
    "publicacion",
    "precios",
    "producto",
    "agrupado",
    "auditoria",
    "metricas",
    "tienda",
    "metricas_clientes",
    "whatsapp",
    "whatsapp_ventana",
    "etiquetas_ml",
    "paneles_metricas",
    "paneles_tienda_nube",
    "paneles_ventas_fuera",
    "paneles_tplink",
]
PresetVista = Literal[
    "publicacion",
    "precios",
    "producto",
    "agrupado",
    "auditoria",
    "metricas",
    "tienda",
    "metricas_clientes",
    "etiquetas_ml",
]

Key = Annotated[str, StringConstraints(pattern=r"^[a-z0-9_]{1,64}$")]
ParamValue = Annotated[str, StringConstraints(max_length=2000)]
# A column width the user dragged, in px.
Width = Annotated[StrictInt, Field(ge=40, le=2000)]
Nombre = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=60)]

MAX_COLUMN_ENTRIES = 200
MAX_PARAMS = 80
MAX_PAYLOAD_BYTES = 32 * 1024
# URL params that only navigate inside the page (view, page, selection, panel tab, opened product): never saved.
NAVIGATION_PARAMS = frozenset({"vista", "pagina", "sel", "tab", "prod"})


def _serialized_size(value: dict) -> int:
    """Bytes of `value` serialized compactly as UTF-8 JSON, the size the cap measures."""
    return len(json.dumps(value, separators=(",", ":"), ensure_ascii=False).encode("utf-8"))


class LayoutOpciones(BaseModel):
    """A view's display choices kept with its layout: `con_iva` = Por fuera shows its Venta with VAT (default: without,
    owner: "la vista default debe verse sin IVA")."""

    model_config = ConfigDict(extra="forbid")

    con_iva: Optional[StrictBool] = None


class ColumnLayout(BaseModel):
    """Which columns are shown, in what order and how wide (keys the frontend's column ids; a column without a
    width takes its default one)."""

    model_config = ConfigDict(extra="forbid")

    visibility: dict[Key, bool] = Field(max_length=MAX_COLUMN_ENTRIES)
    order: list[Key] = Field(max_length=MAX_COLUMN_ENTRIES)
    widths: Optional[dict[Key, Width]] = Field(default=None, max_length=MAX_COLUMN_ENTRIES)
    opciones: Optional[LayoutOpciones] = None
    # A panel screen's folded panels (only their title shows): metricas-auditoria S7.
    plegados: Optional[list[Key]] = Field(default=None, max_length=MAX_COLUMN_ENTRIES)

    @field_validator("order")
    @classmethod
    def _order_without_duplicates(cls, order: list[str]) -> list[str]:
        if len(set(order)) != len(order):
            raise ValueError("order must not repeat a column")
        return order

    @field_validator("plegados")
    @classmethod
    def _plegados_without_duplicates(cls, plegados: Optional[list[str]]) -> Optional[list[str]]:
        if plegados is not None and len(set(plegados)) != len(plegados):
            raise ValueError("plegados must not repeat a panel")
        return plegados

    @model_serializer(mode="wrap")
    def _without_absent_widths(self, handler: SerializerFunctionWrapHandler) -> dict:
        data = handler(self)
        for optional in ("widths", "opciones", "plegados"):
            if data.get(optional) is None:
                data.pop(optional, None)
        return data

    @model_validator(mode="after")
    def _size_cap(self) -> "ColumnLayout":
        if _serialized_size(self.model_dump()) > MAX_PAYLOAD_BYTES:
            raise ValueError(f"columns over {MAX_PAYLOAD_BYTES} bytes")
        return self


class PresetPayload(BaseModel):
    """What a preset applies at once: the column layout and the page's URL params (filters, sort, mode...)."""

    model_config = ConfigDict(extra="forbid")

    columns: ColumnLayout
    params: dict[Key, ParamValue] = Field(max_length=MAX_PARAMS)

    @field_validator("params")
    @classmethod
    def _no_navigation_params(cls, params: dict[str, str]) -> dict[str, str]:
        navigation = sorted(NAVIGATION_PARAMS.intersection(params))
        if navigation:
            raise ValueError(f"params must not include navigation keys: {navigation}")
        return params

    @model_validator(mode="after")
    def _size_cap(self) -> "PresetPayload":
        if _serialized_size(self.model_dump()) > MAX_PAYLOAD_BYTES:
            raise ValueError(f"payload over {MAX_PAYLOAD_BYTES} bytes")
        return self


class LayoutBody(BaseModel):
    """A user's layout of one view: `{columns: null, preset_activo_id: null}` is "Restablecer"."""

    model_config = ConfigDict(extra="forbid")

    columns: Optional[ColumnLayout] = None
    preset_activo_id: Optional[int] = None


class PresetCreate(BaseModel):
    """A new preset; `compartido` makes it shared (needs the view's shared presets' permission:
    `ml_publicaciones.presets_compartidos`, or `ml_metricas.presets_compartidos` for `metricas`)."""

    model_config = ConfigDict(extra="forbid")

    vista: PresetVista
    nombre: Nombre
    compartido: bool = False
    payload: PresetPayload


class PresetUpdate(BaseModel):
    """Rename and/or overwrite a preset; a field left out (or null) keeps its value."""

    model_config = ConfigDict(extra="forbid")

    nombre: Optional[Nombre] = None
    payload: Optional[PresetPayload] = None


class PresetItem(BaseModel):
    """One preset as the list shows it; `editable` = the caller may rename, overwrite or delete it."""

    id: int
    vista: PresetVista
    nombre: str
    compartido: bool
    editable: bool
    payload: PresetPayload
    updated_at: datetime
