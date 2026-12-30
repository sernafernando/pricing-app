"""`app.scripts.backfill_auditoria_entidad`: old non-product audit rows carry their entity in `item_id`; the script
counts them (dry run, the default) or moves the id to `entidad_tipo`/`entidad_id` (`--apply`), never touching product
rows or rows already moved."""

import json
from datetime import datetime

import pytest

from app.models.auditoria import ENTIDAD_POR_TIPO, TIPOS_DE_OTRA_ENTIDAD, Auditoria, TipoAccion
from app.models.tienda_nube_producto import TiendaNubeProducto
from app.scripts.backfill_auditoria_entidad import main, run

SIN_TN = {"con_producto": 0, "sin_producto": 0, "filas_nuevas": 0}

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
        "tn_despublicar": SIN_TN,
    }
    assert _estado(db, filas["interno"]) == (12, None, None)


def test_apply_moves_the_entity_id_out_of_item_id_and_a_second_run_moves_nothing(db, filas, tmp_path):
    assert run(lambda: db, apply=True, backup=tmp_path / "backup.json")["total"] == 4

    assert _estado(db, filas["interno"]) == (None, "whatsapp_interno", 12)
    assert _estado(db, filas["chat"]) == (None, "whatsapp_chat", 7)
    assert _estado(db, filas["cliente"]) == (None, "cliente", 200)
    assert _estado(db, filas["usuario"]) == (None, "usuario", 3)
    assert _estado(db, filas["producto"]) == (12, None, None)
    assert _estado(db, filas["nueva"]) == (None, "whatsapp_interno", 13)
    assert run(lambda: db, apply=False) == {"dry_run": True, "filas": {}, "total": 0, "tn_despublicar": SIN_TN}


@pytest.fixture()
def filas_tn(db, admin_user):
    """Old TN unpublish rows: TN's product id in `item_id`. TN product 555 has variants of our items 4509 and 4510;
    TN product 556 is linked to none of ours."""
    for variante, item in ((1, 4509), (2, 4510), (3, None)):
        db.add(TiendaNubeProducto(product_id=555, variant_id=variante, item_id=item))
    db.add(TiendaNubeProducto(product_id=556, variant_id=4, item_id=None))
    rows = {
        "vinculada": Auditoria(
            item_id=555,
            usuario_id=admin_user.id,
            tipo_accion=TipoAccion.TN_DESPUBLICAR,
            valores_anteriores={"published": True},
            valores_nuevos={"published": False},
            comentario="TN unpublish product_id=555: status=submitted",
            fecha=FECHA,
        ),
        "suelta": Auditoria(item_id=556, usuario_id=admin_user.id, tipo_accion=TipoAccion.TN_DESPUBLICAR, fecha=FECHA),
    }
    db.add_all(rows.values())
    db.commit()
    return {nombre: row.id for nombre, row in rows.items()}


def _tn(db):
    filas = db.query(Auditoria).filter(Auditoria.tipo_accion == TipoAccion.TN_DESPUBLICAR).populate_existing()
    return sorted(
        ((f.item_id or 0, f.entidad_tipo, f.entidad_id, f.valores_nuevos, f.comentario, f.fecha) for f in filas),
        key=lambda t: (t[2] or 0, t[0]),
    )


def test_dry_run_counts_old_tn_unpublish_rows_by_link_and_changes_nothing(db, filas_tn):
    antes = _tn(db)

    assert run(lambda: db, apply=False) == {
        "dry_run": True,
        "filas": {"tn_despublicar": 2},
        "total": 2,
        "tn_despublicar": {"con_producto": 1, "sin_producto": 1, "filas_nuevas": 1},
    }
    assert _tn(db) == antes


def test_apply_points_an_old_tn_unpublish_at_each_linked_product_of_ours(db, filas_tn, tmp_path):
    resumen = run(lambda: db, apply=True, backup=tmp_path / "backup.json")
    assert resumen["tn_despublicar"] == {"con_producto": 1, "sin_producto": 1, "filas_nuevas": 1}

    texto = "TN unpublish product_id=555: status=submitted"
    assert _tn(db) == [
        (4509, "tn_producto", 555, {"published": False}, texto, FECHA),
        (4510, "tn_producto", 555, {"published": False}, texto, FECHA),
        (0, "tn_producto", 556, None, None, FECHA),
    ]
    assert _estado(db, filas_tn["vinculada"]) == (4509, "tn_producto", 555)
    assert run(lambda: db, apply=False)["total"] == 0


def test_apply_without_a_backup_is_refused_and_changes_nothing(db, filas):
    with pytest.raises(SystemExit):
        main(["--apply"])
    with pytest.raises(ValueError, match="--backup"):
        run(lambda: db, apply=True)

    assert _estado(db, filas["interno"]) == (12, None, None)


def test_an_existing_backup_file_is_never_overwritten_and_nothing_changes(db, filas, tmp_path):
    backup = tmp_path / "backup.json"
    backup.write_text("previous")

    with pytest.raises(SystemExit):
        main(["--apply", "--backup", str(backup)])
    with pytest.raises(FileExistsError):
        run(lambda: db, apply=True, backup=backup)

    assert backup.read_text() == "previous"
    assert _estado(db, filas["interno"]) == (12, None, None)


def test_the_backup_holds_every_row_it_changes_as_it_was_before(db, filas, filas_tn, admin_user, tmp_path):
    backup = tmp_path / "backup.json"
    usuario_id = admin_user.id  # the script closes the session

    run(lambda: db, apply=True, backup=backup)

    guardadas = {fila["id"]: fila for fila in json.loads(backup.read_text())["updated_rows"]}
    movidas = ("interno", "chat", "cliente", "usuario")
    assert set(guardadas) == {filas[n] for n in movidas} | {filas_tn["vinculada"], filas_tn["suelta"]}
    assert guardadas[filas["interno"]] == {
        "id": filas["interno"],
        "item_id": 12,
        "usuario_id": usuario_id,
        "tipo_accion": "WHATSAPP_INTERNO_AGREGADO",
        "valores_anteriores": None,
        "valores_nuevos": None,
        "es_masivo": False,
        "productos_afectados": None,
        "entidad_tipo": None,
        "entidad_id": None,
        "comentario": None,
        "fecha": "2026-12-04T03:54:00",
    }
    tn = guardadas[filas_tn["vinculada"]]
    assert (tn["item_id"], tn["entidad_id"], tn["valores_anteriores"]) == (555, None, {"published": True})


def test_the_backup_lists_the_ids_of_the_rows_it_inserts(db, filas_tn, tmp_path):
    backup = tmp_path / "backup.json"

    run(lambda: db, apply=True, backup=backup)

    copias = db.query(Auditoria.id).filter(Auditoria.tipo_accion == TipoAccion.TN_DESPUBLICAR)
    copias = {id_ for (id_,) in copias} - set(filas_tn.values())
    assert len(copias) == 1  # the copy of TN product 555's row for our second linked item, 4510
    assert json.loads(backup.read_text())["inserted_ids"] == sorted(copias)


def test_a_dry_run_with_a_backup_is_refused(db, filas, tmp_path):
    backup = tmp_path / "backup.json"

    with pytest.raises(SystemExit):
        main(["--backup", str(backup)])
    with pytest.raises(ValueError, match="--backup"):
        run(lambda: db, apply=False, backup=backup)

    assert not backup.exists()
    assert _estado(db, filas["interno"]) == (12, None, None)


def test_every_other_entity_action_names_its_entity():
    assert set(ENTIDAD_POR_TIPO) == TIPOS_DE_OTRA_ENTIDAD
    assert set(ENTIDAD_POR_TIPO.values()) == {
        "cliente",
        "whatsapp_chat",
        "whatsapp_interno",
        "whatsapp_linea",
        "usuario",
        "tn_producto",
        "tn_vinculo",
        "mail_buzon",
        "mail_mensaje",
        "gbp_ws_vendedor",
        "cliente_alta",
        "specs_base",
        "specs_producto",
    }
