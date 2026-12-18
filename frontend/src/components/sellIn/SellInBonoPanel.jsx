import { useCallback, useEffect, useId, useState } from 'react';
import { Settings2, Wallet, X } from 'lucide-react';
import { sellInBonosAPI } from '../../services/sellInAPI';
import { formatDateOnly } from '../../utils/dateUtils';
import { StatusPill } from '../kit';
import AprobacionCarga from './AprobacionCarga';
import SellInBonoAlcance from './SellInBonoAlcance';
import SellInBonoAmountOwed from './SellInBonoAmountOwed';
import SellInBonoForm from './SellInBonoForm';
import {
  BONO_VACIO,
  alcanceDeBono,
  bodyDeBono,
  bonoCompleto,
  errorDeModelos,
  errorDeTope,
  faltanDatos,
  esBonoCosto,
  esMontoTotal,
  origenDeBono,
  restanteDeTope,
  valoresDeBono,
} from './sellInBonoValores';
import { apiMessage, formatEntero, formatMonto } from './sellInFormat';
import styles from './SellInPanel.module.css';
import tabla from './SellInBonoAlcance.module.css';

const MOTIVO_MAX = 500; // backend `SellInBonoAnularIn.motivo` (auditoria.comentario is VARCHAR(500))

/**
 * What the bonus generated, in the currency it is in (sell in incident S1/S3): a % of the cost in its products' cost
 * currency, a purchase in its invoice's. One amount when it generated in one currency (`moneda_generado`), each one
 * joined when several: amounts in different currencies are never added.
 */
function generadoDe(bono) {
  // A currency it generated nothing in is not listed ("$ 0,00 y USD 57.791,82", owner 18/12).
  const montos = (bono.montos_generados ?? []).filter((m) => Number(m.monto) !== 0);
  if (montos.length === 1) return formatMonto(montos[0].monto, montos[0].moneda);
  if (montos.length > 1) return montos.map((m) => formatMonto(m.monto, m.moneda)).join(' y ');
  return formatMonto(bono.monto_generado, bono.moneda_generado ?? bono.moneda);
}

/** A part's owed amount per product currency (`USD 30.882,16 y $ 1.200,00`), currencies never added. */
const owedDe = (part) =>
  (part?.by_currency ?? [])
    .filter((r) => Number(r.owed) !== 0)
    .map((r) => formatMonto(r.owed, r.currency))
    .join(' y ');

/**
 * What costo SI took off for a cost bonus, said as its effect on the cost and not as what the supplier owes (owner
 * 18/12): the period's invoices and the stock on hand on day one apart, when the amount owed is known.
 */
function efectoCostoSi(bono) {
  const owed = bono.amount_owed;
  if (!owed) return `Efecto en el costo SI: ${generadoDe(bono)} descontados (${formatEntero(bono.unidades)} u)`;
  const partes = [
    owedDe(owed.invoices) && `${owedDe(owed.invoices)} de facturas del período`,
    owedDe(owed.stock_on_hand) && `${owedDe(owed.stock_on_hand)} del stock al inicio`,
  ].filter(Boolean);
  return `Efecto en el costo SI (no es lo que nos deben): ${partes.join(' · ') || generadoDe(bono)}`;
}

/**
 * How a total amount bonus is split (S4): its stored fixed shares (iguales / costo), or a line saying the total
 * follows the units sold (unidades), which has no fixed shares.
 */
function RepartoDelTotal({ bono }) {
  if (bono.reparto_criterio === 'unidades') {
    return (
      <p className={styles.hint}>
        El total se reparte según las unidades vendidas en las fechas de la línea: sigue las ventas y devoluciones, sin pasar el total.
      </p>
    );
  }
  const repartos = bono.repartos ?? [];
  if (repartos.length === 0) return <p className={styles.hint}>Ningún producto de la línea recibió parte del total.</p>;
  return (
    <div className={tabla.scroller}>
      <table className={tabla.table} aria-label="Reparto del monto total">
        <thead>
          <tr>
            <th>Código</th>
            <th>Producto</th>
            <th className={tabla.num}>Monto</th>
          </tr>
        </thead>
        <tbody>
          {repartos.map((r) => (
            <tr key={r.item_id}>
              <td>{r.codigo ?? `Item ${r.item_id}`}</td>
              <td>{r.descripcion ?? '—'}</td>
              <td className={tabla.num}>{formatMonto(r.monto, 'ARS')}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

/**
 * A bonus in the right side panel (Stitch `03`), no modals; it reaches a brand, a category, some
 * models or one Compras operation, per unit or as a % of the invoiced net (`SellInBonoForm`). With no
 * `bonoId` it loads a new one; otherwise it reads the bonus and what it
 * reaches, and with `sell_in.gestionar` an active one can be edited (a full
 * replace) or voided after an inline confirmation. The backend's messages
 * (422/409/404) show inline. The worker applies the bonus by itself, so what
 * it reaches is read again after every save.
 */
export default function SellInBonoPanel({ bonoId = null, marcas, puedeGestionar, puedeAprobar = false, onSaved, onClose, onVerCompra, modoSwitch = null }) {
  const id = useId();
  const nuevo = bonoId === null;
  const [bono, setBono] = useState(null);
  const [valores, setValores] = useState(BONO_VACIO);
  const [alcance, setAlcance] = useState(null);
  const [alcanceError, setAlcanceError] = useState(null);
  const [error, setError] = useState(null);
  const [busy, setBusy] = useState(false);
  const [confirmando, setConfirmando] = useState(false);
  const [motivo, setMotivo] = useState('');

  // The bonus as stored: on load, and after a 409 (voided elsewhere) so the panel shows its real state.
  const leerBono = useCallback(
    (activo = () => true) =>
      sellInBonosAPI.detalle(bonoId).then(({ data }) => {
        if (!activo()) return;
        setBono(data);
        setValores(valoresDeBono(data));
      }),
    [bonoId],
  );

  // What the bonus reaches: on load and after every save (the worker re-applies it by itself).
  const leerAlcance = useCallback(
    (activo = () => true) => {
      setAlcanceError(null);
      return sellInBonosAPI
        .alcance(bonoId)
        .then(({ data }) => activo() && setAlcance(data))
        .catch((err) => activo() && setAlcanceError(apiMessage(err, 'No se pudo leer qué compras alcanza la línea.')));
    },
    [bonoId],
  );

  useEffect(() => {
    if (nuevo) return undefined;
    let active = true;
    leerBono(() => active).catch((err) => active && setError(apiMessage(err, 'No se pudo cargar la línea.')));
    leerAlcance(() => active);
    return () => {
      active = false;
    };
  }, [nuevo, leerBono, leerAlcance]);

  const aplicar = (data) => {
    setBono(data);
    setValores(valoresDeBono(data));
    onSaved(data);
  };

  const guardar = async () => {
    if (!bonoCompleto(valores)) {
      setError(faltanDatos(valores));
      return;
    }
    // Changing the currency empties the money cap: removing a stored cap must not be a side effect of that.
    const topeSinMoneda =
      !nuevo && bono?.tope_monto != null && valores.moneda !== bono.moneda && valores.topeMonto.trim() === ''
        ? 'Al cambiar la moneda hay que volver a indicar el tope de monto.'
        : null;
    const invalido = errorDeModelos(valores) ?? errorDeTope(valores) ?? topeSinMoneda;
    if (invalido) {
      setError(invalido);
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const body = bodyDeBono(valores, nuevo);
      const { data } = nuevo ? await sellInBonosAPI.crear(body) : await sellInBonosAPI.editar(bonoId, body);
      if (nuevo) {
        onSaved(data);
        return;
      }
      aplicar(data);
      leerAlcance();
    } catch (err) {
      setError(apiMessage(err, 'No se pudo guardar la línea.'));
      if (!nuevo && err?.response?.status === 409) leerBono().catch(() => {});
    } finally {
      setBusy(false);
    }
  };

  const anular = async () => {
    setBusy(true);
    setError(null);
    try {
      const { data } = await sellInBonosAPI.anular(bonoId, motivo);
      setConfirmando(false);
      aplicar(data);
      leerAlcance();
    } catch (err) {
      setError(apiMessage(err, 'No se pudo anular la línea.'));
    } finally {
      setBusy(false);
    }
  };

  const activo = bono?.estado === 'activa';
  const pendiente = bono?.estado === 'pendiente';
  const restante = bono ? restanteDeTope(bono, formatEntero, formatMonto) : null;
  // A pending load is edited like an active one: it is fixed before someone approves it (tacticals approval S6).
  const editable = puedeGestionar && (nuevo || activo || pendiente);
  const costo = bono ? esBonoCosto(bono) : false;
  const origen = bono ? origenDeBono(bono) : null;
  const titulo = nuevo ? 'Nuevo sell in · Línea por marca' : bono ? bono.descripcion || `Línea · ${alcanceDeBono(bono)}` : 'Línea por marca';

  return (
    <div className={styles.panel}>
      <header className={styles.panelHeader}>
        <div>
          {bono && (
            <div className={styles.pills}>
              <StatusPill tone="purple">Línea por marca</StatusPill>
              <StatusPill tone={activo ? 'success' : pendiente ? 'warning' : 'danger'}>
                {activo ? 'Activo' : pendiente ? 'Pendiente de aprobación' : 'Anulado'}
              </StatusPill>
            </div>
          )}
          <h2>{titulo}</h2>
          {/* A timestamptz with its offset: formatted on the user's local (Argentina) day, never the UTC one. */}
          {bono?.created_at && <p className={styles.hint}>Creado el {formatDateOnly(bono.created_at)}</p>}
          {origen && <p className={styles.hint}>{origen}</p>}
        </div>
        <button type="button" className={styles.close} aria-label="Cerrar" onClick={onClose} disabled={busy}>
          <X size={18} />
        </button>
      </header>
      {modoSwitch}

      <div className={styles.panelBody}>
        {bono && (
          <AprobacionCarga
            estado={bono.estado}
            tacticalId={bono.tactical_id}
            puedeAprobar={puedeAprobar}
            onAprobar={async () => aplicar((await sellInBonosAPI.aprobar(bonoId)).data)}
          />
        )}
        {error && (
          <p className={styles.error} role="alert">
            {error}
          </p>
        )}
        {!nuevo && !bono && !error && <p className={styles.hint}>Cargando…</p>}
        {bono && costo && (
          // What the supplier owes is the headline (owner 18/12): purchased in the period, credit notes, net owed in
          // its currency and in pesos, and the stock on hand apart.
          <section className={styles.section} aria-label="Monto a cobrar">
            <h3>
              <Wallet size={14} aria-hidden /> Monto a cobrar
            </h3>
            <SellInBonoAmountOwed amountOwed={bono.amount_owed} />
            <p className={styles.hint}>{efectoCostoSi(bono)}</p>
          </section>
        )}
        {(nuevo || bono) && (
          <section className={styles.section}>
            <h3>
              <Settings2 size={14} aria-hidden /> Definición
            </h3>
            <SellInBonoForm
              valores={valores}
              onChange={setValores}
              marcas={marcas}
              disabled={!editable}
              baseEditable={nuevo}
              montoTotal={bono?.tipo === 'monto_total'}
            />
            {bono && !costo && (
              <p className={styles.hint}>
                <strong>{`${formatEntero(bono.compras_activas)} compras · ${formatEntero(bono.unidades)} u · ${generadoDe(bono)} aplicados`}</strong>
              </p>
            )}
            {restante && <p className={styles.hint}>{`Tope: quedan ${restante}`}</p>}
          </section>
        )}
        {alcanceError && (
          <p className={styles.error} role="alert">
            {alcanceError}
          </p>
        )}
        {bono && esMontoTotal(bono) && (
          <section className={styles.section}>
            <h3>Reparto del monto total</h3>
            <RepartoDelTotal bono={bono} />
          </section>
        )}
        {bono && costo && (
          <section className={styles.section}>
            <p className={styles.hint}>
              Baja el costo SI de las facturas de compra de su alcance cuya fecha cae en el rango: no genera compras, así que no hay compras para
              listar. Lo descontado y el tope salen de esas facturas.
            </p>
          </section>
        )}
        {bono && !costo && alcance && <SellInBonoAlcance alcance={alcance} onVerCompra={onVerCompra} />}
      </div>

      {editable && (
        <footer className={styles.panelFooter}>
          {confirmando ? (
            <div className={styles.confirm}>
              <label className={styles.field} htmlFor={`${id}-motivo`}>
                <span className={styles.label}>Motivo (opcional)</span>
                <textarea id={`${id}-motivo`} className={styles.textarea} maxLength={MOTIVO_MAX} value={motivo} onChange={(e) => setMotivo(e.target.value)} />
              </label>
              <p className={styles.hint}>Al anular la línea se anulan las compras que generó.</p>
              <div className={styles.confirmActions}>
                <button
                  type="button"
                  className="btn-tesla outline sm"
                  onClick={() => {
                    setConfirmando(false);
                    setMotivo('');
                  }}
                  disabled={busy}
                >
                  Cancelar
                </button>
                <button type="button" className="btn-tesla danger sm" onClick={anular} disabled={busy}>
                  Confirmar anulación
                </button>
              </div>
            </div>
          ) : nuevo ? (
            <>
              <button type="button" className="btn-tesla outline sm" onClick={onClose} disabled={busy}>
                Cancelar
              </button>
              <button type="button" className="btn-tesla primary sm" onClick={guardar} disabled={busy}>
                Guardar línea
              </button>
            </>
          ) : (
            <>
              <button type="button" className="btn-tesla outline sm" onClick={() => setConfirmando(true)} disabled={busy}>
                Anular línea
              </button>
              <button type="button" className="btn-tesla primary sm" onClick={guardar} disabled={busy}>
                Guardar cambios
              </button>
            </>
          )}
        </footer>
      )}
    </div>
  );
}
