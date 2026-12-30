import { useCallback, useEffect, useRef, useState } from 'react';
import { usePermisos } from '../../contexts/PermisosContext';
import { useCoalescedReload } from '../../hooks/useCoalescedReload';
import { useDebounce } from '../../hooks/useDebounce';
import { useSSEChannel } from '../../hooks/useSSEChannel';
import { apiErrorMessage } from '../../utils/apiErrorMessage';
import { SegmentedControl } from '../kit';
import PhoneTable from '../kit/PhoneTable';
import SearchInput from '../SearchInput';
import Message from '../serials/Message';
import { units } from '../serials/format';
import * as requests from './api';
import styles from './CancelledInTransit.module.css';
import { COLUMNS } from './columns';
import { ByHand, Lost } from './Dialogs';
import { parcels as parcelsText, when } from './format';
import { Button, Products, Serials } from './Parts';
import Scanner from './Scanner';

const CAN_MARK = ['seguimiento_envios.marcar_retornado', 'envios_flex.config'];
const EMPTY = {
  waiting: 'No hay envíos cancelados por volver.',
  back: 'Todavía no volvió ninguno.',
  lost: 'No hay envíos extraviados.',
  loose: 'No hay nada sin identificar.',
  old: 'No hay envíos viejos sin marcar.',
};
const YES_NO = { yes: true, no: false };
const NO_CARRIER = '0';

const claims = (list) =>
  list.map((c) => `${c.carrier?.name ?? 'Sin mensajería cargada'}, ${parcelsText(c.parcels)} (${units(c.units, 'unidad', 'unidades')})`).join(' · ');

function Loose({ items, canMark, onAssign, onUndo, busy }) {
  return (
    <table className={styles.table}>
      <thead><tr><th>Qué se leyó</th><th>Producto</th><th>Anotado</th><th>Nota</th>{canMark && <th aria-label="Acciones" />}</tr></thead>
      <tbody>
        {items.map((item) => (
          <tr key={item.id}>
            <td><span className={styles.id}>{item.code_read ?? 'Nada: a mano'}</span></td>
            <td>{item.product ?? <span className={styles.small}>No se sabe</span>}</td>
            <td>{when(item.at)}<span className={styles.small}>{item.by}</span></td>
            <td>{item.note}</td>
            {canMark && (
              <td>
                <span className={styles.actions}>
                  <Button primary onClick={() => onAssign(item)}>Elegir su envío</Button>
                  <Button disabled={busy} onClick={() => onUndo(item)}>Deshacer</Button>
                </span>
              </td>
            )}
          </tr>
        ))}
      </tbody>
    </table>
  );
}

/** «Canceladas en viaje»: what the messenger still has of cancelled sales, what came back and what got lost. */
export default function CancelledInTransit() {
  const { tieneAlgunPermiso } = usePermisos();
  const canMark = tieneAlgunPermiso(CAN_MARK);
  const [view, setView] = useState('waiting');
  const [only, setOnly] = useState({});
  const [carrier, setCarrier] = useState('');
  const [text, setText] = useState('');
  const [board, setBoard] = useState(null);
  const [error, setError] = useState('');
  const [picked, setPicked] = useState([]);
  const [dialog, setDialog] = useState(null);
  const [busy, setBusy] = useState(false);
  const search = useDebounce(text.trim(), 300);
  // What is without a parcel has no messenger.
  const byCarrier = view === 'loose' ? '' : carrier;
  const last = useRef(0);

  const load = useCallback(async () => {
    const turn = ++last.current;
    try {
      const data = await requests.readBoard({ view, search, ...only, ...(byCarrier && { carrier_id: byCarrier }) });
      if (turn !== last.current) return;
      setBoard({ ...data, view });
      setError('');
    } catch (err) {
      if (turn === last.current) setError(apiErrorMessage(err, 'No se pudo cargar la lista. Probá de nuevo.'));
    }
  }, [view, search, only, byCarrier]);
  useEffect(() => {
    load();
  }, [load]);
  const reload = useCoalescedReload(load);
  useSSEChannel('etiquetas:changed', reload);
  useSSEChannel('shipments:webhook', reload);

  const show = (next, filters = {}) => {
    setView(next);
    setOnly(filters);
    setPicked([]);
  };
  const act = async (request) => {
    setBusy(true);
    try {
      await request();
      setError('');
      setPicked([]);
      await load();
    } catch (err) {
      setError(apiErrorMessage(err, 'No se pudo guardar. Probá de nuevo.'));
    } finally {
      setBusy(false);
    }
  };
  const save = (request) => async (...args) => {
    await request(...args);
    setDialog(null);
    await load();
  };
  const actions = {
    busy,
    returned: (p) => act(() => requests.markReturned(p.shipping_id, { method: 'by_hand' })),
    lost: (p) => setDialog({ lost: p }),
    undo: (p, kind) => act(() => requests.undo(p.shipping_id, kind)),
    settle: (p, kind) => act(() => requests.charge([p.shipping_id], kind, false)),
  };
  const filter = (name) => (event) => {
    const value = YES_NO[event.target.value];
    setOnly((now) => {
      const next = { ...now, [name]: value };
      if (value === undefined) delete next[name];
      return next;
    });
    setPicked([]);
  };
  const chosen = (name) => (only[name] === undefined ? '' : only[name] ? 'yes' : 'no');

  if (!board) {
    return (
      <div className={styles.page}>
        {error ? <div role="alert"><Message tone="danger" title="No se pudo cargar" text={error} /></div> : <p className={styles.empty}>Cargando...</p>}
      </div>
    );
  }
  const { counts } = board;
  // Until the new list arrives, the old rows do not go under the new titles.
  const ready = board.view === view;
  const shown = ready ? board.parcels : [];
  const columns = (COLUMNS[view] ?? []).filter(([title]) => title || canMark);
  const pick = picked.filter((id) => shown.some((p) => p.shipping_id === id));
  const stats = [
    [counts.waiting, 'Tienen que volver', '', 'waiting', {}],
    [counts.late, 'Hace 7 días o más', styles.late, 'waiting', { late: true }],
    [counts.suggest_lost, '¿Extraviados? 30 días o más', styles.wrong, 'waiting', { suggest_lost: true }],
    [counts.back_today, 'Volvieron hoy', styles.ok, 'back', { today: true }],
    [counts.lost, 'Extraviados', styles.wrong, 'lost', {}],
  ];
  const views = [
    ['waiting', 'Tienen que volver', counts.waiting],
    ['back', 'Volvieron', counts.back],
    ['lost', 'Extraviados', counts.lost],
    ['loose', 'Sin identificar', counts.loose],
  ].map(([value, label, n]) => ({ value, label: `${label} (${n})` }));

  return (
    <div className={styles.page}>
      <div className={styles.stats}>
        {stats.map(([value, label, tone, to, filters]) => {
          const on = view === to && JSON.stringify(only) === JSON.stringify(filters);
          return (
            <button key={label} type="button" className={`${styles.stat} ${on ? styles.pressed : ''}`} aria-pressed={on} onClick={() => show(to, filters)}>
              <div className={`${styles.value} ${tone}`}>{value}</div>
              <div className={styles.label}>{label}</div>
            </button>
          );
        })}
      </div>
      {canMark && <Scanner onChanged={load} />}
      <div className={styles.filters}>
        <SegmentedControl label="Qué ver" options={views} value={view} onChange={(next) => show(next)} />
        {view !== 'loose' && (
          <select className={styles.select} aria-label="Mensajería" value={carrier} onChange={(event) => { setCarrier(event.target.value); setPicked([]); }}>
            <option value="">Todas las mensajerías</option>
            {board.carriers.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
            <option value={NO_CARRIER}>Sin mensajería cargada</option>
          </select>
        )}
        {view === 'waiting' && (
          <select className={styles.select} aria-label="Salida" value={chosen('unsure')} onChange={filter('unsure')}>
            <option value="">Salida: todas</option>
            <option value="yes">Salida: solo sin confirmar</option>
            <option value="no">Salida: sin las no confirmadas</option>
          </select>
        )}
        {view === 'lost' && (
          <>
            <select className={styles.select} aria-label="Factura" value={chosen('invoiced')} onChange={filter('invoiced')}>
              <option value="">Factura: todos</option>
              <option value="no">Sin facturar</option>
              <option value="yes">Facturados</option>
            </select>
            <select className={styles.select} aria-label="Cobro" value={chosen('covered')} onChange={filter('covered')}>
              <option value="">Cobro: todos</option>
              <option value="no">Sin cubrir</option>
              <option value="yes">Cubiertos</option>
            </select>
          </>
        )}
        {view === 'back' && (
          <label className={styles.check}>
            <input type="checkbox" checked={Boolean(only.to_settle)} onChange={(event) => setOnly(event.target.checked ? { to_settle: true } : {})} />{' '}
            A arreglar con la mensajería ({counts.to_settle})
          </label>
        )}
        <span className={styles.search}>
          <SearchInput value={text} onChange={setText} placeholder={view === 'loose' ? 'Buscar código, producto o nota...' : 'Buscar envío, venta, serie o producto...'} size="sm" />
        </span>
        <label className={styles.old}>
          <input type="checkbox" checked={view === 'old'} onChange={() => show(view === 'old' ? 'waiting' : 'old')} /> Ver viejas
        </label>
      </div>
      {error && <div role="alert"><Message tone="danger" title="No se pudo" text={error} /></div>}
      {view === 'old' && (
        <Message
          tone="warning"
          title="Solo para consultar"
          text={`Son las que ya estaban afuera antes del ${when(board.start).slice(0, 5)}. Puede que hayan vuelto y nadie las haya marcado: no cuentan en los totales ni se marcan como extraviadas. Si una aparece, pistoleala igual.`}
        />
      )}
      {view === 'lost' && ready && (board.to_invoice.length > 0 || board.to_cover.length > 0) && (
        <p className={styles.sum}>
          {board.to_invoice.length > 0 && <><strong>Para reclamar, sin facturar:</strong> {claims(board.to_invoice)}<br /></>}
          {board.to_cover.length > 0 && <><strong>Facturado y sin cubrir:</strong> {claims(board.to_cover)}</>}
        </p>
      )}
      {view === 'lost' && pick.length > 0 && (
        <div className={styles.bulk}>
          <strong>{pick.length === 1 ? '1 elegido' : `${pick.length} elegidos`}</strong>
          <Button primary disabled={busy} onClick={() => act(() => requests.charge(pick, 'invoiced', true))}>Facturado a la mensajería</Button>
          <Button primary disabled={busy} onClick={() => act(() => requests.charge(pick, 'covered', true))}>Cubierto</Button>
          <Button disabled={busy} onClick={() => act(() => requests.charge(pick, 'invoiced', false))}>Quitar Facturado</Button>
          <Button disabled={busy} onClick={() => act(() => requests.charge(pick, 'covered', false))}>Quitar Cubierto</Button>
          <Button onClick={() => setPicked([])}>Soltar</Button>
        </div>
      )}
      <PhoneTable className={styles.box} fixed={1} hint>
        {view === 'loose' ? (
          <Loose
            items={ready ? board.loose : []}
            canMark={canMark}
            busy={busy}
            onAssign={(item) => setDialog({ loose: item })}
            onUndo={(item) => act(() => requests.undoLoose(item.id))}
          />
        ) : (
          <table className={styles.table}>
            <thead>
              <tr>
                {['Envío', 'Producto', 'Serie'].map((title) => <th key={title}>{title}</th>)}
                {columns.map(([title]) => <th key={title} aria-label={title ? undefined : 'Acciones'}>{title}</th>)}
              </tr>
            </thead>
            <tbody>
              {shown.map((p) => (
                <tr key={p.shipping_id}>
                  <td>
                    {view === 'lost' && canMark && (
                      <input
                        type="checkbox"
                        className={styles.pick}
                        aria-label={`Elegir ${p.shipping_id}`}
                        checked={picked.includes(p.shipping_id)}
                        onChange={() => setPicked((now) => (now.includes(p.shipping_id) ? now.filter((id) => id !== p.shipping_id) : [...now, p.shipping_id]))}
                      />
                    )}
                    <span className={styles.id}>{p.shipping_id}</span>
                    <span className={styles.small}>Venta {p.sale}</span>
                    {!p.back && p.units_read > 0 && <span className={styles.small}>Van {p.units_read} de {p.units}</span>}
                  </td>
                  <td><Products parcel={p} /></td>
                  <td><Serials parcel={p} /></td>
                  {columns.map(([title, cell]) => <td key={title}>{cell(p, actions)}</td>)}
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </PhoneTable>
      {!ready && !error && <p className={styles.empty}>Cargando...</p>}
      {ready && board.total === 0 && (
        <p className={styles.empty}>{search || byCarrier || Object.keys(only).length > 0 ? 'Ninguno coincide con lo elegido.' : EMPTY[view]}</p>
      )}
      {ready && board.total > shown.length && shown.length > 0 && (
        <p className={styles.hint}>Se muestran {shown.length} de {board.total}. Usá el buscador o la mensajería para ver el resto.</p>
      )}
      {dialog?.lost && <Lost parcel={dialog.lost} onSave={save((note) => requests.markLost([dialog.lost.shipping_id], note))} onClose={() => setDialog(null)} />}
      {dialog?.loose && (
        <ByHand assign start={dialog.loose.product ?? ''} onReturned={save((id) => requests.assignLoose(dialog.loose.id, id))} onClose={() => setDialog(null)} />
      )}
    </div>
  );
}
