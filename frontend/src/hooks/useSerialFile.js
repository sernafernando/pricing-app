import { useRef, useState } from 'react';
import { mensajeError } from '../components/ventasFueraPdf/formato';
import api from '../services/api';

const FORM = { headers: { 'Content-Type': 'multipart/form-data' } };
const START = { product: null, file: null, choices: {}, preview: null, result: null };

/** The product, to load another file of it: what went in is no longer missing. */
function withLess(product, [column]) {
  const missing = (product?.missing ?? 0) - column.enters;
  return missing > 0 ? { ...product, missing } : null;
}

/** A file with serials: every change (the file, its product, an answer) asks again how it would be, and nothing is saved
 * until `save`. With `multiple` the products come in the file; without it, `product` is needed. */
export default function useSerialFile({ multiple, purchaseId, operatorId }) {
  const [state, setState] = useState(START);
  const [busy, setBusy] = useState(false);
  const [saving, setSaving] = useState(false); // nothing can change until it is known what was saved
  const [error, setError] = useState(null);
  const turn = useRef(0); // only the last question's answer counts

  const send = async (next, save) => {
    const mine = ++turn.current;
    const form = new FormData();
    form.append('file', next.file);
    form.append('choices', JSON.stringify(next.choices));
    form.append('save', save);
    if (!multiple) form.append('item_id', next.product.item_id);
    if (purchaseId) form.append('pedido_id', purchaseId);
    if (operatorId) form.append('operador_id', operatorId);
    setBusy(true);
    setSaving(save);
    try {
      const { data } = await api.post('/serial-units/file', form, FORM);
      if (mine === turn.current) setState(save ? { ...next, product: withLess(next.product, data.columns), preview: null, result: data.columns } : { ...next, preview: data.columns });
    } catch (err) {
      if (mine !== turn.current) return;
      setError(
        save && !err.response
          ? 'Se cortó la conexión y no sabemos si se guardó. Subí el archivo de nuevo: las que ya entraron no se cargan dos veces.'
          : mensajeError(err, 'No se pudo leer el archivo. Probá de nuevo.'),
      );
    } finally {
      if (mine === turn.current) {
        setBusy(false);
        setSaving(false);
      }
    }
  };

  const change = (patch) => {
    if (saving) return;
    const next = { ...state, preview: null, result: null, ...patch };
    turn.current += 1;
    setBusy(false);
    setError(null);
    setState(next);
    if (next.file && (multiple || next.product)) send(next, false);
  };

  return {
    ...state,
    busy,
    saving,
    error,
    setProduct: (product) => change({ product, choices: {} }),
    setFile: (file) => change({ file, choices: {} }),
    /** `index`: the column of the preview; `answer`: its product or its purchase. */
    answer: (index, answer) => change({ choices: { ...state.choices, [index]: { ...state.choices[index], ...answer } } }),
    save: () => {
      setError(null);
      send(state, true);
    },
    restart: () => change({ file: null, choices: {} }),
  };
}
