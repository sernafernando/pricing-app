"""
Tienda's three price-list exports check, on the server, the permission the export modal checks to show their tab:

- Lista Gremio: `tienda.exportar_lista_gremio`
- Lista Sugerido: `tienda.exportar_lista_sugerido`
- Lista Web Transferencia (the modal's "Lista Tienda" tab): `tienda.exportar_lista_tienda`

Before, any logged-in user could download them by calling the URL. Driven through the HTTP client.
"""

from __future__ import annotations

import pytest

from app.core.security import get_password_hash
from app.models.usuario import AuthProvider, RolUsuario, Usuario

PERMISOS = {
    "gremio": "tienda.exportar_lista_gremio",
    "sugerido": "tienda.exportar_lista_sugerido",
    "web_transferencia": "tienda.exportar_lista_tienda",
}

EXPORTS = [
    pytest.param("gremio", "/api/exportar-lista-gremio", id="gremio"),
    pytest.param("sugerido", "/api/exportar-lista-sugerido", id="sugerido"),
    pytest.param("web_transferencia", "/api/exportar-lista-web-transferencia", id="web_transferencia"),
]


def _headers(user: Usuario) -> dict:
    from tests.conftest import make_access_token

    return {"Authorization": f"Bearer {make_access_token(user)}"}


@pytest.fixture()
def usuario(db, rol_ventas) -> Usuario:
    user = Usuario(
        username="exportador_tienda",
        email="exportador_tienda@example.com",
        nombre="exportador_tienda",
        password_hash=get_password_hash("TestPass123!"),
        rol=RolUsuario.VENTAS,
        rol_id=rol_ventas.id,
        auth_provider=AuthProvider.LOCAL,
        activo=True,
    )
    db.add(user)
    db.commit()
    return user


class TestPermisoPorLista:
    @pytest.mark.parametrize("kind,path", EXPORTS)
    def test_without_its_permission_is_403(self, client, db, usuario, grant_permiso, rol_ventas, kind, path) -> None:
        # Every other Tienda export permission, so only this list's own code is missing.
        for other, codigo in PERMISOS.items():
            if other != kind:
                grant_permiso(rol_ventas, codigo)

        resp = client.get(path, headers=_headers(usuario))

        assert resp.status_code == 403

    @pytest.mark.parametrize("kind,path", EXPORTS)
    def test_with_its_permission_passes_the_gate(self, client, usuario, grant_permiso, rol_ventas, kind, path) -> None:
        grant_permiso(rol_ventas, PERMISOS[kind])

        resp = client.get(path, headers=_headers(usuario))

        assert resp.status_code != 403, resp.text
