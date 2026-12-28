import { useEffect, useId, useRef, useState } from 'react';
import { productoSpecsAPI } from '../../services/api';
import { specActual } from './fichaEdits';
import { ImpactoEnVariantes, VarianteDe } from './FichaVariantes';
import { valorSpec } from './variantes';
import m from './maestro.module.css';
import f from './Ficha.module.css';
import v from './FichaVariantes.module.css';

const TAG = { ml: 'ML', erp_name: 'ERP', combo: 'Combo', manual: 'Manual', base: 'Base', codigo: 'Código' };
const TAG_CLS = { ml: m.oMl, erp_name: m.oGbp, combo: m.oTn, manual: m.oManual, base: v.oBase, codigo: m.oOv };
// The spec units as the mock writes them.
const UNIDAD = { pulgadas: 'pulg.' };

function Spec({ campo, info, edits, editable, heredado, onValor, onNoAplica, sugerencias, onSugerir }) {
  const { na, valor, editado, naEditado } = specActual(campo, edits);
  const vacio = valor.trim() === '';
  const manualSinGuardar = editado && !na;
  const deLaBase = campo.origen === 'base' && heredado;
  const tag = deLaBase ? TAG.base : na ? 'No aplica' : manualSinGuardar ? 'Manual · sin guardar' : vacio ? 'Sin dato' : TAG[campo.origen] ?? 'Manual';
  const tagCls = deLaBase ? TAG_CLS.base : na ? m.oNa : manualSinGuardar ? m.oManual : vacio ? m.oNone : TAG_CLS[campo.origen] ?? m.oManual;
  const unidad = !na && info?.unidad ? UNIDAD[info.unidad] ?? info.unidad : null;
  const categorico = info?.tipo === 'categorico';
  const baseId = useId();
  const listId = categorico ? `${baseId}-valores` : undefined;
  const inpCls = [m.inp, unidad && m.inpUnit, (editado || naEditado) && m.inpDirty, vacio && m.inpEmpty, heredado && (campo.origen === 'codigo' ? m.inpOv : v.inpHeredado)].filter(Boolean).join(' ');

  return (
    <div className={f.spec} data-spec={campo.campo}>
      <span className={f.campoHead}>
        <span>{campo.etiqueta}</span>
        <span className={`${m.tag} ${tagCls}`}>{tag}</span>
      </span>
      <span className={m.inpWrap}>
        <input
          className={inpCls}
          value={valor}
          placeholder={na ? 'No aplica' : 'Sin dato'}
          aria-label={`${campo.grupo} ${campo.etiqueta}`}
          disabled={na || (!editable && !heredado)}
          readOnly={heredado}
          list={listId}
          inputMode={info?.tipo === 'numerico' ? 'decimal' : undefined}
          onFocus={categorico && !heredado ? () => onSugerir(campo.campo) : undefined}
          onChange={(e) => onValor(campo.campo, e.target.value)}
        />
        {unidad && <span className={m.unit}>{unidad}</span>}
      </span>
      {categorico && (
        <datalist id={listId}>
          {(sugerencias[campo.campo] ?? []).map((v) => (
            <option key={String(v)} value={String(v)} />
          ))}
        </datalist>
      )}
      {heredado ? (
        campo.origen === 'codigo' && <span className={v.base}>{`Base: ${valorSpec(campo.campo, campo.valor_base) ?? 'sin dato'}`}</span>
      ) : (
        <label className={m.na}>
          <input className={m.chk} type="checkbox" checked={na} disabled={!editable} onChange={() => onNoAplica(campo.campo, !na)} />
          No aplica
        </label>
      )}
    </div>
  );
}

/**
 * The ficha's "Specs técnicas" tab (notebooks and PCs): the fields grouped by component, each with its origin
 * (ML, ERP name, combo, manual) and "No aplica" so an empty field that does not apply still counts as complete.
 * Categorical fields suggest the normalized values; a new value is checked by the server.
 *
 * A notebook variant shows its base's data and what its code changes, both read-only: they are corrected in the base.
 * Editing a base says which variants the save corrects.
 *
 * @param {object} props
 * @param {object} props.specs The read of `GET /producto-specs/{item_id}`.
 * @param {Record<string, object>} props.info `/producto-specs/campos` by field name (type and unit).
 * @param {(itemId: number) => void} [props.onAbrir] Opens the ficha of another product: the variant's base.
 */
export default function FichaSpecs({ specs, info, edits, onValor, onNoAplica, onAbrir }) {
  const [sugerencias, setSugerencias] = useState({});
  const variante = specs.variante_de?.hereda ? specs.variante_de : null;
  const heredado = (campo) => variante != null && !variante.editables.includes(campo);
  const grupos = [...new Set(specs.campos.map((c) => c.grupo))];

  const montado = useRef(true);
  useEffect(() => {
    montado.current = true;
    return () => {
      montado.current = false;
    };
  }, []);

  const sugerir = (campo) => {
    if (campo in sugerencias) return;
    setSugerencias((prev) => ({ ...prev, [campo]: [] }));
    productoSpecsAPI
      .valores(campo)
      .then(({ data }) => montado.current && setSugerencias((prev) => ({ ...prev, [campo]: data })))
      .catch(() => {});
  };

  return (
    <div className={f.cuerpo}>
      {variante && <VarianteDe variante={variante} campos={specs.campos} onAbrir={onAbrir} />}
      <ImpactoEnVariantes specs={specs} info={info} edits={edits} />
      {grupos.map((grupo) => {
        const campos = specs.campos.filter((c) => c.grupo === grupo);
        const listos = campos.filter((c) => {
          const actual = specActual(c, edits);
          return actual.na || actual.valor.trim() !== '';
        }).length;
        return (
          <fieldset key={grupo} className={f.seccion} aria-label={`${grupo} ${listos} / ${campos.length}`}>
            <legend className={f.legend}>
              {grupo} <span className={`${m.mono} ${f.legendFrac}`}>{`${listos} / ${campos.length}`}</span>
            </legend>
            <div className={f.grillaSpecs}>
              {campos.map((campo) => (
                <Spec
                  key={campo.campo}
                  campo={campo}
                  info={info[campo.campo]}
                  edits={edits}
                  editable={specs.can_edit}
                  heredado={heredado(campo.campo)}
                  onValor={onValor}
                  onNoAplica={onNoAplica}
                  sugerencias={sugerencias}
                  onSugerir={sugerir}
                />
              ))}
            </div>
          </fieldset>
        );
      })}
    </div>
  );
}
