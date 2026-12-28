import { useEffect, useState } from 'react';
import { productoSpecsAPI } from '../../services/api';
import { cortoDe, plural, unidadDe, valorSpec } from './variantes';
import m from './maestro.module.css';
import s from './FichaVariantes.module.css';

const DE_DONDE = { base: 'de la base', codigo: 'de su código' };

const CUANDO = new Intl.DateTimeFormat('es-AR', {
  day: '2-digit',
  month: '2-digit',
  year: 'numeric',
  hour: '2-digit',
  minute: '2-digit',
  hour12: false,
  timeZone: 'America/Argentina/Buenos_Aires',
});

const UN_COMPONENTE = { Procesador: 'otro procesador', 'Sistema operativo': 'otro sistema operativo', 'Placa de video': 'otra placa de video' };

/** Why a value is lost: an empty base value never erases the variant's, only another component or "No aplica" does. */
function porQue(cambio, cambios) {
  if (cambio.origen === 'base') return ': en la base no aplica';
  const otro = cambios.some((c) => c.grupo === cambio.grupo && c.nuevo != null);
  return otro && UN_COMPONENTE[cambio.grupo] ? `: era de ${UN_COMPONENTE[cambio.grupo]}` : '';
}

function Cambio({ cambio, cambios, info }) {
  const valor = (v) => valorSpec(cambio.campo, v, unidadDe(info, cambio.campo));
  const aMano = cambio.origen_hoy === 'manual';
  const seVacia = cambio.nuevo == null;
  const nota = seVacia
    ? `Se pierde${porQue(cambio, cambios)}${aMano ? ' (cargado a mano)' : ''}`
    : `${DE_DONDE[cambio.origen] ?? 'dato propio'}${aMano ? ', pisa lo cargado a mano' : ''}`;
  return (
    <div className={s.cambio}>
      <dt>{`${cambio.grupo}: ${cambio.etiqueta}`}</dt>
      <dd className={m.mono}>{`${valor(cambio.hoy) ?? 'sin dato'} → ${valor(cambio.nuevo) ?? 'sin dato'}`}</dd>
      <dd className={seVacia ? s.pierde : undefined}>{nota}</dd>
    </div>
  );
}

/** What confirming the checks does, variant by variant and field by field. Nothing is written before. */
export function ConfirmarHerencia({ codigoBase, info, seguir, dejar, previa, enviando, onConfirmar, onCancelar }) {
  const total = seguir.length + dejar.length;
  const variantes = previa.datos?.variantes ?? [];
  const frenadas = variantes.some((v) => v.bloqueo);
  const lista = seguir.length === 0 || (previa.datos != null && !frenadas);
  return (
    <section className={s.aviso} aria-label="Qué va a cambiar" aria-live="polite">
      <p className={s.avisoTitulo}>Qué va a cambiar. Todavía no se guardó nada</p>
      {seguir.length > 0 && !previa.datos && !previa.error && <p>Calculando…</p>}
      {previa.error && (
        <p className={m.feedback} role="alert">
          {previa.error}{' '}
          <button type="button" className={m.lnk} onClick={previa.reintentar}>
            Reintentar
          </button>
        </p>
      )}
      {seguir.length > 0 &&
        variantes.map((v) => (
          <div key={v.item_id} className={s.variantePrevia}>
            <h4 className={s.varianteTitulo}>
              <span className={m.mono}>{cortoDe(v.codigo, codigoBase) ?? v.item_id}</span>
              {v.pedida ? ' empieza a seguir a la base' : ' ya sigue a una de estas, y cambia con ella'}
            </h4>
            {v.cambios.length === 0 ? (
              <p>No cambia ningún dato.</p>
            ) : (
              <dl className={s.impacto}>
                {v.cambios.map((c) => (
                  <Cambio key={c.campo} cambio={c} cambios={v.cambios} info={info} />
                ))}
              </dl>
            )}
          </div>
        ))}
      {dejar.map((v) => (
        <div key={v.item_id} className={s.variantePrevia}>
          <h4 className={s.varianteTitulo}>
            <span className={m.mono}>{cortoDe(v.codigo, codigoBase) ?? v.item_id}</span> deja de seguir a la base
          </h4>
          <p>Conserva los datos que tiene. Desde ahí se edita sola y corregir la base no la cambia.</p>
        </div>
      ))}
      <div className={s.botones}>
        <button type="button" className={`${m.btn} ${m.btnPrimary} ${m.btnSmall}`} disabled={!lista || enviando} onClick={onConfirmar}>
          {enviando ? 'Guardando…' : `Confirmar ${plural(total)}`}
        </button>
        <button type="button" className={`${m.btn} ${m.btnSecondary} ${m.btnSmall}`} disabled={enviando} onClick={onCancelar}>
          Cancelar
        </button>
      </div>
    </section>
  );
}

function Evento({ evento, codigoBase, editable, enviando, onDeshacer }) {
  const [pregunta, setPregunta] = useState(false);
  const cuales = (codigos) => codigos.map((c) => cortoDe(c, codigoBase)).join(', ');
  const total = evento.siguen.length + evento.dejan.length;
  const partes = [
    evento.siguen.length > 0 && `${evento.siguen.length === 1 ? 'Empezó' : 'Empezaron'} a seguir a la base: ${cuales(evento.siguen)}`,
    evento.dejan.length > 0 && `${evento.dejan.length === 1 ? 'Dejó' : 'Dejaron'} de seguir a la base: ${cuales(evento.dejan)}`,
  ].filter(Boolean);
  return (
    <li className={s.evento}>
      <span className={s.eventoCuando}>{`${CUANDO.format(new Date(evento.fecha)).replace(', ', ' ')} · ${evento.usuario ?? 'Usuario borrado'}`}</span>
      <span>{`${evento.deshace ? 'Deshecho. ' : ''}${partes.join('. ')}`}</span>
      {editable && evento.se_puede_deshacer && !pregunta && (
        <button type="button" className={m.lnk} disabled={enviando} aria-label={`Deshacer: ${partes.join('. ')}`} onClick={() => setPregunta(true)}>
          Deshacer
        </button>
      )}
      {editable && evento.se_puede_deshacer && pregunta && (
        <span className={s.botones}>
          <span>{total === 1 ? '¿Volver la variante a como estaba?' : `¿Volver las ${plural(total)} a como estaban?`}</span>
          <button type="button" className={m.lnk} disabled={enviando} onClick={() => onDeshacer(evento)}>
            Sí, deshacer
          </button>
          <button type="button" className={m.lnk} disabled={enviando} onClick={() => setPregunta(false)}>
            No
          </button>
        </span>
      )}
    </li>
  );
}

/** Who made which variants follow the base, or stop, and when; the last change can be undone. */
export function HistorialHerencia({ specs, editable, enviando, onDeshacer }) {
  const [estado, setEstado] = useState({ eventos: [], error: false });
  useEffect(() => {
    let vigente = true;
    productoSpecsAPI
      .historialHerencia(specs.item_id)
      .then(({ data }) => vigente && setEstado({ eventos: data, error: false }))
      .catch(() => vigente && setEstado({ eventos: [], error: true }));
    return () => {
      vigente = false;
    };
  }, [specs]);
  if (estado.error) return <p className={s.regla}>No se pudo cargar el historial de las variantes.</p>;
  if (!estado.eventos.length) return null;
  return (
    <>
      <h4 className={s.historialTitulo}>Historial</h4>
      <ul className={s.historial} aria-label="Historial de las variantes que siguen a la base">
        {estado.eventos.map((evento) => (
          <Evento
            key={evento.id}
            evento={evento}
            codigoBase={specs.codigo}
            editable={editable}
            enviando={enviando}
            onDeshacer={onDeshacer}
          />
        ))}
      </ul>
    </>
  );
}
