import { useCallback, useEffect, useRef, useState } from 'react';
import { DollarSign, ExternalLink, Pencil, Printer, Truck } from 'lucide-react';
import { Link } from 'react-router-dom';
import { usePermisos } from '../../contexts/PermisosContext';
import { useAsignarIgual } from '../../hooks/useAsignarIgual';
import { useCoalescedReload } from '../../hooks/useCoalescedReload';
import { useSSEChannel } from '../../hooks/useSSEChannel';
import api from '../../services/api';
import { SIZE_NAMES, chargeBody, chargeForm, priceProblem } from '../../utils/shippingCharge';
import { emptyShipment, shipmentBody } from '../../utils/shipmentForm';
import { porcentaje } from '../../utils/ventaFueraPedido';
import { envioDe } from '../../utils/ventasFueraOperaciones';
import StatusPill from '../kit/StatusPill';
import styles from '../saleInvoices/SaleInvoices.module.css';
import { dinero, fecha, fechaHora, mensajeError } from '../ventasFueraPdf/formato';
import ChargeFields from './ChargeFields';
import PrintLabelDialog from './PrintLabelDialog';
import { stateOf } from './shipmentState';
import ShipmentWindow from './ShipmentWindow';

const isActive = ({ flag }) => !flag;
const addressOf = (s) => `${s.street_name} ${s.street_number}, ${s.city_name} (${s.zip_code})`;
/** What the server knows, as the window writes it. */
const toForm = (known) =>
  Object.fromEntries(Object.entries(emptyShipment()).map(([field, empty]) => [field, String(known[field] ?? empty)]));

/** The shipments of a sale, read again when it is saved and when something changes in Envíos. */
function useShipments(saleId, version) {
  const url = `/ventas-fuera-pedidos/${saleId}/envios`;
  const [state, setState] = useState({ data: null, error: null });
  const turn = useRef(0);

  const show = (data) => {
    turn.current += 1; // a reading on its way is older than this answer
    setState({ data, error: null });
  };
  const refresh = useCallback(async () => {
    turn.current += 1;
    const mine = turn.current;
    try {
      const { data } = await api.get(url);
      if (mine === turn.current) setState({ data, error: null });
    } catch (err) {
      if (mine !== turn.current) return;
      setState((previous) => ({ ...previous, error: mensajeError(err, 'No se pudo leer el envío.') }));
    }
  }, [url]);

  useEffect(() => {
    refresh();
    return () => {
      turn.current += 1;
    };
  }, [refresh, version]);
  // Of every shipment there is: a burst of scans is one reading.
  const changed = useCoalescedReload(refresh);
  useSSEChannel('etiquetas:changed', changed, { onOpen: changed });
  return { ...state, url, show, refresh };
}

/** What the sale charges for it, in one line. */
function chargeText({ charge, flag }) {
  if (!charge) return flag ? null : 'No se le cobra';
  const price = charge.price === null ? null : dinero(charge.price);
  if (charge.waived) return price ? `Bonificado (eran ${price})` : 'Bonificado';
  if (charge.price_by_hand) return `${price} · precio a mano`;
  return [price, [charge.zone, SIZE_NAMES[charge.size]?.toLowerCase()].filter(Boolean).join(', ')].filter(Boolean).join(' · ');
}

function Shipment({ shipment, showsCharge, children }) {
  const { text, tone } = stateOf(shipment);
  const { tienePermiso } = usePermisos();
  const id = shipment.shipping_id;
  const source = envioDe({ lineas: [{ fuente_costo_envio: shipment.cost_source }] });
  const rows = [
    ['Fecha de envío', fecha(shipment.fecha_envio)],
    ['Logística', shipment.logistica ?? 'Sin asignar'],
    ['Transporte', shipment.transporte],
    ['Destinatario', shipment.receiver_name],
    ['Dirección', addressOf(shipment)],
    [
      'Envío N°',
      tienePermiso('envios_flex.ver') ? (
        <Link
          to={`/pedidos-preparacion?tab=envios-flex&fecha=${shipment.fecha_envio}&envio=${encodeURIComponent(id)}`}
          title="Ver en Envíos"
        >
          {id} <ExternalLink size={12} aria-hidden="true" />
        </Link>
      ) : (
        id
      ),
    ],
    ['Se le cobra al cliente', showsCharge && chargeText(shipment)],
    ['Pistoleado', shipment.scanned_at ? fechaHora(shipment.scanned_at) : 'Todavía no'],
    ['Motivo', shipment.flag_reason],
    [
      'Costo del envío',
      source && (
        <span className={styles.cost} title={source.titulo}>
          {shipment.cost !== null && dinero(shipment.cost)}
          <StatusPill tone={source.tone} variant="soft">
            {source.texto}
          </StatusPill>
        </span>
      ),
    ],
  ].filter(([, value]) => value);
  return (
    <li className={styles.document}>
      <span className={styles.name}>
        <StatusPill tone={tone} variant="soft">
          {text}
        </StatusPill>
      </span>
      <dl className={styles.figures}>
        {rows.map(([label, value]) => (
          <div key={label}>
            <dt>{label}</dt>
            <dd>{value}</dd>
          </div>
        ))}
      </dl>
      {children}
    </li>
  );
}

function Warnings({ shipments, cancelled }) {
  const active = shipments.filter(isActive);
  if (cancelled && active.length > 0) {
    return (
      <p className={styles.warning}>
        La venta se anuló, pero el paquete ya salió o ya se pistoleó. No se canceló solo: avisale a Preparación.
      </p>
    );
  }
  const other = active.find((s) => s.previous_customer);
  if (!other) return null;
  return (
    <p className={styles.warning}>
      Cambió el cliente de la venta. El envío sigue a nombre de <strong>{other.receiver_name}</strong> y con su dirección.{' '}
      {other.can_correct ? 'Si va a otro lado, corregilo.' : 'Si va a otro lado, avisale a Preparación.'}
    </p>
  );
}

/**
 * The Envío box of a sale (odoo-roadmap F): its shipments, the same rows that Preparación → Envíos Flex shows.
 *
 * `version`: the saved sale on the screen. `cancelled`: there is no sale any more. `unsaved`: it has changes that are
 * not saved. `onChange()`: what is charged for the shipments is not what it was, so the sale has to be read again.
 */
export default function SaleShipments({ saleId, version, cancelled, unsaved, onChange }) {
  const { tienePermiso } = usePermisos();
  const { data, error, url, show, refresh } = useShipments(saleId, version);
  // `{ form, shippingId, seen }`: a new one has no `shippingId`; `seen`, how many were in force when it was asked for.
  const [editing, setEditing] = useState(null);
  const [printing, setPrinting] = useState(null);
  const [saving, setSaving] = useState(false);
  const [problem, setProblem] = useState(null);
  const [notice, setNotice] = useState(null);
  const { conPregunta, pregunta } = useAsignarIgual();

  // Also when it is another person's, or was cancelled in Envíos.
  const charged = data && JSON.stringify(data.shipments.map((s) => [s.shipping_id, s.charge]));
  const lastCharged = useRef(null);
  const told = useRef(onChange);
  useEffect(() => {
    told.current = onChange;
  });
  useEffect(() => {
    if (lastCharged.current !== null && charged !== lastCharged.current) told.current?.();
    if (charged !== null) lastCharged.current = charged;
  }, [charged]);

  const open = (known, more) => {
    setProblem(null);
    setNotice(null);
    setEditing({ form: toForm(known), ...more });
  };

  const save = async () => {
    const { form, shippingId, seen, charge } = editing;
    setSaving(true);
    setProblem(null);
    try {
      const body = { ...shipmentBody(form), charge: chargeBody(charge) };
      const answer = await conPregunta(
        (extra) =>
          shippingId
            ? api.put(`${url}/${encodeURIComponent(shippingId)}`, { ...body, ...extra })
            : api.post(url, { ...body, seen, ...extra }),
        { envio: shippingId },
      );
      // Not accepted: the window stays, to choose another carrier.
      if (!answer) return;
      show(answer.data);
      setEditing(null);
      setNotice(shippingId ? 'Se corrigió el envío.' : 'Se cargó el envío.');
    } catch (err) {
      setProblem(mensajeError(err, 'No sabemos si se guardó. Fijate en la caja Envío antes de probar de nuevo.'));
      refresh();
    } finally {
      setSaving(false);
    }
  };

  if (!data) {
    if (!error) return null;
  } else if (data.shipments.length === 0 && (!data.enabled || cancelled)) return null;

  const active = data?.shipments.filter(isActive) ?? [];
  const anyCharged = Boolean(data?.shipments.some((s) => s.charge));
  const correct = (s, on) =>
    open(s, { shippingId: s.shipping_id, charge: chargeForm(s.charge, data.can_charge && (on || Boolean(s.charge))) });
  const editingCharge = editing && data?.shipments.find((s) => s.shipping_id === editing.shippingId)?.charge;
  const mayPrint = tienePermiso('envios_flex.ver') && tienePermiso('documentos.imprimir');

  return (
    <section className={styles.box} aria-label="Envío">
      <h2>Envío</h2>
      {error && (
        <div role="alert" className={styles.error}>
          {error}{' '}
          <button type="button" className="btn-tesla ghost sm" onClick={refresh}>
            Reintentar
          </button>
        </div>
      )}
      {data && (
        <>
          <Warnings shipments={data.shipments} cancelled={cancelled} />
          {data.shipments.length === 0 && <p className={styles.note}>Esta venta todavía no tiene un envío cargado.</p>}
          {data.shipments.length > 0 && (
            <ul className={styles.documents}>
              {data.shipments.map((s) => (
                <Shipment key={s.shipping_id} shipment={s} showsCharge={data.shows_charge}>
                  {isActive(s) && (s.can_correct || mayPrint) && (
                    <div className={styles.buttons}>
                      {s.can_correct && (
                        <button
                          type="button"
                          className="btn-tesla ghost sm"
                          disabled={unsaved && data.can_charge}
                          onClick={() => correct(s)}
                        >
                          <Pencil size={14} aria-hidden="true" /> Corregir
                        </button>
                      )}
                      {s.can_correct && data.can_charge && !s.charge && (
                        <button
                          type="button"
                          className="btn-tesla outline-subtle-primary sm"
                          disabled={unsaved}
                          onClick={() => correct(s, true)}
                        >
                          <DollarSign size={14} aria-hidden="true" /> Cobrar este envío
                        </button>
                      )}
                      {mayPrint && !cancelled && (
                        <button
                          type="button"
                          className="btn-tesla outline-subtle-primary sm"
                          onClick={() => {
                            setNotice(null);
                            setPrinting(s.shipping_id);
                          }}
                        >
                          <Printer size={14} aria-hidden="true" /> Imprimir etiqueta
                        </button>
                      )}
                    </div>
                  )}
                </Shipment>
              ))}
            </ul>
          )}
          {data.markup !== null && !cancelled && (
            <dl className={styles.figures}>
              <div>
                <dt>Markup con el envío</dt>
                <dd>{porcentaje(data.markup)}</dd>
              </div>
            </dl>
          )}
          {notice && (
            <p role="status" className={styles.note}>
              {notice}
            </p>
          )}
          {data.can_load && unsaved && (
            <p className={styles.note}>
              {`Guardá los cambios antes de cargar${data.can_charge ? ' o corregir' : ''} el envío.`}
            </p>
          )}
          {data.can_load && (
            <div className={styles.buttons}>
              <button
                type="button"
                className={`btn-tesla ${active.length ? 'ghost sm' : 'outline-subtle-primary'}`}
                disabled={unsaved}
                onClick={() =>
                  open(data.prefill, {
                    seen: active.length,
                    charge: chargeForm(null, data.can_charge && !anyCharged),
                  })
                }
              >
                <Truck size={16} aria-hidden="true" /> {active.length ? 'Cargar otro envío' : 'Cargar envío'}
              </button>
            </div>
          )}
          {data.enabled && !data.can_load && data.shipments.length === 0 && (
            <p className={styles.note}>Para cargar el envío, pedile permiso a un administrador.</p>
          )}
        </>
      )}
      {editing && (
        <ShipmentWindow
          title={`${editing.shippingId ? 'Corregir envío' : 'Crear envío'} — Venta N° ${saleId}`}
          form={editing.form}
          onChange={(changes) => setEditing((now) => ({ ...now, form: { ...now.form, ...changes } }))}
          carriers={choices(data.logisticas, data.shipments, editing.shippingId, 'logistica')}
          transports={choices(data.transportes, data.shipments, editing.shippingId, 'transporte')}
          customer={
            data.can_charge && (
              <ChargeFields
                url={url}
                form={editing.form}
                charge={editing.charge}
                saved={editingCharge}
                optional={!editingCharge && (Boolean(editing.shippingId) || anyCharged)}
                another={anyCharged}
                onChange={(changes) => setEditing((now) => ({ ...now, charge: { ...now.charge, ...changes } }))}
              />
            )
          }
          incomplete={Boolean(priceProblem(editing.charge))}
          saving={saving}
          saveText={editing.shippingId ? 'Guardar' : undefined}
          savingText={editing.shippingId ? 'Guardando...' : undefined}
          error={problem}
          onSave={save}
          onClose={() => setEditing(null)}
        />
      )}
      {pregunta}
      {printing && (
        <PrintLabelDialog
          shippingId={printing}
          onClose={() => setPrinting(null)}
          onDone={(text) => {
            setPrinting(null);
            setNotice(text);
          }}
        />
      )}
    </section>
  );
}

/** The ones in use, plus the one that the shipment has when it is not used any more. */
function choices(inUse, shipments, shippingId, field) {
  const own = shipments.find((s) => s.shipping_id === shippingId);
  const id = own?.[`${field}_id`];
  return !id || inUse.some((c) => c.id === id) ? inUse : [{ id, nombre: own[field] }, ...inUse];
}
