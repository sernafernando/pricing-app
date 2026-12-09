"""`app.scripts.backfill_auditoria_entidad`: old non-product audit rows carry their entity in `item_id`; the script
counts them (dry run, the default) or moves the id to `entidad_tipo`/`entidad_id` (`--apply`), never touching product
rows or rows already moved."""

from datetime import datetime

import pytest

from app.models.auditoria import ENTIDAD_POR_TIPO, TIPOS_DE_OTRA_ENTIDAD, Auditoria, TipoAccion
from app.scripts.backfill_auditoria_entidad import run

FECHA = datetime(2026, 12, 4, 3, 54)


@pytest.fixture()
def filas(db, admin_user):
    def fila(tipo, item_id, **extra):
        return Auditoria(item_id=item_id, usuario_id=admin_user.id, tipo_accion=tipo, fecha=FECHA, **extra)

    rows = {
        "interno": fila(TipoAccion.WHATSAPP_INTERNO_AGREGADO, 12),
        "chat": fila(TipoAccion.WHATSAPP_CHAT_ESTADO, 7),
        "cliente": fila(TipoAccion.CLIENTE_CONTACTO_AGREGADO, 200),
        "usuario": fila(TipoAccion.USUARIO_VENDEDOR_VINCULADO, 3),
        "producto": fila(TipoAccion.MODIFICAR_PRECIO_CLASICA, 12),
        "nueva": fila(TipoAccion.WHATSAPP_INTERNO_AGREGADO, None, entidad_tipo="whatsapp_interno", entidad_id=13),
    }
    db.add_all(rows.values())
    db.commit()
    return {nombre: row.id for nombre, row in rows.items()}  # the script closes the session: rows are read by id


def _estado(db, row_id):
    row = db.get(Auditoria, row_id, populate_existing=True)
    return (row.item_id, row.entidad_tipo, row.entidad_id)


def test_dry_run_counts_per_action_and_changes_nothing(db, filas):
    resumen = run(lambda: db, apply=False)

    assert resumen == {
        "dry_run": True,
        "filas": {
            "whatsapp_interno_agregado": 1,
            "whatsapp_chat_estado": 1,
            "cliente_contacto_agregado": 1,
            "usuario_vendedor_vinculado": 1,
        },
        "total": 4,
    }
    assert _estado(db, filas["interno"]) == (12, None, None)


def test_apply_moves_the_entity_id_out_of_item_id_and_a_second_run_moves_nothing(db, filas):
    assert run(lambda: db, apply=True)["total"] == 4

    assert _estado(db, filas["interno"]) == (None, "whatsapp_interno", 12)
    assert _estado(db, filas["chat"]) == (None, "whatsapp_chat", 7)
    assert _estado(db, filas["cliente"]) == (None, "cliente", 200)
    assert _estado(db, filas["usuario"]) == (None, "usuario", 3)
    assert _estado(db, filas["producto"]) == (12, None, None)
    assert _estado(db, filas["nueva"]) == (None, "whatsapp_interno", 13)
    assert run(lambda: db, apply=False) == {"dry_run": True, "filas": {}, "total": 0}


def test_every_other_entity_action_names_its_entity():
    assert set(ENTIDAD_POR_TIPO) == TIPOS_DE_OTRA_ENTIDAD
    assert set(ENTIDAD_POR_TIPO.values()) == {"cliente", "whatsapp_chat", "whatsapp_interno", "usuario", "tn_producto"}
