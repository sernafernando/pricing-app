import { useEffect, useRef, useState } from 'react';
import ModalTesla from '../ModalTesla';
import { envioGbpAPI } from './envioGbpApi';
import { CAMPO } from './pedidosFormat';
import { formatEntero, formatFecha, mensajeError } from './vinculacionesFormat';
import PhoneTable from '../kit/PhoneTable';
import pedidos from './Pedidos.module.css';
import styles from './EnvioGbp.module.css';

const PERMISO = 'tienda_nube.enviar_pedidos_gbp';

const ESTADO_ENVIO = {
  sending: 'Enviando',
  created: 'Creado en GBP',
  uncertain: 'Sin confirmar',
  failed: 'Falló',
  gbp_exists: 'Ya estaba en GBP',
};

const PERIODO = { antes_30_11: 'Antes del 30/11', desde_30_11: 'Desde el 30/11' };
const COLUMNAS = [
  ['match', 'Coinciden'],
  ['diff', 'Con diferencias'],
  ['gbp_missing', 'Sin pedido de GBP'],
  ['pending', 'Pendientes'],
  ['review', 'A revisar'],
];

/** "2153740201, 2153740202" -> [2153740201, 2153740202], without repeats. */
const pedidosDe = (texto) => [...new Set((texto.match(/\d+/g) ?? []).map(Number))];

// The `datetime-local` value is the browser's local time (it reads it back as local time when saving).
const dosDigitos = (n) => String(n).padStart(2, '0');
const aLocal = (iso) => {
  if (!iso) return '';
  const d = new Date(iso);
  return `${d.getFullYear()}-${dosDigitos(d.getMonth() + 1)}-${dosDigitos(d.getDate())}T${dosDigitos(d.getHours())}:${dosDigitos(d.getMinutes())}`;
};

const ERROR_ENVIO = {
  PedidoIncierto: 'GBP no contestó claro: se confirma solo cuando aparece en GBP',
  uncertain_expired: 'Sin confirmar hace más de 2 días: revisar a mano en GBP',
  stale_claim: 'El envío se cortó: se confirma solo cuando aparece en GBP',
  payload_incomplete: 'Al pedido armado le falta algo: revisarlo en la sombra',
  annotation_failed: 'Falló la anotación: se reintenta',
  state_failed: 'Falló el cambio de estado: se reintenta',
  order_not_found: 'El pedido no aparece en GBP: se reintenta',
  follow_up_expired: 'La anotación o el estado fallaron 5 veces: revisar a mano en GBP',
  customer_gbp_rechazo: 'GBP rechazó el alta del cliente 3 veces: cargar el cliente a mano',
  customer_alta_disabled: 'El alta de clientes en GBP está apagada',
  customer_claimed: 'Hay otra alta de ese cliente en curso o sin confirmar: se reintenta',
  gbp_rechazo: 'GBP rechazó el alta del cliente: se reintenta',
  registro_local_fallido: 'El cliente se creó en GBP pero no se pudo guardar en Pricing: se reintenta',
  customer_error: 'Falló la creación del cliente: se reintenta',
  gbp_incierto: 'GBP no contestó claro al crear el cliente: revisar si quedó creado',
  customer_ambiguous: 'Hay más de un cliente con ese documento',
  customer_invalid: 'Faltan datos del comprador para el alta',
  error_arca: 'ARCA no respondió: se reintenta',
  sin_persona_arca: 'ARCA no conoce ese CUIT: cargar el cliente a mano',
  sin_dato_arca: 'ARCA no informa la condición de IVA: cargar el cliente a mano',
};

function textoError(error) {
  if (!error) return '—';
  const rechazo = /^PedidoRechazado(?: (.+))?$/.exec(error);
  if (rechazo) return rechazo[1] ? `GBP rechazó el pedido (código ${rechazo[1]})` : 'GBP rechazó el pedido';
  return ERROR_ENVIO[error] ?? error;
}

function Historial({ cambios }) {
  if (cambios.length === 0) return <p className={pedidos.nota}>Todavía no hubo cambios.</p>;
  return (
    <PhoneTable>
      <table className={pedidos.tablaCampos} aria-label="Cambios del envío">
        <thead>
          <tr>
            <th scope="col">Cuándo</th>
            <th scope="col">Quién</th>
            <th scope="col">Envío</th>
            <th scope="col">Solo estos pedidos</th>
            <th scope="col">Desde</th>
          </tr>
        </thead>
        <tbody>
          {cambios.map((c) => (
            <tr key={c.id}>
              <td>{formatFecha(c.cambiado_at)}</td>
              <td>{c.usuario ?? '—'}</td>
              <td>{c.despues?.enabled ? 'Encendido' : 'Apagado'}</td>
              <td>{c.despues?.only_orders?.length ? c.despues.only_orders.join(', ') : 'Todos'}</td>
              <td>{c.despues?.send_from ? formatFecha(c.despues.send_from) : '—'}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </PhoneTable>
  );
}

function Comparacion({ datos }) {
  return (
    <>
      <p className={pedidos.explicacion}>
        Todos los pedidos de Tienda Nube desde el {formatFecha(datos.desde)} ({formatEntero(datos.total)}): lo que Pricing
        mandaría contra lo que hizo GBP. Antes del 30/11 el módulo de GBP creaba solo algunos pedidos, así que ahí "sin pedido
        de GBP" es esperable.
      </p>
      <PhoneTable>
        <table className={pedidos.tablaCampos} aria-label="Comparación por período">
          <thead>
            <tr>
              <th scope="col">Período</th>
              <th scope="col" className={pedidos.num}>
                Pedidos
              </th>
              {COLUMNAS.map(([id, etiqueta]) => (
                <th key={id} scope="col" className={pedidos.num}>
                  {etiqueta}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {datos.periodos.map((p) => (
              <tr key={p.nombre}>
                <th scope="row">{PERIODO[p.nombre] ?? p.nombre}</th>
                <td className={pedidos.num}>{formatEntero(p.total)}</td>
                {COLUMNAS.map(([id]) => (
                  <td key={id} className={pedidos.num}>
                    {formatEntero(p.por_estado?.[id] ?? 0)}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </PhoneTable>
      <PhoneTable>
        <table className={pedidos.tablaCampos} aria-label="Diferencias por campo">
          <thead>
            <tr>
              <th scope="col">Campo</th>
              <th scope="col" className={pedidos.num}>
                Iguales
              </th>
              <th scope="col" className={pedidos.num}>
                Diferencias explicadas
              </th>
              <th scope="col" className={pedidos.num}>
                Sin explicar
              </th>
            </tr>
          </thead>
          <tbody>
            {datos.campos.map((c) => (
              <tr key={c.campo}>
                <th scope="row">{CAMPO[c.campo] ?? c.campo}</th>
                <td className={pedidos.num}>{formatEntero(c.iguales)}</td>
                <td className={pedidos.num}>{formatEntero(c.explicadas)}</td>
                <td className={pedidos.num}>{formatEntero(c.sin_explicar)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </PhoneTable>
      {datos.sin_explicar.length === 0 ? (
        <p className={pedidos.nota}>Ningún pedido tiene diferencias sin explicar.</p>
      ) : (
        <PhoneTable>
          <table className={pedidos.tablaCampos} aria-label="Pedidos con diferencias sin explicar">
            <thead>
              <tr>
                <th scope="col">Pedido</th>
                <th scope="col">Fecha</th>
                <th scope="col">Campos</th>
              </tr>
            </thead>
            <tbody>
              {datos.sin_explicar.map((p) => (
                <tr key={p.tn_order_id}>
                  <th scope="row">#{p.number ?? p.tn_order_id}</th>
                  <td>{formatFecha(p.tn_created_at)}</td>
                  <td>{p.campos.map((c) => CAMPO[c] ?? c).join(', ')}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </PhoneTable>
      )}
    </>
  );
}

/**
 * "Envío a GBP" (tn-pedidos-gbp; owner 22/12: "ponele un switch al p3"): the switch that lets Pricing create the Tienda
 * Nube orders in GBP, OFF by default. Turning it on asks for confirmation; turning it off is immediate (the sender reads
 * it before every order). Optional: only some TN orders, and from which date. Only `tienda_nube.enviar_pedidos_gbp` can
 * change it; every change is listed with who made it. Also the send rows and the backlog comparison.
 */
export default function EnvioGbp() {
  const [estado, setEstado] = useState(null);
  const [error, setError] = useState(null);
  const [cambios, setCambios] = useState([]);
  const [lista, setLista] = useState('');
  const [desde, setDesde] = useState('');
  const [confirmar, setConfirmar] = useState(false);
  const [guardando, setGuardando] = useState(false);
  const [comparacion, setComparacion] = useState({ abierta: false, datos: null, error: null });
  // No state update after the panel left the screen (every read and save below is async).
  const montado = useRef(true);

  const cargarCambios = () => {
    envioGbpAPI
      .cambios()
      .then(({ data }) => montado.current && setCambios(data ?? []))
      .catch(() => montado.current && setCambios([]));
  };

  useEffect(() => {
    montado.current = true;
    envioGbpAPI
      .estado()
      .then(({ data }) => {
        if (!montado.current) return;
        setEstado(data);
        setLista(data.config.only_orders.join(', '));
        setDesde(aLocal(data.config.send_from));
      })
      .catch((err) => montado.current && setError(mensajeError(err, 'No se pudo cargar el envío a GBP.')));
    cargarCambios();
    return () => {
      montado.current = false;
    };
    // Loads once on mount; `cargarCambios` only reads the API and the `montado` ref.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const guardar = async (enabled) => {
    setGuardando(true);
    setError(null);
    try {
      const { data } = await envioGbpAPI.guardar({
        enabled,
        only_orders: pedidosDe(lista),
        send_from: desde ? new Date(desde).toISOString() : null,
      });
      if (!montado.current) return;
      setEstado((prev) => ({ ...prev, config: data }));
      setLista(data.only_orders.join(', '));
      setDesde(aLocal(data.send_from));
      setConfirmar(false);
      cargarCambios();
    } catch (err) {
      if (montado.current) setError(mensajeError(err, 'No se pudo guardar.'));
    } finally {
      if (montado.current) setGuardando(false);
    }
  };

  const abrirComparacion = () => {
    const abierta = !comparacion.abierta;
    setComparacion((prev) => ({ ...prev, abierta }));
    if (abierta && !comparacion.datos) {
      envioGbpAPI
        .comparacion()
        .then(({ data }) => montado.current && setComparacion({ abierta: true, datos: data, error: null }))
        .catch(
          (err) =>
            montado.current &&
            setComparacion({ abierta: true, datos: null, error: mensajeError(err, 'No se pudo cargar.') }),
        );
    }
  };

  if (!estado) {
    return (
      <section className={pedidos.card} aria-label="Envío a GBP">
        {error ? (
          <p className={pedidos.errorTexto} role="alert">
            {error}
          </p>
        ) : (
          <p className={pedidos.nota} role="status">
            Cargando el envío a GBP…
          </p>
        )}
      </section>
    );
  }

  const { config, puede_cambiar: puedeCambiar } = estado;
  const encendido = config.enabled;

  return (
    <section className={pedidos.card} aria-label="Envío a GBP">
      <div className={styles.encabezado}>
        <div className={styles.switchFila}>
          <button
            type="button"
            role="switch"
            aria-checked={encendido}
            aria-label="Crear los pedidos en GBP"
            className={styles.switch}
            disabled={!puedeCambiar || guardando}
            onClick={() => (encendido ? guardar(false) : setConfirmar(true))}
          />
          <span>Crear los pedidos de Tienda Nube en GBP: {encendido ? 'encendido' : 'apagado'}</span>
        </div>
        {config.updated_at && (
          <span className={pedidos.secundario}>
            Último cambio: {config.updated_by ?? '—'}, {formatFecha(config.updated_at)}
          </span>
        )}
      </div>
      <p className={pedidos.explicacion}>
        Encendido, Pricing crea en GBP los pedidos que la sombra arma (nunca dos veces el mismo: antes busca en GBP si ya
        existe). Apagado no escribe nada en GBP. Si cargás pedidos, solo se mandan esos.
      </p>
      {!puedeCambiar && <p className={styles.aviso}>Para cambiarlo hace falta el permiso {PERMISO}.</p>}
      {!estado.canal_configurado && (
        <p className={styles.aviso}>
          El canal Tienda Nube no tiene usuario de GBP: cargalo en Admin → Usuarios GBP antes de encender el envío.
        </p>
      )}
      <div className={styles.campos}>
        <label className={styles.campo}>
          <span>Solo estos pedidos de Tienda Nube (ids, vacío = todos)</span>
          <input
            className={styles.input}
            type="text"
            value={lista}
            disabled={!puedeCambiar}
            onChange={(e) => setLista(e.target.value)}
          />
        </label>
        <label className={styles.campo}>
          <span>Pedidos creados desde (vacío = desde que se enciende)</span>
          <input
            className={styles.input}
            type="datetime-local"
            value={desde}
            disabled={!puedeCambiar}
            onChange={(e) => setDesde(e.target.value)}
          />
        </label>
        {puedeCambiar && encendido && (
          <button type="button" className="btn-tesla outline sm" disabled={guardando} onClick={() => guardar(true)}>
            Guardar cambios
          </button>
        )}
      </div>
      {error && (
        <p className={pedidos.errorTexto} role="alert">
          {error}
        </p>
      )}

      <div className={styles.conteos}>
        {Object.entries(ESTADO_ENVIO).map(([id, etiqueta]) => (
          <span key={id}>
            {etiqueta}: <strong>{formatEntero(estado.counts?.[id] ?? 0)}</strong>
          </span>
        ))}
      </div>
      {estado.filas.length > 0 && (
        <PhoneTable>
          <table className={pedidos.tablaCampos} aria-label="Envíos a GBP">
            <thead>
              <tr>
                <th scope="col">Pedido</th>
                <th scope="col">Estado</th>
                <th scope="col">Pedido de GBP</th>
                <th scope="col">Intentos</th>
                <th scope="col">Detalle</th>
              </tr>
            </thead>
            <tbody>
              {estado.filas.map((f) => (
                <tr key={f.tn_order_id}>
                  <th scope="row">#{f.number ?? f.tn_order_id}</th>
                  <td>{ESTADO_ENVIO[f.state] ?? f.state}</td>
                  <td>{f.soh_id ?? '—'}</td>
                  <td>{formatEntero(f.attempts)}</td>
                  <td>{textoError(f.error)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </PhoneTable>
      )}

      <h2 className={pedidos.titulo}>Cambios del envío</h2>
      <Historial cambios={cambios} />

      <button type="button" className="btn-tesla outline sm" aria-expanded={comparacion.abierta} onClick={abrirComparacion}>
        Comparación del backlog
      </button>
      {comparacion.abierta &&
        (comparacion.error ? (
          <p className={pedidos.errorTexto} role="alert">
            {comparacion.error}
          </p>
        ) : comparacion.datos ? (
          <Comparacion datos={comparacion.datos} />
        ) : (
          <p className={pedidos.nota} role="status">
            Cargando la comparación…
          </p>
        ))}

      {confirmar && (
        <ModalTesla
          isOpen
          onClose={() => setConfirmar(false)}
          closeOnOverlay={false}
          title="Encender el envío a GBP"
          size="md"
          footer={
            <div className={styles.campos}>
              <button type="button" className="btn-tesla outline sm" onClick={() => setConfirmar(false)} disabled={guardando}>
                Cancelar
              </button>
              <button type="button" className="btn-tesla primary sm" onClick={() => guardar(true)} disabled={guardando}>
                Encender
              </button>
            </div>
          }
        >
          <p className={pedidos.explicacion}>
            Pricing va a crear en GBP{' '}
            {pedidosDe(lista).length ? `solo estos pedidos: ${pedidosDe(lista).join(', ')}` : 'todos los pedidos de Tienda Nube'}
            {desde ? `, creados desde ${formatFecha(new Date(desde).toISOString())}` : ', creados desde ahora'}. Se puede
            apagar en cualquier momento.
          </p>
        </ModalTesla>
      )}
    </section>
  );
}
