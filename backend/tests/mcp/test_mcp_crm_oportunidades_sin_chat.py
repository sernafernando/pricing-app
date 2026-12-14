"""ecc2 pre-review of CRM PR4: the opportunity tools never hand the MCP a WhatsApp chat id (WhatsApp chats never reach
the MCP), even when the caller could read that chat in the inbox. Invented data."""

from __future__ import annotations

from typing import Any

import anyio
import pytest

from app.main import app
from app.mcp import tools

OPORTUNIDAD = {"id": 7, "empresa": "Estudio Demo", "whatsapp_chat_id": 4242, "historial": [{"etapa": "Cotizado"}]}


@pytest.fixture()
def catalogo(monkeypatch):
    async def _get(path: str, params: dict[str, Any], username: str) -> Any:
        return {"items": [OPORTUNIDAD]} if path.endswith("/oportunidades") else OPORTUNIDAD

    monkeypatch.setattr(tools, "_get", _get)
    return tools.build_catalog(app.openapi())


@pytest.mark.parametrize(
    ("nombre", "argumentos"), [("crm_oportunidades", {}), ("crm_oportunidad", {"oportunidad_id": 7})]
)
def test_the_opportunity_tools_drop_the_origin_chat(catalogo, nombre, argumentos) -> None:
    resultado = anyio.run(tools.run_tool, catalogo[nombre], argumentos, "vendedora", False)
    texto = repr(resultado)
    assert "whatsapp_chat_id" not in texto and "4242" not in texto
    assert "Estudio Demo" in texto  # the rest of the answer stays
