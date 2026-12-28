import { useCallback, useEffect, useRef, useState } from 'react';
import { Plus, UserPlus } from 'lucide-react';
import ClienteAltaModal from '../components/clientes/ClienteAltaModal';
import DocumentMessages from '../components/documentMessages/DocumentMessages';
import SegmentedControl from '../components/kit/SegmentedControl';
import StatusPill from '../components/kit/StatusPill';
import InvoiceBadge from '../components/saleInvoices/InvoiceBadge';
import { CancelSaleDialog } from '../components/saleInvoices/InvoiceDialogs';
import SaleInvoices from '../components/saleInvoices/SaleInvoices';
import SaleSummary from '../components/saleInvoices/SaleSummary';
import SaleShipments from '../components/shipments/SaleShipments';
import BuscadorOpciones from '../components/ventaFueraPedido/BuscadorOpciones';
import LineaVenta from '../components/ventaFueraPedido/LineaVenta';
import TotalesVenta from '../components/ventaFueraPedido/TotalesVenta';
import { dinero, fechaHora, mensajeError } from '../components/ventasFueraPdf/formato';
import { usePermisos } from '../contexts/PermisosContext';
import useCalculoVenta from '../hooks/useCalculoVenta';
import useVentaDelAviso from '../hooks/useVentaDelAviso';
import useVistaPrecio from '../hooks/useVistaPrecio';
import api from '../services/api';
import { newRequestKey } from '../utils/requestKey';
import {
  ESTADOS,
  MARKUP,
  VISTAS,
  comoTexto,
  cuerpoDeLinea,
  nuevaLinea,
  porcentaje,
  problemaDe,
  tienePrecio,
} from '../utils/ventaFueraPedido';
import styles from './VentaFueraPedidos.module.css';

const BASE_URL = '/ventas-fuera-pedidos';
// `leida`: the saved sale when it is no longer a draft. It is only shown.
const VACIA = {
  id: null,
  actualizadoEl: null,
  cliente: null,
  vendedor: null,
  nombreVendedor: null,
  lineas: [],
  leida: null,
};
const SIN_VENDEDORES = { vendedores: [], vendedor: null, vendedor_editable: false, ver_markup: false };

const buscarClientes = (q) => api.get(`${BASE_URL}/clientes`, { params: { q } }).then((r) => r.data);
const buscarProductos = (q) => api.get(`${BASE_URL}/productos`, { params: { q } }).then((r) => r.data);

const documentoDe = (c) => [c.documento_tipo, c.documento].filter(Boolean).join(' ');

const opcionCliente = (c) => ({
  clave: c.cust_id,
  titulo: `${c.nombre || 'Sin nombre'} · N° ${c.cust_id}`,
  detalle: [documentoDe(c), c.condicion_iva, c.localidad].filter(Boolean).join(' · '),
  motivo: c.motivo,
});

const opcionProducto = (p) => ({
  clave: p.item_id,
  titulo: p.descripcion || p.codigo,
  detalle: [p.codigo, p.marca, `IVA ${porcentaje(p.iva)}`].filter(Boolean).join(' · '),
  motivo: p.motivo,
});

/** The saved sale as the form holds it, with the products as they are now (`GET .../productos/elegidos`). */
function aFormulario(pedido, productos) {
  const actuales = new Map(productos.map((p) => [p.item_id, p]));
  return {
    ...VACIA,
    id: pedido.id,
    actualizadoEl: pedido.actualizado_el,
    cliente: pedido.cliente,
    vendedor: pedido.vendedor?.sm_id ?? null,
    nombreVendedor: pedido.vendedor?.nombre ?? null,
    lineas: pedido.lineas.map((l) => {
      const producto = actuales.get(l.item_id) ?? {
        item_id: l.item_id,
        codigo: l.codigo,
        descripcion: l.descripcion,
        iva: l.iva,
        precio_gremio: null,
        precio_sugerido: null,
        precio_gremio_con_iva: null,
        precio_sugerido_con_iva: null,
        motivo: 'Ya no está en Productos: quitalo',
      };
      return nuevaLinea(producto, {
        cantidad: String(l.cantidad),
        modo: l.modo,
        texto: comoTexto(l.modo, l.valor),
        lineaId: l.id,
        fijo: l.fijo,
      });
    }),
  };
}

function Cliente({ cliente, puedeCrear, onElegir, onCrear }) {
  if (cliente) {
    return (
      <div className={styles.elegido}>
        <div className={styles.datosCliente}>
          <strong>{cliente.nombre || 'Sin nombre'}</strong>
          <span>{[`N° ${cliente.cust_id}`, documentoDe(cliente)].filter(Boolean).join(' · ')}</span>
          <span>{[cliente.condicion_iva, cliente.localidad].filter(Boolean).join(' · ')}</span>
          {cliente.motivo && <span className={styles.motivo}>{cliente.motivo}: elegí otro</span>}
        </div>
        <button type="button" className="btn-tesla ghost sm" onClick={() => onElegir(null)}>
          Cambiar cliente
        </button>
      </div>
    );
  }
  return (
    <div className={styles.buscarCliente}>
      <BuscadorOpciones
        etiqueta="Cliente"
        placeholder="Nombre, CUIT/DNI, dirección o N° de cliente"
        buscar={buscarClientes}
        opcion={opcionCliente}
        onElegir={onElegir}
        vacio="No hay clientes con ese dato."
      />
      {puedeCrear && (
        <button type="button" className="btn-tesla outline-subtle-primary" onClick={onCrear}>
          <UserPlus size={16} aria-hidden="true" /> Crear cliente
        </button>
      )}
    </div>
  );
}

function NoSePudoLeer({ error, onReintentar }) {
  return (
    <div role="alert" className={styles.error}>
      {error}{' '}
      <button type="button" className="btn-tesla ghost sm" onClick={onReintentar}>
        Reintentar
      </button>
    </div>
  );
}

function Cargadas({ cargadas, abierta, ocupado, onAbrir, onReintentar }) {
  if (cargadas.error) return <NoSePudoLeer error={cargadas.error} onReintentar={onReintentar} />;
  if (!cargadas.pedidos) return <p className={styles.nota}>Cargando…</p>;
  if (cargadas.pedidos.length === 0) return <p className={styles.nota}>Todavía no hay ventas cargadas.</p>;
  return (
    <>
      <ul className={styles.cargadas}>
        {cargadas.pedidos.map((p) => {
          const estado = ESTADOS[p.estado] ?? { texto: p.estado, tono: 'neutral' };
          return (
            <li key={p.id}>
              <button
                type="button"
                className={styles.cargada}
                aria-current={p.id === abierta ? 'true' : undefined}
                aria-label={`Abrir la venta ${p.id} de ${p.cliente.nombre}`}
                disabled={ocupado}
                onClick={() => onAbrir(p)}
              >
                <span className={styles.filaCargada}>
                  <strong>
                    N° {p.id} · {p.cliente.nombre}
                  </strong>
                  <span className={styles.importe}>{dinero(p.total)}</span>
                </span>
                <span className={styles.filaCargada}>
                  <span className={styles.nota}>
                    {[p.creado_por, fechaHora(p.creado_el)].filter(Boolean).join(' · ')}
                  </span>
                  <span className={styles.estado}>
                    <StatusPill tone={estado.tono} variant="soft">
                      {estado.texto}
                    </StatusPill>
                  </span>
                </span>
                <InvoiceBadge invoice={p.factura} />
              </button>
            </li>
          );
        })}
      </ul>
      {cargadas.total > cargadas.pedidos.length && (
        <p className={styles.nota}>
          Se ven las últimas {cargadas.pedidos.length} de {cargadas.total}.
        </p>
      )}
    </>
  );
}

/** CRM → Venta por fuera (odoo-migracion-plan P5): a sale is entered, kept as a draft and invoiced. While it is in
 * tests, only in ARCA's homologation. */
export default function VentaFueraPedidos() {
  const { tienePermiso } = usePermisos();
  const [vendedores, setVendedores] = useState(SIN_VENDEDORES);
  const [errorVendedores, setErrorVendedores] = useState(null);
  const [cargadas, setCargadas] = useState({ pedidos: null, total: 0, error: null });
  const [venta, setVenta] = useState(VACIA);
  const [sinGuardar, setSinGuardar] = useState(false);
  const [intento, setIntento] = useState(false);
  const [ocupado, setOcupado] = useState(false);
  const [mensaje, setMensaje] = useState(null);
  const [creando, setCreando] = useState(false);
  // `{ error }` while the window that annuls the sale is open.
  const [anulando, setAnulando] = useState(null);
  // What waits for the operator to accept losing the changes.
  const [pendiente, setPendiente] = useState(null);

  // The lines as they were before the last price or markup of the whole order, to go back.
  const [antes, setAntes] = useState(null);
  const vez = useRef(0);
  // Of the new sale on screen, until it is saved: with a lost answer, saving again does not save it twice.
  const claveNueva = useRef(null);

  const verMarkup = vendedores.ver_markup;
  const [vista, elegirVista] = useVistaPrecio(verMarkup);
  const calculo = useCalculoVenta(venta.lineas);

  const propio = vendedores.vendedor?.sm_id ?? null;
  const vendedor = venta.vendedor ?? propio;

  const cargarLista = useCallback(
    () =>
      api.get(BASE_URL).then(
        ({ data }) => setCargadas({ ...data, error: null }),
        (err) =>
          setCargadas({ pedidos: null, total: 0, error: mensajeError(err, 'No se pudieron leer las ventas cargadas.') }),
      ),
    [],
  );

  const cargarVendedores = useCallback(
    () =>
      api.get(`${BASE_URL}/opciones`).then(
        ({ data }) => {
          setVendedores(data);
          setErrorVendedores(null);
        },
        (err) => setErrorVendedores(mensajeError(err, 'No se pudieron leer los vendedores.')),
      ),
    [],
  );

  useEffect(() => {
    cargarLista();
    cargarVendedores();
  }, [cargarLista, cargarVendedores]);

  const cambiar = (cambio) => {
    setVenta((v) => ({ ...v, ...cambio }));
    setSinGuardar(true);
    setMensaje(null);
  };

  const cambiarLinea = (clave, cambio) =>
    cambiar({ lineas: venta.lineas.map((l) => (l.clave === clave ? { ...l, ...cambio } : l)) });

  /** The order's price or markup, spread by the server. Returns what is wrong, or null. */
  const aplicarAlPedido = async (pedido) => {
    setOcupado(true);
    setMensaje(null);
    try {
      const { data, claves } = await calculo.calcular(pedido);
      vez.current += 1;
      const nuevas = new Map();
      data.lineas.forEach((l, i) => {
        // One that was left as it was keeps what it had typed.
        const linea = venta.lineas.find((v) => v.clave === claves[i]);
        if (l.modo === null || linea.fijo || (pedido.modo === MARKUP && l.modo !== MARKUP)) return;
        nuevas.set(claves[i], {
          modo: l.modo,
          valor: l.valor,
          texto: comoTexto(l.modo, l.valor),
          lineaId: null,
          delPedido: vez.current,
        });
      });
      setAntes(new Map(venta.lineas.map(({ clave, modo, valor, texto, lineaId }) => [clave, { modo, valor, texto, lineaId }])));
      cambiar({ lineas: venta.lineas.map((l) => ({ ...l, ...nuevas.get(l.clave) })) });
      return null;
    } catch (err) {
      return mensajeError(err, 'No se pudo aplicar. Probá de nuevo.');
    } finally {
      setOcupado(false);
    }
  };

  /** Only the lines that still have that price: one typed later is newer. */
  const deshacer = () => {
    cambiar({
      lineas: venta.lineas.map((l) =>
        l.delPedido === vez.current ? { ...l, ...antes.get(l.clave), delPedido: null } : l,
      ),
    });
    setAntes(null);
  };

  const mostrar = (formulario) => {
    claveNueva.current = null;
    setVenta(formulario);
    setAntes(null);
    setSinGuardar(false);
    setIntento(false);
    setPendiente(null);
    setMensaje(null);
  };

  const abrir = async (pedido) => {
    setPendiente(null);
    setOcupado(true);
    try {
      const { data } = await api.get(`${BASE_URL}/productos/elegidos`, {
        params: { item_id: [...new Set(pedido.lineas.map((l) => l.item_id))] },
        paramsSerializer: { indexes: null },
      });
      mostrar(aFormulario(pedido, data));
    } catch (err) {
      setMensaje({ tipo: 'error', texto: mensajeError(err, 'No se pudo abrir la venta.') });
    } finally {
      setOcupado(false);
    }
  };

  const siSePuedePerder = (seguir) => (sinGuardar ? setPendiente(() => seguir) : seguir());

  const mostrarGuardada = (pedido) =>
    pedido.editable ? abrir(pedido) : mostrar({ ...VACIA, id: pedido.id, actualizadoEl: pedido.actualizado_el, leida: pedido });

  const abrirPorNumero = async (id) => {
    setPendiente(null);
    setOcupado(true);
    try {
      const { data } = await api.get(`${BASE_URL}/${id}`);
      await mostrarGuardada(data);
    } catch (err) {
      setMensaje({ tipo: 'error', texto: mensajeError(err, 'No se pudo abrir la venta.') });
    } finally {
      setOcupado(false);
    }
  };
  useVentaDelAviso((id) => id !== venta.id && siSePuedePerder(() => abrirPorNumero(id)), !ocupado);

  const enPantalla = useRef({});
  const lectura = useRef(0);
  useEffect(() => {
    enPantalla.current = { id: venta.id, actualizadoEl: venta.actualizadoEl, libre: !sinGuardar && !ocupado };
  });

  /** Its invoice moved: the sale is read again, unless that would take away what is being typed or saved. */
  const releer = async (id) => {
    cargarLista();
    lectura.current += 1;
    const esta = lectura.current;
    const { actualizadoEl } = enPantalla.current;
    // What arrives late, after another reading or after saving, is older than what is on the screen.
    const vigente = () =>
      esta === lectura.current && enPantalla.current.id === id && enPantalla.current.actualizadoEl === actualizadoEl;
    try {
      const { data } = await api.get(`${BASE_URL}/${id}`);
      if (vigente() && enPantalla.current.libre && data.actualizado_el !== actualizadoEl) await mostrarGuardada(data);
    } catch (err) {
      if (!vigente()) return;
      setMensaje({ tipo: 'error', texto: mensajeError(err, 'No se pudo volver a leer la venta. Abrila de nuevo.') });
    }
  };

  const anular = async (motivo) => {
    setOcupado(true);
    setAnulando({ error: null });
    try {
      const { data } = await api.post(`${BASE_URL}/${venta.id}/anular`, { motivo });
      setAnulando(null);
      await mostrarGuardada(data);
      setMensaje({ tipo: 'ok', texto: `Se anuló la venta N° ${data.id}.` });
    } catch (err) {
      setAnulando({ error: mensajeError(err, 'No sabemos si se anuló. Probá de nuevo.') });
    } finally {
      setOcupado(false);
      cargarLista();
    }
  };

  const elegirPorNumero = async (custId) => {
    setCreando(false);
    setOcupado(true);
    try {
      const { data } = await api.get(`${BASE_URL}/clientes/${custId}`);
      if (data.motivo) setMensaje({ tipo: 'error', texto: `No se puede elegir ${data.nombre}: ${data.motivo}.` });
      else cambiar({ cliente: data });
    } catch (err) {
      setMensaje({ tipo: 'error', texto: mensajeError(err, 'No se pudo leer el cliente.') });
    } finally {
      setOcupado(false);
    }
  };

  const faltantes = [
    !venta.cliente && 'el cliente',
    vendedor === null && 'el vendedor',
    venta.lineas.length === 0 && 'un producto',
  ].filter(Boolean);

  const guardar = async () => {
    setIntento(true);
    if (faltantes.length > 0) {
      setMensaje({ tipo: 'error', texto: `Falta elegir ${faltantes.join(', ')}.` });
      return;
    }
    if (venta.lineas.some(problemaDe)) {
      setMensaje({ tipo: 'error', texto: 'Revisá las líneas marcadas.' });
      return;
    }
    setOcupado(true);
    setMensaje(null);
    try {
      // The total goes with the sale: the server saves it only if it is the same.
      const { total } = calculo.alDia ? calculo.data : (await calculo.calcular()).data;
      const cuerpo = {
        pricing_cust_id: venta.cliente.cust_id,
        sm_id: vendedor,
        lineas: venta.lineas.map(cuerpoDeLinea),
        total,
      };
      const { data } = venta.id
        ? await api.put(`${BASE_URL}/${venta.id}`, { ...cuerpo, actualizado_el: venta.actualizadoEl })
        : await api.post(BASE_URL, { ...cuerpo, request_key: (claveNueva.current ??= newRequestKey()) });
      // From now on each price is the saved one, with the cost it was saved with; the lines of before are gone.
      claveNueva.current = null;
      setAntes(null);
      setVenta((v) => ({
        ...v,
        id: data.id,
        actualizadoEl: data.actualizado_el,
        lineas: v.lineas.map((l, i) => ({ ...l, lineaId: data.lineas[i].id })),
      }));
      setSinGuardar(false);
      setIntento(false);
      setMensaje({ tipo: 'ok', texto: `Se guardó el borrador N° ${data.id}.` });
      cargarLista();
    } catch (err) {
      setMensaje({ tipo: 'error', texto: mensajeError(err, 'No se pudo guardar. Probá de nuevo.') });
      if (err?.response?.status === 409) {
        cargarLista();
        calculo.reintentar();
      }
    } finally {
      setOcupado(false);
    }
  };

  return (
    <div className={styles.container}>
      <header className={styles.header}>
        <div className={styles.titulo}>
          <h1>Venta por fuera</h1>
          <p>Cargá una venta con su cliente, sus productos y sus precios.</p>
        </div>
        {/* While something is being saved or read, its answer belongs to the sale on screen: no other one is opened. */}
        <button
          type="button"
          className="btn-tesla secondary"
          disabled={ocupado}
          onClick={() => siSePuedePerder(() => mostrar(VACIA))}
        >
          <Plus size={16} aria-hidden="true" /> Nueva venta
        </button>
      </header>

      <p className={styles.pruebas}>
        <strong>PRUEBA · ARCA homologación.</strong> Las facturas que se hacen acá no tienen validez fiscal y no se descuenta
        stock. Las ventas de verdad se siguen cargando como hasta ahora.
      </p>

      {pendiente && (
        <div role="alertdialog" aria-label="Cambios sin guardar" className={styles.pendiente}>
          <span>Hay cambios sin guardar en esta venta.</span>
          <button type="button" className="btn-tesla outline-subtle-danger sm" disabled={ocupado} onClick={pendiente}>
            Descartar los cambios
          </button>
          <button type="button" className="btn-tesla ghost sm" onClick={() => setPendiente(null)}>
            Seguir con esta venta
          </button>
        </div>
      )}

      <div className={styles.columnas}>
        <section className={styles.tarjeta} aria-label="Datos de la venta">
          <h2>{venta.id ? `${venta.leida ? 'Venta' : 'Borrador'} N° ${venta.id}` : 'Venta nueva'}</h2>

          {/* What is typed while it is being saved would look saved. */}
          {venta.leida ? (
            <SaleSummary sale={venta.leida} />
          ) : (
            <fieldset disabled={ocupado} className={styles.campos}>
              <h3>Cliente</h3>
              <Cliente
                cliente={venta.cliente}
                puedeCrear={tienePermiso('clientes.crear')}
                onElegir={(cliente) => cambiar({ cliente })}
                onCrear={() => setCreando(true)}
              />

              <h3 id="venta-vendedor">Vendedor</h3>
              <select
                className={styles.vendedor}
                aria-labelledby="venta-vendedor"
                value={vendedor ?? ''}
                disabled={!vendedores.vendedor_editable}
                onChange={(e) => cambiar({ vendedor: e.target.value ? Number(e.target.value) : null })}
              >
                <option value="">Elegí el vendedor</option>
                {opcionesDeVendedor(vendedores, venta).map((v) => (
                  <option key={v.sm_id} value={v.sm_id}>
                    {v.nombre || `Vendedor ${v.sm_id}`}
                  </option>
                ))}
              </select>
              {errorVendedores && <NoSePudoLeer error={errorVendedores} onReintentar={cargarVendedores} />}

              <div className={styles.tituloProductos}>
                <h3>Productos</h3>
                <SegmentedControl
                  label="Cargar los precios"
                  options={VISTAS.filter((v) => v.value !== MARKUP || verMarkup)}
                  value={vista}
                  onChange={elegirVista}
                />
              </div>
              <BuscadorOpciones
                etiqueta="Producto"
                placeholder="Código o descripción"
                buscar={buscarProductos}
                opcion={opcionProducto}
                onElegir={(producto) => cambiar({ lineas: [...venta.lineas, nuevaLinea(producto)] })}
                vacio="No hay productos con ese código o descripción."
              />
              {venta.lineas.length === 0 ? (
                <p className={styles.nota}>Buscá un producto para agregarlo a la venta.</p>
              ) : (
                <ul className={styles.lineas}>
                  {venta.lineas.map((linea) => (
                    <LineaVenta
                      key={linea.clave}
                      linea={linea}
                      vista={vista}
                      verMarkup={verMarkup}
                      calculada={calculo.lineaDe(linea)}
                      mostrarProblema={intento}
                      onCambiar={(cambio) => cambiarLinea(linea.clave, cambio)}
                      onQuitar={() => cambiar({ lineas: venta.lineas.filter((l) => l.clave !== linea.clave) })}
                    />
                  ))}
                </ul>
              )}

              {venta.lineas.length > 0 && (
                <TotalesVenta
                  calculo={calculo.data}
                  alDia={calculo.alDia}
                  incompletas={venta.lineas.filter((l) => !cuerpoDeLinea(l) || !tienePrecio(l)).length}
                  verMarkup={verMarkup}
                  vista={vista}
                  puedeDeshacer={antes !== null && venta.lineas.some((l) => l.delPedido === vez.current)}
                  onAplicar={aplicarAlPedido}
                  onDeshacer={deshacer}
                />
              )}
              {calculo.error && <NoSePudoLeer error={calculo.error} onReintentar={calculo.reintentar} />}
            </fieldset>
          )}

          {mensaje && (
            <p role={mensaje.tipo === 'error' ? 'alert' : 'status'} className={styles[mensaje.tipo]}>
              {mensaje.texto}
            </p>
          )}
          {!venta.leida && (
            <div className={styles.acciones}>
              {venta.id && (
                <button
                  type="button"
                  className="btn-tesla outline-subtle-danger"
                  disabled={ocupado}
                  onClick={() => setAnulando({ error: null })}
                >
                  Anular la venta
                </button>
              )}
              <button type="button" className="btn-tesla primary" disabled={ocupado} onClick={guardar}>
                {ocupado ? 'Un momento…' : 'Guardar borrador'}
              </button>
            </div>
          )}
        </section>

        <div className={styles.lateral}>
          {venta.id && (
            <SaleInvoices
              key={venta.id}
              saleId={venta.id}
              version={venta.actualizadoEl}
              editable={!venta.leida}
              unsaved={sinGuardar}
              onChange={() => releer(venta.id)}
              onCancel={() => setAnulando({ error: null })}
            />
          )}
          {venta.id && (
            <SaleShipments
              key={`envio-${venta.id}`}
              saleId={venta.id}
              version={venta.actualizadoEl}
              cancelled={venta.leida?.estado === 'anulado'}
              unsaved={sinGuardar}
            />
          )}
          {venta.id && <DocumentMessages kind="sales_order" documentId={venta.id} version={venta.actualizadoEl} />}
          <section className={styles.tarjeta} aria-label="Ventas cargadas">
            <h2>Ventas cargadas</h2>
            <Cargadas
              cargadas={cargadas}
              abierta={venta.id}
              ocupado={ocupado}
              onAbrir={(p) => siSePuedePerder(() => (p.editable ? abrir(p) : abrirPorNumero(p.id)))}
              onReintentar={cargarLista}
            />
          </section>
        </div>
      </div>

      {anulando && (
        <CancelSaleDialog
          saleId={venta.id}
          sending={ocupado}
          error={anulando.error}
          onConfirm={anular}
          onClose={() => setAnulando(null)}
        />
      )}
      {creando && (
        <ClienteAltaModal
          isOpen
          onClose={() => setCreando(false)}
          onCreated={(c) => elegirPorNumero(c.cust_id)}
          onElegido={(c) => elegirPorNumero(c.cust_id)}
        />
      )}
    </div>
  );
}

/** The choices, plus the seller in use when it is not one of them (disabled since, or the user's own). */
function opcionesDeVendedor({ vendedores, vendedor }, venta) {
  const enUso = venta.vendedor ?? vendedor?.sm_id;
  if (!enUso || vendedores.some((v) => v.sm_id === enUso)) return vendedores;
  return [{ sm_id: enUso, nombre: vendedor?.sm_id === enUso ? vendedor.nombre : venta.nombreVendedor }, ...vendedores];
}
