import { useCallback, useEffect, useState } from 'react';
import { RefreshCw, Save, Tag } from 'lucide-react';
import { useToast } from '../hooks/useToast';
import api from '../services/api';
import { formatDateOnly, toLocalDateString } from '../utils/dateUtils';
import PhoneTable from './kit/PhoneTable';
import Toast from './Toast';
import { dinero, mensajeError } from './ventasFueraPdf/formato';
import styles from '../pages/ConfigOperaciones.module.css';
import phone from '../styles/phone.module.css';

const URL = '/config-operaciones/precios-envio';
const SIZES = [
  { key: 'chico', label: 'Chico' },
  { key: 'mediano', label: 'Mediano' },
  { key: 'grande', label: 'Grande' },
];
const keyOf = (zone, size) => `${zone}-${size}`;

function costOf({ cost_min: min, cost_max: max }) {
  if (min == null) return '—';
  return Number(min) === Number(max) ? dinero(min) : `${dinero(min)} a ${dinero(max)}`;
}

/** The price that rules on `day`: the one of now, or the one that is already waiting. After that one there may be others
 * that this screen does not have: NaN, which no typed price is equal to. */
function priceOn(cell, day) {
  if (!cell?.next_from || day < cell.next_from) return cell?.price;
  return day === cell.next_from ? cell.next_price : NaN;
}

/** Config Operaciones → Precios Envío: what we charge for the shipment of a sale, by zone and size, with IVA. */
export default function TabPreciosEnvio() {
  const [zones, setZones] = useState(null);
  const [typed, setTyped] = useState({});
  const [days, setDays] = useState({});
  const [error, setError] = useState(null);
  const [saving, setSaving] = useState(false);
  const { toast, showToast, hideToast } = useToast();

  const show = (data) => {
    setZones(data.zones);
    setTyped({});
    setDays({});
  };

  const load = useCallback(async () => {
    setError(null);
    try {
      show((await api.get(URL)).data);
    } catch (err) {
      setError(mensajeError(err, 'No se pudieron cargar los precios'));
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  const dayOf = (zone) => days[zone] || toLocalDateString();
  const isChanged = ({ zone, prices }, size) => {
    const value = typed[keyOf(zone, size)];
    if (value === undefined) return false;
    if (value === '') return prices[size]?.price != null; // back to empty, as it was
    return Number(value) !== Number(priceOn(prices[size], dayOf(zone)));
  };
  const changes = (zones ?? []).flatMap((row) =>
    SIZES.filter(({ key }) => isChanged(row, key)).map(({ key, label }) => ({
      zone: row.zone,
      size: key,
      label,
      price: typed[keyOf(row.zone, key)],
      valid_from: dayOf(row.zone),
    })),
  );

  const save = async () => {
    const wrong = changes.find(({ price }) => !(Number(price) > 0));
    if (wrong) {
      setError(`Precio inválido en ${wrong.zone}, ${wrong.label.toLowerCase()}: tiene que ser mayor a cero`);
      return;
    }
    setSaving(true);
    setError(null);
    try {
      const prices = changes.map(({ zone, size, price, valid_from }) => ({ zone, size, price, valid_from }));
      show((await api.put(URL, { prices })).data);
      showToast(prices.length === 1 ? 'Precio guardado' : `${prices.length} precios guardados`);
    } catch (err) {
      setError(mensajeError(err, 'No se pudieron guardar los precios'));
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className={styles.tabContent}>
      {error && (
        <div className={styles.errorMsg} role="alert">
          {error}
        </div>
      )}
      <section className={styles.section}>
        <div className={`${styles.sectionHeader} ${phone.wrap}`}>
          <h2 className={styles.sectionTitle}>
            <Tag size={20} /> Lo que le cobramos al cliente por el envío
          </h2>
          <div className={styles.sectionActions}>
            {changes.length > 0 && (
              <button type="button" onClick={save} className="btn-tesla outline-subtle-primary" disabled={saving}>
                <Save size={16} /> {saving ? 'Guardando...' : 'Guardar todo'}
              </button>
            )}
            <button type="button" onClick={load} className={styles.btnRefresh} aria-label="Actualizar precios">
              <RefreshCw size={16} />
            </button>
          </div>
        </div>
        <p className={styles.sectionDesc}>
          Precios con IVA, por zona y tamaño. La zona sale del código postal (con un transporte, la del transporte) y el
          tamaño, de los productos de la venta. Un cambio vale para los envíos que se carguen desde su fecha: los que ya
          tienen precio no se mueven.
        </p>
        {!zones && !error && <div className={styles.loading}>Cargando precios de envío...</div>}
        {zones && (
          <PhoneTable className={`${styles.tableWrapper} ${styles.tablaCostos}`}>
            <table className={styles.table}>
              <thead>
                <tr>
                  <th>Zona</th>
                  {SIZES.map(({ key, label }) => (
                    <th key={key}>{label}</th>
                  ))}
                  <th>Nos cuesta hoy, sin IVA</th>
                </tr>
              </thead>
              <tbody>
                {zones.map((row) => (
                  <tr key={row.zone}>
                    <td className={styles.logisticaCell}>
                      <div className={styles.logisticaName}>{row.zone}</div>
                      <input
                        type="date"
                        min={toLocalDateString()}
                        className={styles.logisticaDate}
                        aria-label={`Los precios nuevos de ${row.zone} valen desde`}
                        value={dayOf(row.zone)}
                        onChange={(e) => setDays((prev) => ({ ...prev, [row.zone]: e.target.value }))}
                      />
                    </td>
                    {SIZES.map(({ key, label }) => {
                      const cell = row.prices[key];
                      return (
                        <td
                          key={key}
                          className={`${styles.costoCell} ${isChanged(row, key) ? styles.costoCellChanged : ''}`}
                        >
                          <div className={styles.costoInputGroup}>
                            <span className={styles.costoPrefix}>$</span>
                            <input
                              type="number"
                              min={0}
                              step="0.01"
                              className={styles.costoInput}
                              placeholder="—"
                              aria-label={`${row.zone}, ${label.toLowerCase()}`}
                              value={typed[keyOf(row.zone, key)] ?? (cell?.price == null ? '' : Number(cell.price))}
                              onChange={(e) =>
                                setTyped((prev) => ({ ...prev, [keyOf(row.zone, key)]: e.target.value }))
                              }
                            />
                          </div>
                          {cell?.valid_from && (
                            <span className={styles.costoVigente}>desde {formatDateOnly(cell.valid_from)}</span>
                          )}
                          {cell?.next_from && (
                            <span className={styles.costoVigente}>
                              {dinero(cell.next_price)} desde {formatDateOnly(cell.next_from)}
                            </span>
                          )}
                        </td>
                      );
                    })}
                    <td>{costOf(row)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </PhoneTable>
        )}
      </section>
      <Toast toast={toast} onClose={hideToast} />
    </div>
  );
}
