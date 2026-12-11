import { useState, useEffect, useId } from 'react';
import { createPortal } from 'react-dom';
import api from '../services/api';
import { factorCostoD } from '../utils/ventasFueraOperaciones';
import styles from './TabRentabilidad.module.css';

// 'YYYY-MM-DD' -> 'DD/MM/YYYY' as that calendar day. `new Date('YYYY-MM-DD')` parses as UTC midnight, which
// Argentina (UTC-3) shows as the previous day; datetimes keep the locale formatting.
const fechaCorta = (valor) => {
  if (!valor) return '-';
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(valor);
  return m ? `${m[3]}/${m[2]}/${m[1]}` : new Date(valor).toLocaleDateString('es-AR');
};

export default function ModalEditarCosto({
  mostrar,
  onClose,
  onSave,
  operacion, // La operación a editar
  // Optional async save (Operaciones por Fuera): gets the unit cost to store (typed x (1 + the optional %)) and
  // replaces the old PUT. There the % starts at 0, not at VARIOS (owner L4), and the list adds Costo D on top.
  guardarCosto: guardarCostoExterno,
}) {
  const porFuera = Boolean(guardarCostoExterno);
  const idCosto = useId();
  const idMarkup = useId();
  const idMoneda = useId();
  const idTipoCambio = useId();
  const idTitulo = useId();
  const [costoUnitario, setCostoUnitario] = useState('');
  const [monedaCosto, setMonedaCosto] = useState('ARS'); // ARS o USD
  const [guardando, setGuardando] = useState(false);

  // Tipo de cambio
  const [tipoCambio, setTipoCambio] = useState('');
  const [tipoCambioOriginal, setTipoCambioOriginal] = useState(null);
  // How the prefilled FX was found (invoice date, previous day, none, failed) and the current rate legend.
  const [avisoTipoCambio, setAvisoTipoCambio] = useState(null);
  const [tipoCambioActual, setTipoCambioActual] = useState(null);

  // Markup de costo (VARIOS) - carga desde configuración
  const [markupCosto, setMarkupCosto] = useState('6.5');
  const [markupCostoOriginal, setMarkupCostoOriginal] = useState(6.5);

  // Búsqueda de productos en ERP
  const [busquedaProducto, setBusquedaProducto] = useState('');
  const [productosEncontrados, setProductosEncontrados] = useState([]);
  const [buscandoProductos, setBuscandoProductos] = useState(false);

  // Múltiples productos seleccionados
  const [productosSeleccionados, setProductosSeleccionados] = useState([]);

  // Validation or save error, shown inside the modal.
  const [error, setError] = useState(null);

  useEffect(() => {
    if (mostrar && operacion) {
      setError(null);
      // Si la operación ya tiene costo, pre-cargar
      if (operacion.costo_unitario && operacion.costo_unitario > 0) {
        setCostoUnitario(operacion.costo_unitario.toString());
      } else {
        setCostoUnitario('');
      }
      setMonedaCosto('ARS');
      setProductosSeleccionados([]);
      setProductosEncontrados([]);
      setBusquedaProducto('');
      setTipoCambio('');
      setTipoCambioOriginal(null);
      setAvisoTipoCambio(null);
      setTipoCambioActual(null);

      // FX of the invoice date (prefill, still editable) and the current one (legend only)
      if (operacion.fecha) {
        cargarTipoCambioFecha(operacion.fecha);
      }
      cargarTipoCambioActual();

      if (porFuera) {
        // Owner L4: optional % until management decides how the cost is overridden.
        setMarkupCosto('0');
        setMarkupCostoOriginal(0);
      } else {
        // Cargar markup de costo (VARIOS) desde configuración
        cargarMarkupCosto();
      }
    }
    // cargarMarkupCosto / cargarTipoCambioFecha se recrean cada render: recargar solo al abrir u otra operación
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [mostrar, operacion, porFuera]);

  const cargarMarkupCosto = async () => {
    try {
      const response = await api.get('/pricing-constants/actual');
      if (response.data.varios_porcentaje !== undefined) {
        setMarkupCosto(response.data.varios_porcentaje.toString());
        setMarkupCostoOriginal(response.data.varios_porcentaje);
      }
    } catch (error) {
      console.error('Error cargando markup de costo:', error);
      // Mantener default 6.5%
      setMarkupCosto('6.5');
      setMarkupCostoOriginal(6.5);
    }
  };

  // Same source as pricing and costo SI: `tipo_cambio` USD venta (BNA billete) of that date, else the closest
  // previous day. No rate never becomes 0/1 nor the current rate: the field stays empty and the user types it.
  const cargarTipoCambioFecha = async (fecha) => {
    const fechaStr = fecha.split('T')[0];
    try {
      const { data } = await api.get(`/tipo-cambio/fecha/${fechaStr}`);
      if (!data?.venta || data.venta <= 0) {
        setAvisoTipoCambio({
          tipo: 'falta',
          texto: `No hay TC cargado para el ${fechaCorta(fechaStr)} ni días anteriores: ingresalo a mano`,
        });
        return;
      }
      setTipoCambio(data.venta.toString());
      setTipoCambioOriginal(data.venta);
      setAvisoTipoCambio(
        data.fecha === fechaStr
          ? { tipo: 'ok', texto: `TC BNA venta del ${fechaCorta(fechaStr)} (fecha de la factura)` }
          : {
              tipo: 'anterior',
              texto: `No hay TC BNA del ${fechaCorta(fechaStr)}: se usa el del ${fechaCorta(data.fecha)} (día anterior más cercano)`,
            },
      );
    } catch (error) {
      console.error('Error cargando tipo de cambio:', error);
      setAvisoTipoCambio({ tipo: 'falta', texto: `No se pudo traer el TC del ${fechaCorta(fechaStr)}: ingresalo a mano` });
    }
  };

  const cargarTipoCambioActual = async () => {
    try {
      const { data } = await api.get('/tipo-cambio/actual');
      if (data?.venta > 0) setTipoCambioActual({ venta: data.venta, fecha: data.fecha });
    } catch (error) {
      // The legend is a help: without it the FX of the invoice date still works.
      console.error('Error cargando TC actual:', error);
    }
  };

  const buscarProductos = async () => {
    if (busquedaProducto.length < 2) return;
    setBuscandoProductos(true);
    try {
      const response = await api.get('/buscar-productos-erp', {
        params: { q: busquedaProducto }
      });
      setProductosEncontrados(response.data);
    } catch (error) {
      console.error('Error buscando productos:', error);
    } finally {
      setBuscandoProductos(false);
    }
  };

  const agregarProducto = (producto) => {
    // Verificar si ya está agregado
    if (productosSeleccionados.find(p => p.item_id === producto.item_id)) {
      return;
    }

    const nuevoProducto = {
      ...producto,
      cantidad: 1 // Cantidad por defecto
    };

    const nuevosProductos = [...productosSeleccionados, nuevoProducto];
    setProductosSeleccionados(nuevosProductos);

    // Recalcular costo total
    recalcularCostoTotal(nuevosProductos);

    setProductosEncontrados([]);
    setBusquedaProducto('');
  };

  const quitarProducto = (itemId) => {
    const nuevosProductos = productosSeleccionados.filter(p => p.item_id !== itemId);
    setProductosSeleccionados(nuevosProductos);
    recalcularCostoTotal(nuevosProductos);
  };

  const cambiarCantidadProducto = (itemId, nuevaCantidad) => {
    const cantidad = parseInt(nuevaCantidad) || 1;
    const nuevosProductos = productosSeleccionados.map(p =>
      p.item_id === itemId ? { ...p, cantidad } : p
    );
    setProductosSeleccionados(nuevosProductos);
    recalcularCostoTotal(nuevosProductos);
  };

  const recalcularCostoTotal = (productos) => {
    if (productos.length === 0) {
      setCostoUnitario('');
      setMonedaCosto('ARS');
      return;
    }

    const tc = parseFloat(tipoCambio) || 1;
    let costoTotalARS = 0;

    for (const p of productos) {
      if (p.costo_unitario && p.costo_unitario > 0) {
        const costoProducto = p.costo_unitario * p.cantidad;
        if (p.moneda_costo === 'USD') {
          costoTotalARS += costoProducto * tc;
        } else {
          costoTotalARS += costoProducto;
        }
      }
    }

    // Siempre mostrar en ARS si hay mezcla o conversión
    setCostoUnitario(costoTotalARS.toFixed(2));
    setMonedaCosto('ARS');
  };

  // Recalcular cuando cambia el TC
  useEffect(() => {
    if (productosSeleccionados.length > 0) {
      recalcularCostoTotal(productosSeleccionados);
    }
    // recalcularCostoTotal se recrea cada render — recalcular solo cuando cambia el TC
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [tipoCambio]);

  // Calcular costo en ARS para guardar
  const getCostoEnARS = () => {
    if (!costoUnitario || parseFloat(costoUnitario) <= 0) return 0;
    const costo = parseFloat(costoUnitario);
    const tc = parseFloat(tipoCambio) || 0;
    if (monedaCosto === 'USD') {
      // Without a FX a USD cost has no peso value yet: never show or save it as if it were pesos.
      return tc > 0 ? costo * tc : 0;
    }
    return costo;
  };

  const guardarCosto = async () => {
    if (monedaCosto === 'USD' && (!tipoCambio || parseFloat(tipoCambio) <= 0)) {
      setError('Debe ingresar un tipo de cambio válido para convertir USD a ARS');
      return;
    }

    const costoARS = getCostoEnARS();
    if (costoARS <= 0) {
      setError('Debe ingresar un costo válido mayor a 0');
      return;
    }

    // Aplicar markup de costo (VARIOS)
    const markup = parseFloat(markupCosto) || 0;
    const costoConMarkup = costoARS * (1 + markup / 100);

    setError(null);
    setGuardando(true);
    try {
      if (guardarCostoExterno) {
        await guardarCostoExterno(costoConMarkup);
      } else {
        await api.put(`/ventas-fuera-ml/metricas/${operacion.metrica_id}/costo`, {
          costo_unitario: costoConMarkup
        });
      }

      if (onSave) onSave();
      onClose();
    } catch (error) {
      console.error('Error guardando costo:', error);
      setError('Error al guardar el costo');
    } finally {
      setGuardando(false);
    }
  };

  const formatMoney = (valor, moneda = 'ARS') => {
    if (valor === null || valor === undefined) return '$0';
    const prefix = moneda === 'USD' ? 'U$S ' : '$ ';
    return prefix + new Intl.NumberFormat('es-AR', {
      minimumFractionDigits: 0,
      maximumFractionDigits: 0
    }).format(valor);
  };

  const formatMoney2 = (valor) =>
    '$ ' + new Intl.NumberFormat('es-AR', { minimumFractionDigits: 2, maximumFractionDigits: 2 }).format(valor);

  if (!mostrar || !operacion) return null;

  const cantidad = operacion.cantidad || 1;
  const costoUnitarioARS = getCostoEnARS();
  // Aplicar markup de costo (VARIOS) al preview
  const markupCostoVal = parseFloat(markupCosto) || 0;
  const costoConMarkup = costoUnitarioARS * (1 + markupCostoVal / 100);
  // Operaciones por Fuera: the list adds Costo D on top of the saved cost, so the preview's profit does too.
  // A TN shipping line (`sin_costo_d`) is the carrier's charge: taken as is, never × Costo D.
  const conCostoD = porFuera && !operacion.sin_costo_d;
  // Costo D of the document's date (dated admin constant, sent by the list). Without it the Costo D is unknown: no
  // preview of Costo D, profit or markup (`sinFactorD`), never a guessed factor.
  const factorD = factorCostoD(operacion);
  const sinFactorD = conCostoD && factorD === null;
  const costoTotal = costoConMarkup * (conCostoD ? factorD ?? 1 : 1) * cantidad;
  const montoTotal = operacion.precio_final_sin_iva || 0;
  const gananciaPreview = montoTotal - costoTotal;
  const markupPreview = costoTotal > 0 ? ((montoTotal / costoTotal) - 1) * 100 : null;

  // Portaled to <body> above the page's side panel and the top bar (both stack over z-index 1000). The body
  // scrolls and the footer with Guardar / Cancelar stays visible, so the form fits short screens (1440x900).
  return createPortal(
    <div className={`${styles.modalOverlay} ${styles.costoOverlay}`}>
      <div
        className={`${styles.modal} ${styles.costoModal}`}
        role="dialog"
        aria-modal="true"
        aria-labelledby={idTitulo}
        onClick={e => e.stopPropagation()}
      >
        <h3 id={idTitulo} className={styles.costoTitulo}>Editar Costo de Operacion</h3>

        {error && (
          <div className={styles.error} role="alert">{error}</div>
        )}

        <div className={styles.costoCuerpo} data-testid="costo-cuerpo">
          {/* Info de la operación */}
          <div className={styles.offsetForm} style={{ marginBottom: '1rem' }}>
            <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: '0.5rem', fontSize: '0.9rem' }}>
              <div><strong>Codigo:</strong> {operacion.codigo_item || '-'}</div>
              <div><strong>Fecha:</strong> {fechaCorta(operacion.fecha)}</div>
              <div style={{ gridColumn: '1 / -1' }}><strong>Descripcion:</strong> {operacion.descripcion || '-'}</div>
              <div><strong>Cantidad:</strong> {cantidad}</div>
              <div><strong>Precio Unit:</strong> {formatMoney(operacion.precio_unitario_sin_iva)}</div>
              <div><strong>Total s/IVA:</strong> {formatMoney(montoTotal)}</div>
              <div><strong>Costo Actual:</strong> {operacion.costo_pesos_sin_iva > 0 ? formatMoney(operacion.costo_pesos_sin_iva) : <span style={{ color: '#ef4444' }}>Sin costo</span>}</div>
            </div>
          </div>

          {/* Buscar producto para traer costo */}
          <div className={styles.offsetForm}>
            <h4>Buscar productos para componer costo</h4>
            <p style={{ fontSize: '0.85rem', color: 'var(--text-secondary)', marginBottom: '0.5rem' }}>
              Busca uno o mas productos para sumar sus costos (productos compuestos)
            </p>

            <div className={styles.productoBusqueda}>
              <input
                type="text"
                placeholder="Buscar producto por codigo o descripcion..."
                value={busquedaProducto}
                onChange={(e) => setBusquedaProducto(e.target.value)}
                onKeyDown={(e) => e.key === 'Enter' && buscarProductos()}
              />
              <button
                onClick={buscarProductos}
                disabled={busquedaProducto.length < 2 || buscandoProductos}
                className={styles.btnBuscar}
              >
                {buscandoProductos ? '...' : 'Buscar'}
              </button>
            </div>

            {productosEncontrados.length > 0 && (
              <div className={styles.productosResultados}>
                {productosEncontrados.map(producto => (
                  <div
                    key={producto.item_id}
                    className={styles.productoItem}
                    onClick={() => agregarProducto(producto)}
                    style={{ cursor: 'pointer' }}
                  >
                    <div className={styles.productoInfo}>
                      <span className={styles.productoCodigo}>{producto.codigo}</span>
                      <span className={styles.productoNombre}>{producto.descripcion}</span>
                      <span className={styles.productoMarca}>
                        {producto.costo_unitario > 0
                          ? `Costo: ${producto.moneda_costo === 'USD' ? 'U$S' : '$'} ${producto.costo_unitario?.toFixed(2)}`
                          : 'Sin costo'}
                      </span>
                    </div>
                    <span style={{ color: '#3b82f6', fontSize: '1.2rem', marginLeft: '0.5rem' }}>+</span>
                  </div>
                ))}
              </div>
            )}

            {/* Lista de productos seleccionados */}
            {productosSeleccionados.length > 0 && (
              <div style={{
                marginTop: '0.75rem',
                border: '1px solid var(--border-color)',
                borderRadius: '6px',
                overflow: 'hidden'
              }}>
                <div style={{
                  background: 'var(--bg-tertiary)',
                  padding: '0.5rem 0.75rem',
                  fontWeight: 600,
                  fontSize: '0.85rem',
                  borderBottom: '1px solid var(--border-color)'
                }}>
                  Productos seleccionados ({productosSeleccionados.length})
                </div>
                {productosSeleccionados.map(producto => {
                  const tc = parseFloat(tipoCambio) || 1;
                  const costoEnARS = producto.moneda_costo === 'USD'
                    ? (producto.costo_unitario || 0) * tc
                    : (producto.costo_unitario || 0);
                  const subtotal = costoEnARS * producto.cantidad;

                  return (
                    <div
                      key={producto.item_id}
                      style={{
                        display: 'flex',
                        alignItems: 'center',
                        padding: '0.5rem 0.75rem',
                        borderBottom: '1px solid var(--border-color)',
                        gap: '0.5rem',
                        fontSize: '0.85rem'
                      }}
                    >
                      <div style={{ flex: 1, minWidth: 0 }}>
                        <div style={{ fontWeight: 500, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                          {producto.codigo}
                        </div>
                        <div style={{ fontSize: '0.8rem', color: 'var(--text-secondary)', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                          {producto.descripcion?.substring(0, 50)}
                        </div>
                      </div>
                      <div style={{ display: 'flex', alignItems: 'center', gap: '0.25rem' }}>
                        <span style={{ fontSize: '0.75rem', color: 'var(--text-secondary)' }}>Cant:</span>
                        <input
                          type="number"
                          min="1"
                          value={producto.cantidad}
                          onChange={(e) => cambiarCantidadProducto(producto.item_id, e.target.value)}
                          style={{
                            width: '50px',
                            padding: '0.25rem',
                            textAlign: 'center',
                            border: '1px solid var(--border-color)',
                            borderRadius: '4px'
                          }}
                        />
                      </div>
                      <div style={{ minWidth: '80px', textAlign: 'right' }}>
                        <div style={{ fontSize: '0.75rem', color: 'var(--text-secondary)' }}>
                          {producto.moneda_costo === 'USD' ? `U$S ${producto.costo_unitario?.toFixed(2)}` : `$ ${producto.costo_unitario?.toFixed(0)}`}
                        </div>
                        <div style={{ fontWeight: 500, color: '#059669' }}>
                          {formatMoney(subtotal)}
                        </div>
                      </div>
                      <button
                        onClick={() => quitarProducto(producto.item_id)}
                        style={{
                          background: '#fee2e2',
                          border: 'none',
                          borderRadius: '4px',
                          padding: '0.25rem 0.5rem',
                          cursor: 'pointer',
                          color: '#dc2626',
                          fontSize: '0.8rem'
                        }}
                        title="Quitar producto"
                      >
                        X
                      </button>
                    </div>
                  );
                })}
              </div>
            )}

            {/* Input de costo manual con selector de moneda */}
            <div className={styles.formRow} style={{ marginTop: '1rem' }}>
              <div style={{ flex: 2 }}>
                <label htmlFor={idCosto}>Costo Unitario Total:</label>
                <input
                  id={idCosto}
                  type="number"
                  step="0.01"
                  min="0"
                  placeholder={monedaCosto === 'USD' ? 'Ej: 150' : 'Ej: 150000'}
                  value={costoUnitario}
                  onChange={e => setCostoUnitario(e.target.value)}
                  style={{ fontSize: '1.1rem', padding: '0.5rem' }}
                />
              </div>
              <div style={{ flex: 1 }}>
                <label htmlFor={idMoneda}>Moneda:</label>
                <select
                  id={idMoneda}
                  value={monedaCosto}
                  onChange={e => setMonedaCosto(e.target.value)}
                  style={{ fontSize: '1.1rem', padding: '0.5rem', width: '100%' }}
                  disabled={productosSeleccionados.length > 0}
                >
                  <option value="ARS">ARS ($)</option>
                  <option value="USD">USD (U$S)</option>
                </select>
              </div>
            </div>

            {/* Tipo de cambio editable - mostrar siempre si hay productos USD o si moneda es USD */}
            {(monedaCosto === 'USD' || productosSeleccionados.some(p => p.moneda_costo === 'USD')) && (
              <div className={styles.formRow} style={{ marginTop: '0.75rem' }}>
                <div style={{ flex: 1 }}>
                  <label htmlFor={idTipoCambio}>Tipo de Cambio (USD/ARS):</label>
                  <input
                    id={idTipoCambio}
                    type="number"
                    step="0.01"
                    min="0"
                    placeholder="Ej: 1050"
                    value={tipoCambio}
                    onChange={e => setTipoCambio(e.target.value)}
                    style={{ fontSize: '1.1rem', padding: '0.5rem' }}
                  />
                  {avisoTipoCambio && (
                    <p
                      data-testid="tc-aviso"
                      className={avisoTipoCambio.tipo === 'ok' ? styles.tcAyuda : styles.tcAviso}
                      role={avisoTipoCambio.tipo === 'ok' ? undefined : 'status'}
                    >
                      {avisoTipoCambio.texto}
                    </p>
                  )}
                  {tipoCambioActual && (
                    <p data-testid="tc-actual" className={styles.tcAyuda}>
                      TC actual (BNA venta, {fechaCorta(tipoCambioActual.fecha)}): {formatMoney2(tipoCambioActual.venta)}
                    </p>
                  )}
                  <p className={styles.tcAyuda}>
                    Se completa con el TC de la fecha de la factura; podés cambiarlo antes de guardar.
                  </p>
                </div>
                {tipoCambioOriginal && tipoCambio !== tipoCambioOriginal.toString() && (
                  <div style={{ flex: 0, alignSelf: 'flex-end', marginBottom: '0.25rem' }}>
                    <button
                      type="button"
                      onClick={() => setTipoCambio(tipoCambioOriginal.toString())}
                      style={{
                        padding: '0.5rem 0.75rem',
                        fontSize: '0.8rem',
                        background: 'var(--bg-tertiary)',
                        border: '1px solid var(--border-color)',
                        borderRadius: '4px',
                        cursor: 'pointer',
                        color: 'var(--text-secondary)'
                      }}
                      title="Restaurar TC original"
                    >
                      Restaurar
                    </button>
                  </div>
                )}
              </div>
            )}

            {/* Mostrar conversión si es USD */}
            {monedaCosto === 'USD' && costoUnitario && parseFloat(costoUnitario) > 0 && tipoCambio && parseFloat(tipoCambio) > 0 && (
              <p style={{ fontSize: '0.85rem', color: '#3b82f6', marginTop: '0.5rem', fontWeight: 500 }}>
                U$S {parseFloat(costoUnitario).toFixed(2)} x ${parseFloat(tipoCambio).toFixed(2)} = {formatMoney(costoUnitarioARS)}
              </p>
            )}

            {/* Markup de costo (VARIOS) */}
            <div className={styles.formRow} style={{ marginTop: '0.75rem' }}>
              <div style={{ flex: 1 }}>
                <label htmlFor={idMarkup}>
                  Markup Costo (%):
                  <span style={{ fontWeight: 'normal', marginLeft: '0.5rem', fontSize: '0.8rem', color: 'var(--text-secondary)' }}>
                    {sinFactorD
                      ? '(opcional hasta la decisión de gerencia; el Costo D se suma en el listado)'
                      : conCostoD
                      ? `(opcional hasta la decisión de gerencia; Costo D x ${factorD.toLocaleString('es-AR', { maximumFractionDigits: 4 })} (% con fecha del panel de admin) se suma en el listado)`
                      : porFuera
                        ? '(opcional hasta la decisión de gerencia; es un envío: va sin Costo D)'
                        : `(VARIOS - default ${markupCostoOriginal}%)`}
                  </span>
                </label>
                <input
                  id={idMarkup}
                  type="number"
                  step="0.1"
                  min="0"
                  placeholder="Ej: 6.5"
                  value={markupCosto}
                  onChange={e => setMarkupCosto(e.target.value)}
                  style={{ fontSize: '1.1rem', padding: '0.5rem' }}
                />
              </div>
              {!porFuera && Boolean(markupCostoOriginal) && markupCosto !== markupCostoOriginal.toString() && (
                <div style={{ flex: 0, alignSelf: 'flex-end', marginBottom: '0.25rem' }}>
                  <button
                    type="button"
                    onClick={() => setMarkupCosto(markupCostoOriginal.toString())}
                    style={{
                      padding: '0.5rem 0.75rem',
                      fontSize: '0.8rem',
                      background: 'var(--bg-tertiary)',
                      border: '1px solid var(--border-color)',
                      borderRadius: '4px',
                      cursor: 'pointer',
                      color: 'var(--text-secondary)'
                    }}
                    title="Restaurar markup original"
                  >
                    Restaurar
                  </button>
                </div>
              )}
            </div>

            {porFuera && costoUnitarioARS > 0 && (
              <p data-testid="costo-guardado-preview" style={{ fontSize: '0.85rem', color: '#8b5cf6', marginTop: '0.5rem', fontWeight: 500 }}>
                Se guarda {formatMoney2(costoConMarkup)}
                {conCostoD && !sinFactorD && ` · Costo D ${formatMoney2(costoConMarkup * factorD)}`}
              </p>
            )}
            {sinFactorD && (
              <p className={styles.error} role="alert">
                Costo D no disponible: falta el % de la fecha del comprobante. El costo se guarda igual; el listado le
                suma el Costo D.
              </p>
            )}

            {/* Mostrar cálculo del markup */}
            {!porFuera && costoUnitarioARS > 0 && markupCostoVal > 0 && (
              <p style={{ fontSize: '0.85rem', color: '#8b5cf6', marginTop: '0.5rem', fontWeight: 500 }}>
                {formatMoney(costoUnitarioARS)} + {markupCostoVal}% = {formatMoney(costoConMarkup)}
              </p>
            )}

            {/* Preview de cálculos */}
            {!sinFactorD && costoUnitario && parseFloat(costoUnitario) > 0 && (monedaCosto === 'ARS' || (monedaCosto === 'USD' && tipoCambio && parseFloat(tipoCambio) > 0)) && (
              <div style={{
                marginTop: '1rem',
                padding: '1rem',
                background: gananciaPreview >= 0 ? '#d1fae5' : '#fee2e2',
                borderRadius: '8px',
                border: gananciaPreview >= 0 ? '1px solid #10b981' : '1px solid #ef4444'
              }}>
                <h4 style={{ margin: '0 0 0.5rem 0', color: '#1f2937' }}>Vista previa (se guarda con markup {markupCostoVal}%):</h4>
                <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: '0.5rem', fontSize: '0.9rem', color: '#374151' }}>
                  <div><strong>Costo Base:</strong> {formatMoney(costoUnitarioARS)}</div>
                  <div><strong>Costo c/Markup:</strong> {formatMoney(costoConMarkup)}</div>
                  <div><strong>{conCostoD ? 'Costo D Total:' : 'Costo Total:'}</strong> {formatMoney(costoTotal)}</div>
                  <div>
                    <strong>Ganancia:</strong>{' '}
                    <span style={{ color: gananciaPreview >= 0 ? '#059669' : '#dc2626', fontWeight: 'bold' }}>
                      {formatMoney(gananciaPreview)}
                    </span>
                  </div>
                  <div style={{ gridColumn: '1 / -1' }}>
                    <strong>Markup Final:</strong>{' '}
                    <span style={{ color: markupPreview !== null && markupPreview >= 0 ? '#059669' : '#dc2626', fontWeight: 'bold' }}>
                      {markupPreview !== null ? `${markupPreview.toFixed(1)}%` : '-'}
                    </span>
                  </div>
                </div>
              </div>
            )}

          </div>
        </div>

        <div className={styles.costoPie} data-testid="costo-pie">
          <button
            onClick={guardarCosto}
            disabled={guardando || !costoUnitario || parseFloat(costoUnitario) <= 0 || (monedaCosto === 'USD' && (!tipoCambio || parseFloat(tipoCambio) <= 0))}
            className={styles.btnGuardar}
          >
            {guardando ? 'Guardando...' : 'Guardar Costo'}
          </button>
          <button onClick={onClose} className={styles.btnCancelar}>
            Cancelar
          </button>
        </div>
      </div>
    </div>,
    document.body,
  );
}
