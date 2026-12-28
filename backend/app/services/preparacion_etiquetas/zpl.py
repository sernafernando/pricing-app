"""Reading the text of ML's labels: where each label ends and which shipment it is of."""

import json
import re

# Colecta's QR regex: "id" may come after carrier_data; it also matches the Flex QRs ("id" first).
from app.api.endpoints.etiquetas_colecta import QR_JSON_REGEX

# One label of a ZPL text: everything up to and including its `^XZ` (a label starts at `^XA`, ends at `^XZ`).
ETIQUETA = re.compile(r".*?\^XZ", re.DOTALL)


def ids_en_zpl(zpl: str) -> set[str]:
    """shipping_ids of the ML label QRs in a ZPL text (the same QR the uploads read)."""
    ids = set()
    for raw in QR_JSON_REGEX.findall(zpl):
        try:
            ids.add(str(json.loads(raw)["id"]))
        except (ValueError, KeyError):
            continue
    return ids
