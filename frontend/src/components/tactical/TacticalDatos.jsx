/**
 * TacticalDatos — the first card of Nuevo tactical, as the approved design draws it: the type (Sell in | Sell out,
 * the ones the user cannot manage off) and the tactical's data: name, its brands (chips, one or more), the brand's reference, validity,
 * currency, the exchange-rate mode in USD (a fixed rate asks its value), store scope, cap mode preview, conditions
 * and a note.
 *
 * `form` holds the fields as typed; `onChange(cambios)` merges the changed ones; `onTipo(tipo)` switches the type.
 * `gruposTiendas` are clave-collapsed official stores (`tiendasActivas`: how many are active); `ejemploTope` and `topesLineas` (every line's cap) drive the live cap preview.
 */
import { Fragment } from 'react';
import { X } from 'lucide-react';
import Seg from './Seg';
import { ALCANCE_INICIAL, ALCANCE_POR_TIENDA, CANALES_PICKER, ML, esCanal, previewTope } from './tacticalTiendas';
import styles from './TacticalDatos.module.css';

const TIPOS = [
  { value: 'sell_in', label: 'Sell in' },
  { value: 'sell_out', label: 'Sell out' },
];

const TC_MODOS = [
  { value: 'al_cobro', label: 'Al cobro' },
  { value: 'fijo', label: 'Fijo' },
  { value: 'dia_venta', label: 'Día de la venta' },
];

export default function TacticalDatos({
  form,
  onChange,
  onTipo,
  tiposNoDisponibles = [],
  marcas = [],
  gruposTiendas = [],
  tiendasActivas,
  ejemploTope = null,
  topesLineas = [],
  alcancePorTienda = ALCANCE_POR_TIENDA,
  porFactura = false,
  faltantes = [], // after a failed save: nombre | marcas | vigencia | tipoCambio | tiendas
}) {
  const usd = form.moneda === 'USD';
  const marcasElegidas = form.marcas ?? [];
  const todasTiendas = form.todasTiendas !== false;
  const tiendaKeys = form.tiendaKeys ?? ALCANCE_INICIAL.tiendaKeys;
  const conMl = tiendaKeys.includes(ML);
  const topeCompartido = Boolean(form.topeCompartido);
  const falta = (campo) => faltantes.includes(campo);
  const preview = previewTope({
    todasTiendas,
    seleccionKeys: tiendaKeys,
    grupos: gruposTiendas,
    tiendasActivas,
    topeCompartido,
    ejemploTope,
    lineas: topesLineas,
  });
  const campo = (nombre) => (e) => {
    const { type, checked, value } = e.target;
    onChange({ [nombre]: type === 'checkbox' ? checked : value });
  };
  const toggleKey = (key) => {
    const next = tiendaKeys.includes(key) ? tiendaKeys.filter((k) => k !== key) : [...tiendaKeys, key];
    onChange({ tiendaKeys: next });
  };

  return (
    <section className={styles.card} aria-labelledby="tactical-datos">
      <div className={styles.typebar}>
        <div className={styles.typebarRow}>
          <span className={styles.lbl}>Tipo</span>
          <Seg
            label="Tipo"
            options={TIPOS}
            value={form.tipo}
            disabled={tiposNoDisponibles}
            onChange={onTipo}
          />
        </div>
        <p className={styles.typebarHelp}>
          Sell out: la marca te paga por cada unidad vendida. Sell in: baja el costo de lo que vendés.
        </p>
      </div>
      <div className={styles.cardHead}>
        <h2 id="tactical-datos">Datos del tactical</h2>
      </div>
      <div className={styles.cardBody}>
        <div className={styles.gridForm}>
          <div className={`${styles.field} ${styles.span2}`}>
            <label htmlFor="tactical-nombre">
              Nombre <span className={styles.req} aria-hidden="true">*</span>
            </label>
            <input
              id="tactical-nombre"
              aria-label="Nombre"
              aria-required="true"
              aria-invalid={falta('nombre') || undefined}
              className={`${styles.ctl} ${falta('nombre') ? styles.ctlFalta : ''}`}
              type="text"
              maxLength={200}
              value={form.nombre}
              onChange={campo('nombre')}
            />
          </div>
          <div className={`${styles.field} ${falta('marcas') ? styles.fieldFalta : ''}`}>
            <label htmlFor="tactical-marca">
              Marca <span className={styles.req} aria-hidden="true">*</span>
            </label>
            {marcasElegidas.length > 0 && (
              <div className={styles.chips}>
                {marcasElegidas.map((m) => (
                  <span key={m} className={styles.chip}>
                    <span className={styles.chipText} title={m}>
                      {m}
                    </span>
                    <button
                      type="button"
                      className={styles.chipX}
                      aria-label={`Quitar ${m}`}
                      onClick={() => onChange({ marcas: marcasElegidas.filter((x) => x !== m) })}
                    >
                      <X size={10} aria-hidden="true" />
                    </button>
                  </span>
                ))}
              </div>
            )}
            <select
              id="tactical-marca"
              aria-label="Marca"
              aria-required="true"
              aria-invalid={falta('marcas') || undefined}
              className={`${styles.ctl} ${falta('marcas') ? styles.ctlFalta : ''}`}
              value=""
              onChange={(e) => e.target.value && onChange({ marcas: [...marcasElegidas, e.target.value] })}
              aria-describedby="tactical-marca-help"
            >
              <option value="">{marcasElegidas.length ? 'Agregar otra marca' : 'Elegí una marca'}</option>
              {marcas
                .filter((m) => !marcasElegidas.includes(m))
                .map((m) => (
                  <option key={m} value={m}>
                    {m}
                  </option>
                ))}
            </select>
            <span className={styles.help} id="tactical-marca-help">
              Se usa para filtrar los tacticals por marca. Podés elegir más de una.
            </span>
          </div>
          <div className={styles.field}>
            <label htmlFor="tactical-referencia">
              Referencia de la marca <span className={styles.optional}>(opcional)</span>
            </label>
            <input
              id="tactical-referencia"
              aria-label="Referencia de la marca"
              className={styles.ctl}
              type="text"
              maxLength={200}
              value={form.referencia}
              onChange={campo('referencia')}
            />
          </div>
          {porFactura ? (
            <div className={`${styles.field} ${styles.span2}`}>
              <span className={styles.lbl}>Vigencia</span>
              <strong>Por factura</strong>
              <span className={styles.subLabel}>Cada factura aplica hasta que se vendan sus unidades.</span>
            </div>
          ) : (
            <div className={`${styles.field} ${styles.span2}`}>
              <span className={styles.lbl}>
                Vigencia <span className={styles.req} aria-hidden="true">*</span>
              </span>
              {/* Desde/Hasta are inline prefixes, so the date inputs sit on the reference input's row (S1). */}
              <div className={styles.dates}>
                <div className={styles.dateCtl}>
                  <label htmlFor="tactical-desde" className={styles.prefix}>
                    Desde
                  </label>
                  <input
                    id="tactical-desde"
                    aria-required="true"
                    aria-invalid={falta('vigencia') || undefined}
                    className={`${styles.ctl} ${falta('vigencia') ? styles.ctlFalta : ''}`}
                    type="date"
                    value={form.fechaDesde}
                    onChange={campo('fechaDesde')}
                  />
                </div>
                <div className={styles.dateCtl}>
                  <label htmlFor="tactical-hasta" className={styles.prefix}>
                    Hasta
                  </label>
                  <input
                    id="tactical-hasta"
                    aria-required="true"
                    aria-invalid={falta('vigencia') || undefined}
                    className={`${styles.ctl} ${falta('vigencia') ? styles.ctlFalta : ''}`}
                    type="date"
                    value={form.fechaHasta}
                    onChange={campo('fechaHasta')}
                  />
                </div>
              </div>
            </div>
          )}
          {/* USD | ARS sized to its content; the exchange-rate mode takes the rest of the cell (S2). */}
          <div className={styles.monedaRow}>
            <div className={`${styles.field} ${styles.moneda}`}>
              <span className={styles.lbl}>Moneda</span>
              <Seg
                label="Moneda"
                options={[
                  { value: 'USD', label: 'USD' },
                  { value: 'ARS', label: 'ARS' },
                ]}
                value={form.moneda}
                onChange={(moneda) => onChange({ moneda })}
              />
            </div>
            {usd && (
              <div className={`${styles.field} ${styles.tc}`}>
                <label htmlFor="tactical-tc">Tipo de cambio</label>
                <select id="tactical-tc" className={styles.ctl} value={form.tcModo} onChange={campo('tcModo')}>
                  {TC_MODOS.map((m) => (
                    <option key={m.value} value={m.value}>
                      {m.label}
                    </option>
                  ))}
                </select>
                {form.tcModo === 'fijo' && (
                  <input
                    className={`${styles.ctl} ${styles.tcFijo} ${falta('tipoCambio') ? styles.ctlFalta : ''}`}
                    type="text"
                    inputMode="decimal"
                    aria-label="Tipo de cambio fijo"
                    aria-invalid={falta('tipoCambio') || undefined}
                    placeholder="ARS por USD"
                    value={form.tipoCambio}
                    onChange={campo('tipoCambio')}
                  />
                )}
              </div>
            )}
          </div>
          <div className={`${styles.field} ${styles.span2}`}>
            <span className={styles.lbl}>Condiciones</span>
            <div className={`${styles.checks} ${styles.checksRow}`}>
              <label className={styles.check}>
                <input type="checkbox" checked={form.incluyeIva} onChange={campo('incluyeIva')} />
                <span>Los montos incluyen IVA</span>
              </label>
              <label className={styles.check}>
                <input type="checkbox" checked={form.acumulable} onChange={campo('acumulable')} />
                <span>Se acumula con otras campañas</span>
              </label>
            </div>
          </div>
          {alcancePorTienda && (
            <div
              className={`${styles.field} ${styles.span2} ${falta('tiendas') ? styles.fieldFalta : ''}`}
              data-testid="tactical-tiendas"
            >
              <span className={styles.lbl} id="tactical-tiendas-label">
                Tiendas donde aplica
              </span>
              {/* Owner (2026-12-02): "ml, web, por fuera, y luego ml tiene el filtro de tienda dentro". */}
              <div className={styles.checks} role="group" aria-labelledby="tactical-tiendas-label">
                {CANALES_PICKER.map((c) => (
                  <Fragment key={c.value}>
                    <label className={styles.check}>
                      <input
                        type="checkbox"
                        checked={tiendaKeys.includes(c.value)}
                        onChange={() => toggleKey(c.value)}
                      />
                      <span>{c.label}</span>
                    </label>
                    {c.value === ML && conMl && (
                      <div className={styles.subChecks}>
                        <label className={styles.check}>
                          <input
                            type="checkbox"
                            checked={todasTiendas}
                            onChange={(e) => onChange({ todasTiendas: e.target.checked })}
                          />
                          <span>Todas las tiendas oficiales</span>
                        </label>
                        {!todasTiendas &&
                          gruposTiendas.map((g) => (
                            <label key={g.value} className={styles.check}>
                              <input
                                type="checkbox"
                                checked={tiendaKeys.includes(g.value)}
                                onChange={() => toggleKey(g.value)}
                              />
                              <span>{g.label}</span>
                            </label>
                          ))}
                        {!todasTiendas &&
                          tiendaKeys
                            .filter((k) => k !== ML && !esCanal(k) && !gruposTiendas.some((g) => g.value === k))
                            .map((k) => (
                              // A renewed store no group covers any more: shown so it can be kept or unticked.
                              <label key={k} className={styles.check}>
                                <input type="checkbox" checked onChange={() => toggleKey(k)} />
                                <span>{`Tienda ${k}`}</span>
                              </label>
                            ))}
                      </div>
                    )}
                  </Fragment>
                ))}
              </div>
              <label className={`${styles.check} ${styles.topeToggle}`}>
                <input type="checkbox" checked={topeCompartido} onChange={campo('topeCompartido')} />
                <span>Tope compartido entre las tiendas elegidas</span>
              </label>
              <div className={styles.previewTope} aria-live="polite">
                <span className={styles.previewTitulo}>{preview.titulo}</span>
                {preview.filas.length === 0 ? (
                  <p className={styles.previewAyuda}>{preview.ayuda}</p>
                ) : (
                  <>
                    <ul className={styles.previewLista}>
                      {preview.filas.map((fila) => (
                        <li key={fila.label}>
                          <span>{fila.label}</span>
                          <span>{fila.valor}</span>
                        </li>
                      ))}
                    </ul>
                    {preview.lineas.length > 0 && (
                      <ul className={styles.previewLista} aria-label="Tope de cada línea">
                        {preview.lineas.map((linea) => (
                          <li key={linea.label}>
                            <span>{linea.label}</span>
                            <span>{linea.valor}</span>
                          </li>
                        ))}
                      </ul>
                    )}
                    <p className={styles.previewAyuda}>{preview.ayuda}</p>
                  </>
                )}
              </div>
            </div>
          )}
          <div className={`${styles.field} ${styles.span2}`}>
            <label htmlFor="tactical-nota">
              Nota <span className={styles.optional}>(opcional)</span>
            </label>
            <textarea
              id="tactical-nota"
              aria-label="Nota"
              className={styles.ctl}
              placeholder="Condiciones acordadas con la marca, contacto, número de acuerdo…"
              maxLength={2000}
              value={form.nota}
              onChange={campo('nota')}
            />
          </div>
        </div>
      </div>
    </section>
  );
}
