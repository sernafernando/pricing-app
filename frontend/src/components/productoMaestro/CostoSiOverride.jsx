import { useId, useState } from 'react';
import { costoSiOverrideAPI } from '../../services/api';
import { apiErrorMessage } from '../../utils/apiErrorMessage';
import { moneda } from './formato';
import { fecha, hoy } from './costoSiOverrideDatos';
import m from './maestro.module.css';
import f from './Ficha.module.css';
import s from './CostoSiOverride.module.css';

const RECALCULO = 'El costo SI se recalcula en unos minutos.';

/** A timestamp in the user's time: `29/11/2026, 12:00`. */
function momento(iso) {
  if (!iso) return '—';
  return new Date(iso).toLocaleString('es-AR', { day: '2-digit', month: '2-digit', year: 'numeric', hour: '2-digit', minute: '2-digit' });
}

/** `4,25` / `4.25` / `1.234,5` -> number; anything else -> NaN. */
function parseValor(texto) {
  const t = texto.trim();
  if (!t) return NaN;
  return Number(t.includes(',') ? t.replace(/\./g, '').replace(',', '.') : t);
}

/** What an override leaves out, in words, with the labels the screen uses. */
function excluidos(o, opciones) {
  const etiqueta = (lista, valor) => lista?.find((x) => x.valor === valor)?.label ?? valor;
  const linea = (tipo, id) => opciones?.sell_in_lineas?.find((l) => l.tipo === tipo && l.id === id)?.label ?? `Línea #${id}`;
  const campana = (id) => opciones?.sell_out_campanas?.find((c) => c.id === id)?.label ?? `Campaña #${id}`;
  const sellIn = o.se_actualiza
    ? [
        ...(o.sell_in_alcances_excluidos ?? []).map((v) => etiqueta(opciones?.sell_in_alcances, v)),
        ...(o.sell_in_bonos_excluidos ?? []).map((id) => linea('bono', id)),
        ...(o.sell_in_compras_excluidas ?? []).map((id) => linea('compra', id)),
      ]
    : [];
  const sellOut = [
    ...(o.sell_out_tipos_excluidos ?? []).map((v) => etiqueta(opciones?.sell_out_tipos, v)),
    ...(o.sell_out_campanas_excluidas ?? []).map(campana),
  ];
  const lineas = [];
  if (sellIn.length) lineas.push(`Sell in que no aplican: ${sellIn.join(', ')}`);
  if (sellOut.length) lineas.push(`Sell out que no aplican: ${sellOut.join(', ')}`);
  if (!lineas.length) lineas.push(o.se_actualiza ? 'Aplican todos los sell in y sell out' : 'Aplican todos los sell out');
  return lineas;
}

function Tilde({ label, checked, disabled, onChange, detalle }) {
  return (
    <label className={disabled ? `${s.tilde} ${s.tildeOff}` : s.tilde}>
      <input type="checkbox" className={m.chk} checked={checked} disabled={disabled} onChange={(e) => onChange(e.target.checked)} />
      <span>{label}</span>
      {detalle && <span className={`${m.mono} ${s.detalle}`}>{detalle}</span>}
    </label>
  );
}

/** Keys of the unticked items: `{ key: false }` means "no aplica a este producto". */
const tildado = (mapa, key) => mapa[key] !== false;

function Panel({ itemId, datos, onGuardado, onCancelar }) {
  const id = useId();
  const opciones = datos.opciones ?? {};
  const [valor, setValor] = useState('');
  const [desde, setDesde] = useState(hoy());
  const [seActualiza, setSeActualiza] = useState(true);
  const [alcances, setAlcances] = useState({});
  const [lineas, setLineas] = useState({});
  const [tipos, setTipos] = useState({});
  const [campanas, setCampanas] = useState({});
  const [motivo, setMotivo] = useState('');
  const [error, setError] = useState(null);
  const [enviando, setEnviando] = useState(false);

  const validar = () => {
    const costo = parseValor(valor);
    if (!(costo > 0)) return 'El valor tiene que ser mayor a cero';
    if (!desde) return 'Elegí desde cuándo rige';
    if (datos.inicio && desde < datos.inicio) return `No puede ser antes del arranque del costo SI del producto (${fecha(datos.inicio)})`;
    if (desde > hoy()) return 'No puede ser una fecha futura';
    if (!motivo.trim()) return 'Escribí el motivo del override';
    return null;
  };

  const guardar = async (e) => {
    e.preventDefault();
    if (enviando) return;
    const invalido = validar();
    if (invalido) {
      setError(invalido);
      return;
    }
    // A line or campaign whose whole mode / tipo is out is already out: only the ones still offered are sent.
    const lineasFuera = (tipo) =>
      (opciones.sell_in_lineas ?? [])
        .filter((l) => l.tipo === tipo && tildado(alcances, l.alcance) && !tildado(lineas, `${l.tipo}:${l.id}`))
        .map((l) => l.id);
    const body = {
      fecha_desde: desde,
      costo: parseValor(valor),
      se_actualiza: seActualiza,
      // Fijo: nothing moves the cost, so no sell in exclusion means anything.
      sell_in_alcances_excluidos: seActualiza ? (opciones.sell_in_alcances ?? []).filter((a) => !tildado(alcances, a.valor)).map((a) => a.valor) : [],
      sell_in_bonos_excluidos: seActualiza ? lineasFuera('bono') : [],
      sell_in_compras_excluidas: seActualiza ? lineasFuera('compra') : [],
      sell_out_tipos_excluidos: (opciones.sell_out_tipos ?? []).filter((t) => !tildado(tipos, t.valor)).map((t) => t.valor),
      sell_out_campanas_excluidas: (opciones.sell_out_campanas ?? [])
        .filter((c) => tildado(tipos, c.tipo) && !tildado(campanas, c.id))
        .map((c) => c.id),
      motivo: motivo.trim(),
    };
    setEnviando(true);
    setError(null);
    try {
      await costoSiOverrideAPI.crear(itemId, body);
      onGuardado();
    } catch (err) {
      setError(apiErrorMessage(err, 'No se pudo guardar el override. Probá de nuevo.'));
      setEnviando(false);
    }
  };

  return (
    <form className={s.panel} aria-label="Pisar costo SI" onSubmit={guardar} noValidate>
      <p className={s.panelTitulo}>Pisar costo SI</p>
      <div className={s.fila}>
        <div className={f.campo}>
          <label htmlFor={`${id}-valor`} className={s.label}>
            Valor
          </label>
          <span className={m.inpWrap}>
            <input
              id={`${id}-valor`}
              className={`${m.inp} ${m.inpUnit}`}
              inputMode="decimal"
              autoComplete="off"
              value={valor}
              onChange={(e) => setValor(e.target.value.replace(/[^0-9.,]/g, ''))}
            />
            <span className={m.unit}>{datos.moneda}</span>
          </span>
        </div>
        <div className={f.campo}>
          <label htmlFor={`${id}-desde`} className={s.label}>
            Desde
          </label>
          <input
            id={`${id}-desde`}
            type="date"
            className={m.inp}
            value={desde}
            min={datos.inicio ?? undefined}
            max={hoy()}
            onChange={(e) => setDesde(e.target.value)}
          />
        </div>
      </div>
      {datos.inicio && <p className={f.nota}>{`No antes del arranque del costo SI del producto (${fecha(datos.inicio)}).`}</p>}

      <div>
        <Tilde label="Se actualiza solo" checked={seActualiza} onChange={setSeActualiza} />
        <p className={f.nota}>
          {seActualiza
            ? 'Los cambios manuales de costo en GBP, las compras y los sell in tildados siguen moviendo el costo SI.'
            : 'Fijo hasta la próxima modificación: ni los cambios manuales de GBP, ni las compras ni los sell in mueven el costo SI.'}
        </p>
      </div>

      <fieldset className={s.grupo} disabled={!seActualiza}>
        <legend className={s.label}>Sell in que aplican</legend>
        <div className={s.tildes}>
          {(opciones.sell_in_alcances ?? []).map((a) => (
            <Tilde
              key={a.valor}
              label={a.label}
              checked={seActualiza && tildado(alcances, a.valor)}
              onChange={(v) => setAlcances({ ...alcances, [a.valor]: v })}
            />
          ))}
        </div>
        {(opciones.sell_in_lineas ?? []).length > 0 && (
          <div className={s.lineas}>
            <span className={s.sub}>Líneas que alcanzan al producto</span>
            {opciones.sell_in_lineas.map((l) => {
              const key = `${l.tipo}:${l.id}`;
              const modoOn = tildado(alcances, l.alcance);
              return (
                <Tilde
                  key={key}
                  label={l.label}
                  checked={seActualiza && modoOn && tildado(lineas, key)}
                  disabled={!modoOn}
                  onChange={(v) => setLineas({ ...lineas, [key]: v })}
                />
              );
            })}
          </div>
        )}
        {!seActualiza && <p className={f.nota}>En fijo ningún sell in mueve el costo SI.</p>}
      </fieldset>

      <fieldset className={s.grupo}>
        <legend className={s.label}>Sell out que aplican</legend>
        <div className={s.tildes}>
          {(opciones.sell_out_tipos ?? []).map((t) => (
            <Tilde key={t.valor} label={t.label} checked={tildado(tipos, t.valor)} onChange={(v) => setTipos({ ...tipos, [t.valor]: v })} />
          ))}
        </div>
        {(opciones.sell_out_campanas ?? []).length > 0 && (
          <div className={s.lineas}>
            <span className={s.sub}>Campañas que alcanzan al producto</span>
            {opciones.sell_out_campanas.map((c) => {
              const tipoOn = tildado(tipos, c.tipo);
              return (
                <Tilde
                  key={c.id}
                  label={c.label}
                  detalle={`${fecha(c.fecha_desde, false)} al ${fecha(c.fecha_hasta, false)}`}
                  checked={tipoOn && tildado(campanas, c.id)}
                  disabled={!tipoOn}
                  onChange={(v) => setCampanas({ ...campanas, [c.id]: v })}
                />
              );
            })}
          </div>
        )}
      </fieldset>
      <p className={f.nota}>Destildado = no aplica a este producto mientras rija el override.</p>

      <div className={f.campo}>
        <label htmlFor={`${id}-motivo`} className={s.label}>
          Motivo
        </label>
        <textarea id={`${id}-motivo`} className={`${m.inp} ${s.motivo}`} value={motivo} onChange={(e) => setMotivo(e.target.value)} />
      </div>

      {error && (
        <p className={m.feedback} role="alert">
          {error}
        </p>
      )}
      <div className={s.acciones}>
        <button className={`${m.btn} ${m.btnPrimary}`} type="submit" disabled={enviando}>
          Guardar
        </button>
        <button className={`${m.btn} ${m.btnSecondary}`} type="button" disabled={enviando} onClick={onCancelar}>
          Cancelar
        </button>
      </div>
    </form>
  );
}

function Quitar({ itemId, override, onQuitado, onCancelar }) {
  const id = useId();
  const [motivo, setMotivo] = useState('');
  const [error, setError] = useState(null);
  const [enviando, setEnviando] = useState(false);

  const quitar = async () => {
    if (enviando) return;
    if (!motivo.trim()) {
      setError('Escribí por qué lo quitás');
      return;
    }
    setEnviando(true);
    setError(null);
    try {
      await costoSiOverrideAPI.anular(itemId, override.id, { motivo: motivo.trim() });
      onQuitado();
    } catch (err) {
      setError(apiErrorMessage(err, 'No se pudo quitar el override. Probá de nuevo.'));
      setEnviando(false);
    }
  };

  return (
    <div className={s.quitar}>
      <label htmlFor={`${id}-motivo`} className={s.label}>
        Motivo para quitarlo
      </label>
      <input id={`${id}-motivo`} className={m.inp} value={motivo} onChange={(e) => setMotivo(e.target.value)} />
      <p className={f.nota}>Quitarlo es como si nunca hubiera existido: el costo SI vuelve a calcularse sin él.</p>
      {error && (
        <p className={m.feedback} role="alert">
          {error}
        </p>
      )}
      <div className={s.acciones}>
        <button className={`${m.btn} ${m.btnSecondary} ${m.btnSmall}`} type="button" disabled={enviando} onClick={quitar}>
          Confirmar quitar
        </button>
        <button className={m.lnk} type="button" disabled={enviando} onClick={onCancelar}>
          Cancelar
        </button>
      </div>
    </div>
  );
}

function Historial({ itemId, datos, onCambio }) {
  const [quitando, setQuitando] = useState(null);
  const opciones = datos.opciones ?? {};
  if (!datos.overrides?.length) return null;

  return (
    <div className={s.historial}>
      <span className={s.sub}>Historial</span>
      <ul className={s.lista} aria-label="Historial de overrides del costo SI">
        {datos.overrides.map((o) => (
          <li key={o.id} className={o.anulado ? `${s.item} ${s.itemQuitado}` : s.item}>
            <div className={s.itemHead}>
              {o.anulado ? (
                <span className={`${m.tag} ${m.oNone}`}>Quitado</span>
              ) : (
                o.id === datos.vigente_id && <span className={`${m.tag} ${m.oOv}`}>Vigente</span>
              )}
              <span className={m.mono}>
                {`Desde ${fecha(o.fecha_desde)} · ${moneda(o.moneda, o.costo)} · ${o.se_actualiza ? 'Se actualiza solo' : 'Fijo'} · antes ${
                  o.costo_si_anterior == null ? 'sin costo SI' : moneda(o.moneda, o.costo_si_anterior)
                }`}
              </span>
              {datos.puede_editar && !o.anulado && quitando !== o.id && (
                <button className={`${m.lnk} ${s.quitarBtn}`} type="button" onClick={() => setQuitando(o.id)}>
                  Quitar
                </button>
              )}
            </div>
            <span className={s.meta}>{`${o.usuario?.nombre ?? 'Sin usuario'} · ${momento(o.created_at)}`}</span>
            <p className={s.motivoTexto}>{o.motivo}</p>
            {excluidos(o, opciones).map((linea) => (
              <span key={linea} className={s.meta}>
                {linea}
              </span>
            ))}
            {o.anulado && (
              <span className={s.meta}>
                {`Quitado por ${o.anulado.por?.nombre ?? 'sin usuario'} el ${momento(o.anulado.at)}: ${o.anulado.motivo}`}
              </span>
            )}
            {quitando === o.id && (
              <Quitar
                itemId={itemId}
                override={o}
                onCancelar={() => setQuitando(null)}
                onQuitado={() => {
                  setQuitando(null);
                  onCambio('Override quitado.');
                }}
              />
            )}
          </li>
        ))}
      </ul>
    </div>
  );
}

/**
 * The costo SI override of a product (costo-si-override S1-S4), under the ficha's read-only data: "Pisar costo SI"
 * (only with `puede_editar`) opens the panel to load one, and the history lists every override with "Quitar". The
 * GBP cost is never written: the override only resets the costo SI, which recalculates in the background.
 *
 * @param {object} props
 * @param {number} props.itemId
 * @param {{ datos: object | null, error: boolean, recargar: () => void }} props.override From `useCostoSiOverride`.
 * @param {() => void} [props.onCambio] Called after a save or a removal, so the ficha reads its data again.
 */
export default function CostoSiOverride({ itemId, override, onCambio }) {
  const [abierto, setAbierto] = useState(false);
  const [aviso, setAviso] = useState(null);
  const { datos, error, recargar } = override;

  if (error && !datos) return <p className={f.nota}>No se pudo leer el override del costo SI</p>;
  if (!datos) return null;

  const cambio = (texto) => {
    setAbierto(false);
    setAviso(`${texto} ${RECALCULO}`);
    recargar();
    onCambio?.();
  };

  return (
    <div className={s.bloque}>
      {aviso && (
        <p className={m.ok} role="status">
          {aviso}
        </p>
      )}
      {datos.puede_editar && !abierto && datos.inicio && (
        <div>
          <button
            className={`${m.btn} ${m.btnSecondary} ${m.btnSmall}`}
            type="button"
            onClick={() => {
              setAviso(null);
              setAbierto(true);
            }}
          >
            Pisar costo SI
          </button>
        </div>
      )}
      {datos.puede_editar && !datos.inicio && (
        <p className={f.nota}>El producto todavía no tiene costo SI: no se puede pisar.</p>
      )}
      {abierto && <Panel itemId={itemId} datos={datos} onGuardado={() => cambio('Override guardado.')} onCancelar={() => setAbierto(false)} />}
      <Historial itemId={itemId} datos={datos} onCambio={cambio} />
    </div>
  );
}
