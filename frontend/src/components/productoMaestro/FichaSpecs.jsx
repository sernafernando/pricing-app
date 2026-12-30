import { useEffect, useId, useRef, useState } from 'react';
import { Lock } from 'lucide-react';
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

const DIA = new Intl.DateTimeFormat('es-AR', { day: '2-digit', month: '2-digit', year: 'numeric' });

/** Who fixed it and when; "a mano" when there is no record of it. */
const porQuien = (fijo) => (fijo ? `${fijo.usuario ?? 'Usuario borrado'}, ${DIA.format(new Date(fijo.fecha))}` : 'a mano');

function Fijo({ children }) {
  return (
    <span className={f.fijo}>
      <Lock size={12} strokeWidth={1.5} aria-hidden="true" />
      <span>{children}</span>
    </span>
  );
}

function Spec({ campo, info, edits, editable, heredado, onValor, onNoAplica, onFijar, onSoltar, enviando, sugerencias, onSugerir }) {
  const { na, valor, editado, naEditado } = specActual(campo, edits);
  const vacio = valor.trim() === '';
  const manualSinGuardar = editado && !na;
  const deLaBase = campo.origen === 'base' && heredado;
  const tag = deLaBase ? TAG.base : na ? 'No aplica' : manualSinGuardar ? 'Manual · sin guardar' : vacio ? 'Sin dato' : TAG[campo.origen] ?? 'Manual';
  const tagCls = deLaBase ? TAG_CLS.base : na ? m.oNa : manualSinGuardar ? m.oManual : vacio ? m.oNone : TAG_CLS[campo.origen] ?? m.oManual;
  const unidad = !na && info?.unidad ? UNIDAD[info.unidad] ?? info.unidad : null;
  const categorico = info?.tipo === 'categorico';
  // What a person saved is fixed, left empty too; a pending edit will be, when it is saved.
  const guardado = !heredado && !na && !editado;
  const fijo = guardado && campo.origen === 'manual';
  const nombre = `${campo.grupo} ${campo.etiqueta}`;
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
          aria-label={nombre}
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
        <>
          {campo.origen === 'codigo' && <span className={v.base}>{`Base: ${valorSpec(campo.campo, campo.valor_base) ?? 'sin dato'}`}</span>}
          {campo.fijo_en_la_base && <Fijo>Fijo en la base</Fijo>}
        </>
      ) : (
        <span className={f.pie}>
          <label className={m.na}>
            <input className={m.chk} type="checkbox" checked={na} disabled={!editable} onChange={() => onNoAplica(campo.campo, !na)} />
            No aplica
          </label>
          {editable && guardado && !fijo && !vacio && (
            <button type="button" className={m.lnk} aria-label={`Fijar ${nombre}`} disabled={enviando} onClick={() => onFijar(campo)}>
              Fijar
            </button>
          )}
          {fijo && editable && (
            <button type="button" className={m.lnk} aria-label={`Soltar ${nombre}`} disabled={enviando} onClick={() => onSoltar(campo)}>
              Soltar
            </button>
          )}
        </span>
      )}
      {fijo && <Fijo>{`Fijo · ${porQuien(campo.fijo)}`}</Fijo>}
    </div>
  );
}

/**
 * The ficha's "Specs técnicas" tab (notebooks and PCs): the fields grouped by component, each with its origin
 * (ML, ERP name, combo, manual) and "No aplica" so an empty field that does not apply still counts as complete.
 * Categorical fields suggest the normalized values; a new value is checked by the server.
 *
 * "Fijar" keeps the value on screen from the automatic load, and "Soltar" gives it back: both at once, without
 * "Guardar". A fixed field says who fixed it and when.
 *
 * A notebook variant shows its base's data and what its code changes, both read-only: they are corrected in the base.
 * Editing a base says which variants the save corrects.
 *
 * @param {object} props
 * @param {object} props.specs The read of `GET /producto-specs/{item_id}`.
 * @param {Record<string, object>} props.info `/producto-specs/campos` by field name (type and unit).
 * @param {(campo: object) => void} props.onFijar
 * @param {(campo: object) => void} props.onSoltar
 * @param {boolean} props.enviando A request is in flight: "Fijar" and "Soltar" wait.
 * @param {(itemId: number) => void} [props.onAbrir] Opens the ficha of another product: the variant's base.
 */
export default function FichaSpecs({ specs, info, edits, onValor, onNoAplica, onFijar, onSoltar, enviando, onAbrir }) {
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
                  onFijar={onFijar}
                  onSoltar={onSoltar}
                  enviando={enviando}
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
