"""The folders migration's place in the orchestrator's chain (... -> 0119 crm_clasificaciones -> 0112
whatsapp_derivaciones -> 0113 whatsapp_carpetas): it follows the hand-off migration (W4), and the chain keeps one
alembic head (two migrations on one parent = two heads, and `alembic upgrade head` refuses to run)."""

import ast
import importlib.util
from pathlib import Path

VERSIONS = Path(__file__).resolve().parents[2] / "alembic" / "versions"
MIGRATION = VERSIONS / "20270113_whatsapp_carpetas.py"


def _revisiones(archivo: Path) -> tuple[object, object]:
    """`revision` and `down_revision` read from the file's source, without importing it."""
    valores: dict[str, object] = {}
    for nodo in ast.parse(archivo.read_text(encoding="utf-8")).body:
        destino = nodo.target if isinstance(nodo, ast.AnnAssign) else None
        if isinstance(nodo, ast.Assign) and len(nodo.targets) == 1:
            destino = nodo.targets[0]
        if isinstance(destino, ast.Name) and destino.id in ("revision", "down_revision") and nodo.value is not None:
            valores[destino.id] = ast.literal_eval(nodo.value)
    return valores.get("revision"), valores.get("down_revision")


def test_the_folders_migration_follows_the_hand_off_migration() -> None:
    spec = importlib.util.spec_from_file_location("m20270113", MIGRATION)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.revision == "20270113_whatsapp_carpetas"
    assert module.down_revision == "20270112_whatsapp_derivaciones"


def test_the_chain_keeps_a_single_head_and_the_folders_migration_has_one_child() -> None:
    """When a later migration lands on top (0125 ventas_fuera_doc_identidad), 0113 stops being the head: the chain
    still has exactly one head, and exactly one migration follows the folders one (two children = two heads)."""
    revisiones, padres, hijos = set(), set(), []
    for archivo in VERSIONS.glob("*.py"):
        revision, down = _revisiones(archivo)
        if revision is None:
            continue
        revisiones.add(revision)
        downs = down if isinstance(down, (tuple, list)) else [down]
        padres.update(downs)
        if "20270113_whatsapp_carpetas" in downs:
            hijos.append(revision)
    assert len(revisiones - padres) == 1
    assert hijos == ["20270125_ventas_fuera_doc_identidad"]
