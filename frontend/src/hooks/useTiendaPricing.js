import { useEffect, useState } from 'react';
import api from '../services/api';
import { costoSiArs, markupGremioDesdePrecio, precioGremioDesdeMarkup } from '../utils/tiendaGremio';
import { errorText } from '../components/pricing/priceWrites';

/**
 * Custom hook para manejar TODA la lógica de edición de precios en la vista Tienda.
 * Incluye: web transferencia, cuotas, precio gremio, colores, rebate, out-of-cards.
 *
 * @param {Object} params
 * @param {Function} params.setProductos - Setter del array de productos (viene de useTiendaData)
 * @param {Array} params.productos - Array actual de productos (para búsquedas por item_id)
 * @param {Function} params.cargarProductos - Recarga productos desde el servidor
 * @param {Function} params.cargarStats - Recarga estadísticas
 * @param {Function} params.showToast - Función de notificación
 */
export function useTiendaPricing({
  setProductos,
  productos,
  cargarProductos,
  cargarStats,
  showToast,
}) {

  // === ESTADOS DE EDICIÓN ===
  const [editandoPrecio, setEditandoPrecio] = useState(null);
  const [, setPrecioTemp] = useState('');
  const [editandoRebate, setEditandoRebate] = useState(null);
  const [, setRebateTemp] = useState({ participa: false, porcentaje: 3.8 });
  const [editandoWebTransf, setEditandoWebTransf] = useState(null);
  const [webTransfTemp, setWebTransfTemp] = useState({ participa: false, porcentaje: 6.0, preservar: false, sigue: true });
  const [editandoCuota, setEditandoCuota] = useState(null);
  const [cuotaTemp, setCuotaTemp] = useState('');
  const [editandoPrecioGremio, setEditandoPrecioGremio] = useState(null);
  const [modoEdicionGremio, setModoEdicionGremio] = useState('precio');
  const [precioGremioTemp, setPrecioGremioTemp] = useState({ sin_iva: '', con_iva: '', markup: '' });
  const [editandoMarkupSugerido, setEditandoMarkupSugerido] = useState(null);
  const [markupSugeridoTemp, setMarkupSugeridoTemp] = useState('');

  // Costo D % of the current pricing constants (Tienda prices use it where they used varios, owner 21/12), as the
  // backend builds the Gremio price; null until (or unless) read.
  const [costoDPorcentaje, setCostoDPorcentaje] = useState(null);

  useEffect(() => {
    let vigente = true;
    api
      .get('/pricing-constants/actual')
      .then(({ data }) => {
        if (vigente && data?.costo_d_porcentaje != null) setCostoDPorcentaje(Number(data.costo_d_porcentaje));
      })
      .catch((err) => {
        console.error('Error loading pricing constants:', err);
      });
    return () => {
      vigente = false;
    };
  }, []);

  // === WEB TRANSFERENCIA ===

  const iniciarEdicionWebTransf = (producto) => {
    setEditandoWebTransf(producto.item_id);
    setWebTransfTemp({
      participa: producto.participa_web_transferencia || false,
      porcentaje: producto.porcentaje_markup_web || 6.0,
      preservar: producto.preservar_porcentaje_web || false,
      sigue: producto.web_transf_sigue_clasica !== false
    });
  };

  const guardarWebTransf = async (itemId) => {
    try {
      // Normalizar: reemplazar coma por punto
      const porcentajeNumerico = parseFloat(webTransfTemp.porcentaje.toString().replace(',', '.')) || 0;

      const response = await api.patch(
        `/productos/${itemId}/web-transferencia`,
        null,
        {
          params: {
            participa: webTransfTemp.participa,
            porcentaje_markup: porcentajeNumerico,
            preservar_porcentaje: webTransfTemp.preservar,
            sigue_clasica: webTransfTemp.sigue
          }
        }
      );

      setProductos(prods => prods.map(p =>
        p.item_id === itemId
          ? {
              ...p,
              participa_web_transferencia: webTransfTemp.participa,
              porcentaje_markup_web: porcentajeNumerico,
              preservar_porcentaje_web: webTransfTemp.preservar,
              web_transf_sigue_clasica: response.data.web_transf_sigue_clasica,
              precio_web_transferencia: response.data.precio_web_transferencia,
              markup_web_real: response.data.markup_web_real
            }
          : p
      ));

      setEditandoWebTransf(null);
    } catch {
      showToast('Error al guardar web transferencia', 'error');
    }
  };

  // === COLORES ===

  const cambiarColorProducto = async (itemId, color) => {
    try {
      await api.patch(
        `/productos/${itemId}/color-tienda`,
        { color }
      );

      setProductos(prods => prods.map(p =>
        p.item_id === itemId
          ? { ...p, color_marcado_tienda: color }
          : p
      ));

      cargarStats();
    } catch {
      showToast('Error al cambiar el color', 'error');
    }
  };

  const cambiarColorRapido = async (itemId, color) => {
    try {
      await api.patch(
        `/productos/${itemId}/color-tienda`,
        { color }
      );

      setProductos(prods => prods.map(p =>
        p.item_id === itemId
          ? { ...p, color_marcado_tienda: color }
          : p
      ));

      cargarStats();
    } catch {
      showToast('Error cambiando color', 'error');
    }
  };

  // === CUOTAS ===

  const iniciarEdicionCuota = (producto, tipo) => {
    setEditandoCuota({ item_id: producto.item_id, tipo });
    const campoPrecio = `precio_${tipo}_cuotas`;
    setCuotaTemp(producto[campoPrecio] || '');
  };

  const guardarCuota = async (itemId, tipo) => {
    try {
      const precioNormalizado = parseFloat(cuotaTemp.toString().replace(',', '.'));

      const response = await api.post(
        `/precios/set-cuota`,
        null,
        {
          params: {
            item_id: itemId,
            tipo_cuota: tipo,
            precio: precioNormalizado
          }
        }
      );

      const campoPrecio = `precio_${tipo}_cuotas`;
      const campoMarkup = `markup_${tipo}_cuotas`;

      setProductos(prods => prods.map(p =>
        p.item_id === itemId
          ? {
              ...p,
              [campoPrecio]: precioNormalizado,
              [campoMarkup]: response.data[campoMarkup]
            }
          : p
      ));

      setEditandoCuota(null);
      cargarStats();
    } catch (error) {
      showToast(errorText(error, 'Error al guardar precio de cuota'), 'error');
    }
  };

  // === PRECIO GREMIO ===

  // Over costo SI in pesos (owner L20); null without it: no price, never one over 0 or the list cost.
  const calcularPrecioDesdeMarkup = (producto, markupPorcentaje) =>
    precioGremioDesdeMarkup(
      costoSiArs(producto),
      parseFloat(String(markupPorcentaje).replace(',', '.')),
      producto.iva,
      costoDPorcentaje,
    );

  const calcularMarkupDesdePrecios = (costoArs, precioSinIva) =>
    costoArs > 0 ? markupGremioDesdePrecio(costoArs, precioSinIva, costoDPorcentaje) : null;

  const iniciarEdicionPrecioGremio = (producto, event) => {
    if (event?.ctrlKey || event?.metaKey) {
      // MODO MARKUP
      setModoEdicionGremio('markup');
      setEditandoPrecioGremio(producto.item_id);
      setPrecioGremioTemp({
        sin_iva: '',
        con_iva: '',
        markup: producto.markup_gremio?.toFixed(1) || ''
      });
    } else {
      // MODO PRECIO (normal)
      setModoEdicionGremio('precio');
      setEditandoPrecioGremio(producto.item_id);
      setPrecioGremioTemp({
        sin_iva: producto.precio_gremio_sin_iva || '',
        con_iva: producto.precio_gremio_con_iva || '',
        markup: ''
      });
    }
  };

  const guardarPrecioGremio = async (itemId) => {
    try {
      const producto = productos.find(p => p.item_id === itemId);

      let precioSinIva, precioConIva;

      if (modoEdicionGremio === 'precio') {
        precioSinIva = parseFloat(precioGremioTemp.sin_iva.toString().replace(',', '.'));
        precioConIva = parseFloat(precioGremioTemp.con_iva.toString().replace(',', '.'));

        if (isNaN(precioSinIva) && isNaN(precioConIva)) {
          showToast('⚠️ Ingresá al menos un precio válido', 'error');
          return;
        }

        if (isNaN(precioSinIva)) {
          const iva_decimal = (producto.iva || 21) / 100;
          precioSinIva = precioConIva / (1 + iva_decimal);
        }
        if (isNaN(precioConIva)) {
          const iva_decimal = (producto.iva || 21) / 100;
          precioConIva = precioSinIva * (1 + iva_decimal);
        }

      } else {
        const markup = parseFloat(precioGremioTemp.markup.toString().replace(',', '.'));

        if (isNaN(markup)) {
          showToast('⚠️ Ingresá un markup válido', 'error');
          return;
        }

        const precios = calcularPrecioDesdeMarkup(producto, markup);
        if (!precios) {
          showToast(
            costoDPorcentaje == null
              ? 'No se pudieron leer las constantes de pricing: cargá el precio, no el markup'
              : 'Sin costo SI en pesos: cargá el precio, no el markup',
            'error',
          );
          return;
        }
        precioSinIva = precios.sin_iva;
        precioConIva = precios.con_iva;
      }

      if (precioSinIva < 0 || precioConIva < 0) {
        showToast('⚠️ Los precios no pueden ser negativos', 'error');
        return;
      }

      await api.patch(
        `/productos/${itemId}/precio-gremio-override?precio_sin_iva=${precioSinIva}&precio_con_iva=${precioConIva}`,
        null
      );

      // The markup shown is over costo SI (S13, D1), as the listing computes it; null without it.
      const markupCalculado = markupGremioDesdePrecio(costoSiArs(producto), precioSinIva, costoDPorcentaje);

      setProductos(prods => prods.map(p =>
        p.item_id === itemId
          ? {
              ...p,
              precio_gremio_sin_iva: precioSinIva,
              precio_gremio_con_iva: precioConIva,
              markup_gremio: markupCalculado,
              tiene_override_gremio: true
            }
          : p
      ));

      setEditandoPrecioGremio(null);
      showToast(`✅ Precio gremio actualizado ${modoEdicionGremio === 'markup' ? '(desde markup)' : ''}`);

    } catch {
      showToast('❌ Error al guardar precio gremio', 'error');
    }
  };

  const eliminarPrecioGremioManual = async (itemId) => {
    try {
      await api.delete(
        `/productos/${itemId}/precio-gremio-override`
      );

      await cargarProductos();
      showToast('✅ Precio manual eliminado, vuelve al cálculo automático');
    } catch {
      showToast('❌ Error al eliminar precio manual', 'error');
    }
  };

  const eliminarTodosPreciosGremioManuales = async () => {
    if (!window.confirm('⚠️ ¿Estás seguro de eliminar TODOS los precios gremio manuales?\n\nTodos los productos volverán al cálculo automático.')) {
      return;
    }

    try {
      const response = await api.delete(
        `/productos/precio-gremio-override/todos`
      );

      await cargarProductos();
      showToast(`✅ ${response.data.message}`);
    } catch {
      showToast('❌ Error al eliminar precios manuales', 'error');
    }
  };

  // === MARKUP SUGERIDO ===

  const iniciarEdicionMarkupSugerido = (producto) => {
    setEditandoMarkupSugerido(producto.item_id);
    setMarkupSugeridoTemp(producto.markup_sugerido_valor ?? '');
  };

  const guardarMarkupSugerido = async (itemId) => {
    const raw = markupSugeridoTemp.toString().trim();

    // Clear case: empty input deletes the individual row. The server recomputes
    // and returns the brand fallback (or nulls), so patch local state from the
    // response — not hardcoded nulls — or a product with a brand-level sugerido
    // would blank out on screen until the next reload.
    if (raw === '') {
      try {
        const r = await api.patch(`/markups-tienda/productos/${itemId}/markup-sugerido`, { markup_sugerido: null });
        setProductos(prods => prods.map(p =>
          p.item_id === itemId
            ? {
                ...p,
                markup_sugerido_valor: r.data.markup_sugerido_valor,
                markup_sugerido_total: r.data.markup_sugerido_total,
                markup_sugerido_origen: r.data.markup_sugerido_origen,
                precio_sugerido_sin_iva: r.data.precio_sugerido_sin_iva,
                precio_sugerido_con_iva: r.data.precio_sugerido_con_iva,
              }
            : p
        ));
        setEditandoMarkupSugerido(null);
      } catch {
        showToast('Error al guardar markup sugerido', 'error');
      }
      return;
    }

    // Set case: parse and send value
    const val = parseFloat(raw.replace(',', '.'));
    if (Number.isNaN(val)) {
      showToast('Ingresá un valor numérico válido', 'error');
      return;
    }

    if (val < 0) {
      showToast('Atención: el markup sugerido es negativo', 'warning');
    }

    try {
      const r = await api.patch(`/markups-tienda/productos/${itemId}/markup-sugerido`, { markup_sugerido: val });
      setProductos(prods => prods.map(p =>
        p.item_id === itemId
          ? {
              ...p,
              markup_sugerido_valor: r.data.markup_sugerido_valor,
              markup_sugerido_total: r.data.markup_sugerido_total,
              markup_sugerido_origen: r.data.markup_sugerido_origen,
              precio_sugerido_sin_iva: r.data.precio_sugerido_sin_iva,
              precio_sugerido_con_iva: r.data.precio_sugerido_con_iva,
            }
          : p
      ));
      setEditandoMarkupSugerido(null);
    } catch {
      showToast('Error al guardar markup sugerido', 'error');
    }
  };

  // === TOGGLES RÁPIDOS (usados por teclado y UI) ===

  const toggleRebateRapido = async (producto) => {
    try {
      if (!producto.participa_rebate) {
        await api.patch(
          `/productos/${producto.item_id}/rebate`,
          {
            participa_rebate: true,
            porcentaje_rebate: producto.porcentaje_rebate || 3.8
          }
        );

        setProductos(prods => prods.map(p =>
          p.item_id === producto.item_id
            ? {
                ...p,
                participa_rebate: true,
                porcentaje_rebate: producto.porcentaje_rebate || 3.8
              }
            : p
        ));

        setEditandoRebate(producto.item_id);
        setRebateTemp({
          participa: true,
          porcentaje: producto.porcentaje_rebate || 3.8
        });

        setTimeout(() => {
          const input = document.querySelector('.rebate-edit input[type="number"]');
          if (input) {
            input.focus();
            input.select();
          }
        }, 100);

        cargarStats();
      } else {
        await api.patch(
          `/productos/${producto.item_id}/rebate`,
          {
            participa_rebate: false,
            porcentaje_rebate: producto.porcentaje_rebate || 3.8
          }
        );

        setProductos(prods => prods.map(p =>
          p.item_id === producto.item_id
            ? {
                ...p,
                participa_rebate: false,
                precio_rebate: null
              }
            : p
        ));

        cargarStats();
      }
    } catch {
      showToast('Error al cambiar rebate', 'error');
    }
  };

  const toggleWebTransfRapido = async (producto) => {
    try {
      // El endpoint declara escalares planos (`participa`, `porcentaje_markup`,
      // `preservar_porcentaje`), o sea QUERY PARAMS, no body. Mandarlos en el
      // body devolvía 422 por `participa` faltante, y además el nombre correcto
      // es `porcentaje_markup`, no `porcentaje`. Mismo shape que guardarWebTransf.
      const response = await api.patch(
        `/productos/${producto.item_id}/web-transferencia`,
        null,
        {
          params: {
            participa: !producto.participa_web_transferencia,
            porcentaje_markup: producto.porcentaje_markup_web || 6.0,
            // Preservamos el flag actual: omitirlo lo resetea a false en el server.
            preservar_porcentaje: producto.preservar_porcentaje_web || false
          }
        }
      );

      setProductos(prods => prods.map(p =>
        p.item_id === producto.item_id
          ? {
              ...p,
              participa_web_transferencia: !producto.participa_web_transferencia,
              precio_web_transferencia: response.data.precio_web_transferencia,
              markup_web_real: response.data.markup_web_real
            }
          : p
      ));

      cargarStats();
    } catch {
      showToast('Error al cambiar web transferencia', 'error');
    }
  };

  const toggleOutOfCardsRapido = async (producto) => {
    try {
      if (producto.out_of_cards) {
        await api.patch(
          `/productos/${producto.item_id}/out-of-cards`,
          { out_of_cards: false }
        );

        setProductos(prods => prods.map(p =>
          p.item_id === producto.item_id
            ? { ...p, out_of_cards: false }
            : p
        ));

        if (editandoRebate === producto.item_id) {
          setEditandoRebate(null);
        }

        cargarStats();
        return;
      }

      let rebateResponse = null;
      if (!producto.participa_rebate) {
        rebateResponse = await api.patch(
          `/productos/${producto.item_id}/rebate`,
          {
            participa_rebate: true,
            porcentaje_rebate: producto.porcentaje_rebate || 3.8
          }
        );
      }

      await api.patch(
        `/productos/${producto.item_id}/out-of-cards`,
        { out_of_cards: true }
      );

      setProductos(prods => prods.map(p =>
        p.item_id === producto.item_id
          ? {
              ...p,
              out_of_cards: true,
              participa_rebate: true,
              precio_rebate: rebateResponse?.data?.precio_rebate || p.precio_rebate,
              porcentaje_rebate: rebateResponse?.data?.porcentaje_rebate || p.porcentaje_rebate
            }
          : p
      ));

      setEditandoRebate(producto.item_id);
      setRebateTemp({
        participa: true,
        porcentaje: producto.porcentaje_rebate || 3.8
      });

      setTimeout(() => {
        const input = document.querySelector('.rebate-edit input[type="number"]');
        if (input) {
          input.focus();
          input.select();
        }
      }, 100);

      cargarStats();
    } catch {
      showToast('Error al cambiar out of cards', 'error');
    }
  };

  // === EDICIÓN DESDE TECLADO (puente entre keyboard hook y funciones de edición) ===

  const iniciarEdicionDesdeTeclado = (producto, columna) => {
    if (columna === 'precio_clasica') {
      setEditandoPrecio(producto.item_id);
      setPrecioTemp(producto.precio_lista_ml || '');
    } else if (columna === 'precio_sugerido') {
      // Lo editable de esta columna es el markup sugerido, no el precio.
      // El permiso `productos.gestionar_markups_tienda` se chequea en Tienda.jsx:
      // si el usuario no lo tiene, el input inline no se renderiza y esto queda
      // en un no-op silencioso. Nunca tira.
      iniciarEdicionMarkupSugerido(producto);
    } else if (columna === 'precio_gremio') {
      // No-op DELIBERADO: desde teclado Precio Gremio es solo lectura.
      // La edición manual existe pero se dispara por clic y está gateada por
      // `tienda.editar_precio_gremio_manual`. No es una rama faltante.
    } else if (columna === 'web_tarjeta') {
      // No-op DELIBERADO: Web Tarjeta es un valor calculado (precio web transf
      // + markup de config), no tiene edición por celda. No es una rama faltante.
    } else if (columna === 'precio_web_transf') {
      setEditandoWebTransf(producto.item_id);
      setWebTransfTemp({
        participa: producto.participa_web_transferencia || false,
        porcentaje: producto.porcentaje_markup_web || 6.0,
        // Sin esto `guardarWebTransf` manda `preservar_porcentaje: undefined`,
        // axios lo omite y el server lo resetea a false. Mismo shape que
        // iniciarEdicionWebTransf (la ruta por clic).
        preservar: producto.preservar_porcentaje_web || false,
        sigue: producto.web_transf_sigue_clasica !== false
      });
    } else if (columna === 'cuotas_3') {
      iniciarEdicionCuota(producto, '3');
    } else if (columna === 'cuotas_6') {
      iniciarEdicionCuota(producto, '6');
    } else if (columna === 'cuotas_9') {
      iniciarEdicionCuota(producto, '9');
    } else if (columna === 'cuotas_12') {
      iniciarEdicionCuota(producto, '12');
    }
  };

  return {
    // Estado de edición (leído por JSX y keyboard handler)
    editandoPrecio, setEditandoPrecio,
    editandoRebate, setEditandoRebate,
    editandoWebTransf, setEditandoWebTransf,
    webTransfTemp, setWebTransfTemp,
    editandoCuota, setEditandoCuota,
    cuotaTemp, setCuotaTemp,
    editandoPrecioGremio, setEditandoPrecioGremio,
    modoEdicionGremio, setModoEdicionGremio,
    precioGremioTemp, setPrecioGremioTemp,
    setPrecioTemp, setRebateTemp,

    // Funciones de edición
    iniciarEdicionWebTransf,
    guardarWebTransf,
    cambiarColorProducto,
    cambiarColorRapido,
    iniciarEdicionCuota,
    guardarCuota,
    calcularPrecioDesdeMarkup,
    calcularMarkupDesdePrecios,
    costoDPorcentaje,
    iniciarEdicionPrecioGremio,
    guardarPrecioGremio,
    eliminarPrecioGremioManual,
    eliminarTodosPreciosGremioManuales,
    toggleRebateRapido,
    toggleWebTransfRapido,
    toggleOutOfCardsRapido,
    iniciarEdicionDesdeTeclado,

    // Markup Sugerido
    editandoMarkupSugerido, setEditandoMarkupSugerido,
    markupSugeridoTemp, setMarkupSugeridoTemp,
    iniciarEdicionMarkupSugerido,
    guardarMarkupSugerido,
  };
}
