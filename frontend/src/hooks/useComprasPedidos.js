import { useCallback, useState } from 'react';
import api from '../services/api';

/**
 * useComprasPedidos — CRUD + transiciones de pedidos de compra.
 *
 * Envuelve los endpoints de /administracion/compras/pedidos/* exponiendo
 * funciones con error handling + loading state consistentes. Los errores
 * NO se silencian: se devuelven al caller (throw) para que decida cómo
 * mostrarlos (toast, inline, modal).
 */
export default function useComprasPedidos() {
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState(null);

  const wrap = useCallback(async (fn) => {
    setLoading(true);
    setError(null);
    try {
      return await fn();
    } catch (err) {
      const msg = err.response?.data?.detail || err.message || 'Error en pedidos';
      setError(typeof msg === 'string' ? msg : 'Error en pedidos');
      throw err;
    } finally {
      setLoading(false);
    }
  }, []);

  const listar = useCallback(
    (params = {}) =>
      wrap(async () => {
        const { data } = await api.get('/administracion/compras/pedidos', { params });
        return data;
      }),
    [wrap]
  );

  const obtener = useCallback(
    (id) =>
      wrap(async () => {
        const { data } = await api.get(`/administracion/compras/pedidos/${id}`);
        return data;
      }),
    [wrap]
  );

  const crear = useCallback(
    (payload) =>
      wrap(async () => {
        const { data } = await api.post('/administracion/compras/pedidos', payload);
        return data;
      }),
    [wrap]
  );

  const editar = useCallback(
    (id, payload) =>
      wrap(async () => {
        const { data } = await api.put(`/administracion/compras/pedidos/${id}`, payload);
        return data;
      }),
    [wrap]
  );

  const enviarAprobacion = useCallback(
    (id) =>
      wrap(async () => {
        const { data } = await api.post(`/administracion/compras/pedidos/${id}/enviar-aprobacion`);
        return data;
      }),
    [wrap]
  );

  const aprobar = useCallback(
    // `sellInsRead`: `sell_ins_read` of the detail the approver read; the API refuses (409) if it changed since.
    (id, fechaPagoEstimada, sellInsRead) =>
      wrap(async () => {
        const body = {
          ...(fechaPagoEstimada && { fecha_pago_estimada: fechaPagoEstimada }),
          ...(sellInsRead && { sell_ins_read: sellInsRead }),
        };
        const { data } = await api.post(`/administracion/compras/pedidos/${id}/aprobar`, body);
        return data;
      }),
    [wrap]
  );

  const rechazar = useCallback(
    (id, accion, motivo) =>
      wrap(async () => {
        const { data } = await api.post(`/administracion/compras/pedidos/${id}/rechazar`, {
          accion,
          motivo,
        });
        return data;
      }),
    [wrap]
  );

  const reabrir = useCallback(
    (id) =>
      wrap(async () => {
        const { data } = await api.post(`/administracion/compras/pedidos/${id}/reabrir`);
        return data;
      }),
    [wrap]
  );

  const cancelar = useCallback(
    (id, motivo) =>
      wrap(async () => {
        const body = motivo ? { motivo } : {};
        const { data } = await api.post(`/administracion/compras/pedidos/${id}/cancelar`, body);
        return data;
      }),
    [wrap]
  );

  const generarEtiqueta = useCallback(
    (id, proveedorDireccionId = null) =>
      wrap(async () => {
        const body = proveedorDireccionId ? { proveedor_direccion_id: proveedorDireccionId } : {};
        const { data } = await api.post(
          `/administracion/compras/pedidos/${id}/generar-etiqueta-envio`,
          body
        );
        return data;
      }),
    [wrap]
  );

  const listarEventos = useCallback(
    (id) =>
      wrap(async () => {
        const { data } = await api.get(`/administracion/compras/pedidos/${id}/eventos`);
        return data;
      }),
    [wrap]
  );

  /**
   * Hard-delete auditable. El backend valida reglas (estado, imputaciones,
   * retención). Si falla devuelve 409 con detail explicativo.
   */
  const eliminar = useCallback(
    (id, motivo, challengePalabraUsada = null) =>
      wrap(async () => {
        const { data } = await api.delete(`/administracion/compras/pedidos/${id}`, {
          data: {
            motivo,
            challenge_palabra_usada: challengePalabraUsada,
          },
        });
        return data;
      }),
    [wrap]
  );

  // ── Batch I — vincular / desvincular factura ERP ───────────────────
  const listarFacturasCandidatas = useCallback(
    (id) =>
      wrap(async () => {
        const { data } = await api.get(
          `/administracion/compras/pedidos/${id}/facturas-candidatas`
        );
        return data;
      }),
    [wrap]
  );

  const vincularFactura = useCallback(
    (id, payload) =>
      wrap(async () => {
        const { data } = await api.post(
          `/administracion/compras/pedidos/${id}/vincular-factura`,
          payload
        );
        return data;
      }),
    [wrap]
  );

  const desvincularFactura = useCallback(
    (id, ctTransaction = null) =>
      wrap(async () => {
        const { data } = await api.post(
          `/administracion/compras/pedidos/${id}/desvincular-factura`,
          null,
          ctTransaction != null
            ? { params: { ct_transaction: ctTransaction } }
            : undefined
        );
        return data;
      }),
    [wrap]
  );

  // ── Batch J — vincular OC del ERP ──────────────────────────────────
  const desvinculaOc = useCallback(
    (id) =>
      wrap(async () => {
        await api.delete(`/administracion/compras/pedidos/${id}/desvincular-oc`);
      }),
    [wrap]
  );

  const fetchOcDetalle = useCallback(
    (id) =>
      wrap(async () => {
        const { data } = await api.get(
          `/administracion/compras/pedidos/${id}/orden-compra/detalle`
        );
        return data;
      }),
    [wrap]
  );

  const syncOcs = useCallback(
    (id, triple = null) =>
      wrap(async () => {
        const { data } = await api.post(
          `/administracion/compras/pedidos/${id}/ocs/sync`,
          triple || {}
        );
        return data;
      }),
    [wrap]
  );

  // Sobrante of an OC line: only holders of administracion.actualizar_oc_controlada (the backend enforces it).
  const editarSobrante = useCallback(
    (id, sobranteId, cantidad) =>
      wrap(async () => {
        const { data } = await api.patch(`/administracion/compras/pedidos/${id}/sobrantes/${sobranteId}`, {
          cantidad,
        });
        return data;
      }),
    [wrap]
  );

  const borrarSobrante = useCallback(
    (id, sobranteId) =>
      wrap(async () => {
        await api.delete(`/administracion/compras/pedidos/${id}/sobrantes/${sobranteId}`);
      }),
    [wrap]
  );

  // ── Feature D — corregir pedido (clonación append-only) ────────────
  const corregir = useCallback(
    (id, payload) =>
      wrap(async () => {
        const { data } = await api.post(
          `/administracion/compras/pedidos/${id}/corregir`,
          payload
        );
        return data;
      }),
    [wrap]
  );

  // ── Cuenta corriente — marcar / revertir ────────────────────────────
  const marcarCuentaCorriente = useCallback(
    (id) =>
      wrap(async () => {
        const { data } = await api.post(
          `/administracion/compras/pedidos/${id}/cuenta-corriente`
        );
        return data;
      }),
    [wrap]
  );

  const revertirCuentaCorriente = useCallback(
    (id, motivo) =>
      wrap(async () => {
        const { data } = await api.post(
          `/administracion/compras/pedidos/${id}/cuenta-corriente/revertir`,
          { motivo }
        );
        return data;
      }),
    [wrap]
  );

  return {
    loading,
    error,
    listar,
    obtener,
    crear,
    editar,
    enviarAprobacion,
    aprobar,
    rechazar,
    reabrir,
    cancelar,
    generarEtiqueta,
    listarEventos,
    eliminar,
    // Batch I — vinculación factura ERP
    listarFacturasCandidatas,
    vincularFactura,
    desvincularFactura,
    // Feature D — corregir pedido
    corregir,
    // Batch J — OC link
    desvinculaOc,
    fetchOcDetalle,
    syncOcs,
    editarSobrante,
    borrarSobrante,
    // Cuenta corriente
    marcarCuentaCorriente,
    revertirCuentaCorriente,
  };
}
