"""GET /api/productos/{item_id}/auditoria: a product's audit history, the one the old Productos page showed and the
"Auditoría" tab of the Publicaciones ML and Tienda panels shows (handoffs/auditoria-pestana-tarea.md S1-S4).

Without paging params it answers as it always did (every row, newest first); `limit`/`offset` page it for the tab, and
`mla` narrows it to the rows that name one publication (PxQ, ML links, shipping choice)."""

from datetime import datetime, timedelta

import pytest

from app.models.auditoria import Auditoria, TipoAccion


@pytest.fixture(autouse=True)
def pantallas_de_productos(rol_ventas, rol_admin, grant_permiso):
    """Audit, price calculators and stats ask for the permission of a screen that calls them (#2742 sweep):
    Productos, /ultimos-cambios, /test-stats-dinamicos. The test roles get them; cost visibility is unchanged. No
    leading underscore: `test_productos_auditoria_postgres.py` reuses this module with `import *`."""
    for rol in (rol_ventas, rol_admin):
        for codigo in ("productos.ver", "productos.ver_auditoria", "admin.sincronizar"):
            grant_permiso(rol, codigo)


URL = "/api/productos/{}/auditoria"
INICIO = datetime(2026, 12, 1, 12, 0, 0)


@pytest.fixture()
def filas(db, admin_user):
    """Six rows of product 4509 (oldest first) and one of another product."""
    datos = [
        (TipoAccion.MODIFICAR_PRECIO_CLASICA, {"precio": 100}, {"precio": 110}, None),
        (TipoAccion.PXQ_PRECIO_PUBLICADO, None, {"mla": "MLA111", "precio": 120}, None),
        (TipoAccion.ML_VINCULO_MANUAL, None, {"mla": "MLA222"}, "vinculado a mano"),
        (TipoAccion.MODIFICACION_MASIVA, {"markup": 10}, {"markup": 12}, "ajuste masivo"),
        (TipoAccion.PXQ_PRECIO_PUBLICADO, None, {"mla": "MLA111", "precio": 130}, None),
        # Shipping that stops following MLA111: it names it only before the change.
        (TipoAccion.ENVIO_PRODUCTO_ELECCION, {"modo": "mla", "mla": "MLA111"}, {"modo": "max", "mla": None}, None),
    ]
    rows = []
    for i, (tipo, antes, despues, comentario) in enumerate(datos):
        rows.append(
            Auditoria(
                item_id=4509,
                usuario_id=admin_user.id,
                tipo_accion=tipo,
                valores_anteriores=antes,
                valores_nuevos=despues,
                es_masivo=tipo == TipoAccion.MODIFICACION_MASIVA,
                productos_afectados=37 if tipo == TipoAccion.MODIFICACION_MASIVA else None,
                comentario=comentario,
                fecha=INICIO + timedelta(hours=i),
            )
        )
    rows.append(
        Auditoria(
            item_id=9999,
            usuario_id=admin_user.id,
            tipo_accion=TipoAccion.MODIFICAR_PRECIO_WEB,
            valores_nuevos={"mla": "MLA111"},
            fecha=INICIO,
        )
    )
    db.add_all(rows)
    db.flush()
    return rows


def _tipos(resp) -> list[str]:
    return [r["tipo_accion"] for r in resp.json()]


def test_without_paging_every_row_of_the_product_newest_first_as_before(client, admin_auth_headers, filas, admin_user):
    resp = client.get(URL.format(4509), headers=admin_auth_headers)

    assert resp.status_code == 200
    body = resp.json()
    assert [r["valores_nuevos"] for r in body] == [f.valores_nuevos for f in reversed(filas[:6])]
    primera = body[0]
    assert primera["usuario_nombre"] == admin_user.nombre
    assert primera["usuario_email"] == admin_user.email
    assert primera["item_id"] == 4509
    assert primera["tipo_accion"] == "envio_producto_eleccion"


def test_limit_and_offset_page_it_newest_first(client, admin_auth_headers, filas):
    primera = client.get(URL.format(4509), headers=admin_auth_headers, params={"limit": 2})
    segunda = client.get(URL.format(4509), headers=admin_auth_headers, params={"limit": 2, "offset": 2})
    ultima = client.get(URL.format(4509), headers=admin_auth_headers, params={"limit": 2, "offset": 4})

    assert _tipos(primera) == ["envio_producto_eleccion", "pxq_precio_publicado"]
    assert _tipos(segunda) == ["modificacion_masiva", "ml_vinculo_manual"]
    assert _tipos(ultima) == ["pxq_precio_publicado", "modificar_precio_clasica"]


def test_mla_keeps_only_the_rows_naming_that_publication_before_or_after(client, admin_auth_headers, filas):
    resp = client.get(URL.format(4509), headers=admin_auth_headers, params={"mla": "MLA111"})

    assert resp.status_code == 200
    assert _tipos(resp) == ["envio_producto_eleccion", "pxq_precio_publicado", "pxq_precio_publicado"]
    assert [r["valores_nuevos"].get("precio") for r in resp.json()] == [None, 130, 120]


def test_a_bulk_row_says_so_and_how_many_products_it_reached(client, admin_auth_headers, filas):
    body = client.get(URL.format(4509), headers=admin_auth_headers).json()

    masiva = next(r for r in body if r["tipo_accion"] == "modificacion_masiva")
    assert masiva["es_masivo"] is True
    assert masiva["productos_afectados"] == 37
    assert masiva["comentario"] == "ajuste masivo"
    assert all(r["es_masivo"] is False for r in body if r["tipo_accion"] != "modificacion_masiva")


@pytest.mark.parametrize("params", [{"limit": 0}, {"limit": 501}, {"offset": -1}])
def test_out_of_range_paging_is_a_422(client, admin_auth_headers, params):
    assert client.get(URL.format(4509), headers=admin_auth_headers, params=params).status_code == 422


def test_needs_a_logged_in_user(client):
    assert client.get(URL.format(4509)).status_code in (401, 403)


# `auditoria.item_id` is shared: customers, WhatsApp chats and internal numbers and users write their own ids there.
OTRA_ENTIDAD = [
    TipoAccion.WHATSAPP_INTERNO_AGREGADO,
    TipoAccion.WHATSAPP_CHAT_ESTADO,
    TipoAccion.CLIENTE_CONTACTO_AGREGADO,
    TipoAccion.LLAMADA_ESCUCHADA,
    TipoAccion.USUARIO_VENDEDOR_VINCULADO,
]


@pytest.fixture()
def filas_otra_entidad(db, admin_user):
    """Rows of other entities whose id happens to be 4509, newer than every product row."""
    rows = [
        Auditoria(
            item_id=4509,
            usuario_id=admin_user.id,
            tipo_accion=tipo,
            valores_nuevos={"etiqueta": "Adri", "telefono": "5491100000000"},
            fecha=INICIO + timedelta(days=1, hours=i),
        )
        for i, tipo in enumerate(OTRA_ENTIDAD)
    ]
    db.add_all(rows)
    db.flush()
    return rows


def test_rows_of_other_entities_with_the_same_id_are_not_the_products(
    client, admin_auth_headers, filas, filas_otra_entidad
):
    todas = client.get(URL.format(4509), headers=admin_auth_headers)
    pagina = client.get(URL.format(4509), headers=admin_auth_headers, params={"limit": 2})

    assert todas.status_code == 200
    assert "whatsapp_interno_agregado" not in _tipos(todas)
    assert [r["valores_nuevos"] for r in todas.json()] == [f.valores_nuevos for f in reversed(filas[:6])]
    assert _tipos(pagina) == ["envio_producto_eleccion", "pxq_precio_publicado"]


def test_latest_changes_list_a_tn_unpublish_linked_to_no_product_of_ours(client, admin_auth_headers, db, admin_user):
    def fila(tipo, horas, **columnas):
        return Auditoria(usuario_id=admin_user.id, tipo_accion=tipo, fecha=INICIO + timedelta(hours=horas), **columnas)

    db.add_all(
        [
            fila(TipoAccion.MODIFICAR_PRECIO_CLASICA, 0, item_id=4509),
            fila(TipoAccion.TN_DESPUBLICAR, 1, item_id=None, entidad_tipo="tn_producto", entidad_id=556),
            fila(TipoAccion.WHATSAPP_INTERNO_AGREGADO, 2, item_id=None, entidad_tipo="whatsapp_interno", entidad_id=12),
        ]
    )
    db.flush()

    body = client.get("/api/auditoria/ultimos-cambios", headers=admin_auth_headers).json()

    assert [r["tipo_accion"] for r in body] == ["tn_despublicar", "modificar_precio_clasica"]
    tn = body[0]
    assert (tn["item_id"], tn["entidad_tipo"], tn["entidad_id"]) == (None, "tn_producto", 556)
    assert tn["descripcion"] == "Producto de Tienda Nube 556 (sin producto vinculado)"


def test_every_action_says_whether_its_item_id_is_a_product():
    from app.models.auditoria import TIPOS_DE_OTRA_ENTIDAD, TIPOS_DE_PRODUCTO

    assert TIPOS_DE_PRODUCTO.isdisjoint(TIPOS_DE_OTRA_ENTIDAD)
    assert TIPOS_DE_PRODUCTO | TIPOS_DE_OTRA_ENTIDAD == set(TipoAccion)
    assert set(OTRA_ENTIDAD) <= TIPOS_DE_OTRA_ENTIDAD
