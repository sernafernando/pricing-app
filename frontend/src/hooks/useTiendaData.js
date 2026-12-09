import { useState, useEffect, useCallback, useMemo, useRef } from 'react';
import api, { productosAPI } from '../services/api';
import { withSelectedBrands } from '../utils/brandOptions';

// The most products the Tienda listing gives by `item_ids` (the backend's own limit).
const MAX_ITEM_IDS = 500;

/**
 * Custom hook para manejar TODA la carga de datos de la vista Tienda.
 * Incluye: productos, stats, marcas, subcategorías, PMs, dólar, web tarjeta config.
 * 
 * @param {Object} params
 * @param {Function} params.construirFiltrosParams - Función del hook de filtros
 * @param {number} params.page - Página actual
 * @param {number} params.pageSize - Tamaño de página
 * @param {Array} params.ordenColumnas - Columnas de ordenamiento
 * @param {string} params.debouncedSearch - Búsqueda con debounce
 * @param {Object} params.filters - Objeto con todos los filtros activos (para useEffect deps)
 * @param {Function} params.showToast - Función de notificación
 * @param {boolean} params.puedeVerWebTarjeta - Permiso `tienda.ver_web_tarjeta`.
 *   Cuando es false no se pide `markup_web_tarjeta`: la columna no se renderiza,
 *   así que el request no tendría consumidor.
 * @param {boolean} [params.esperarLista] The listing and its stats wait (the new view is deciding its remembered
 *   preset, tienda-a-pubml S8): the first request already carries the preset's filters instead of going out twice.
 * @param {string|null} [params.itemIds] The Notebooks / PCs views (catalogo-notebooks-pcs): the csv of the products
 *   their page shows. The listing then asks for exactly those (`item_ids`, one page), not the page's filters; an
 *   empty string lists nothing without asking. null: the usual listing.
 */
export function useTiendaData({
  construirFiltrosParams,
  page,
  pageSize,
  ordenColumnas,
  debouncedSearch,
  filters,
  showToast,
  puedeVerWebTarjeta,
  esperarLista = false,
  itemIds = null,
}) {
  // === ESTADO: Productos y carga principal ===
  const [productos, setProductos] = useState([]);
  const [loading, setLoading] = useState(true);
  const [totalProductos, setTotalProductos] = useState(0);

  // === ESTADO: Stats dinámicos ===
  const [stats, setStats] = useState(null);

  // === ESTADO: Opciones de filtros (cargadas desde API) ===
  const [marcas, setMarcas] = useState([]);
  const [subcategorias, setSubcategorias] = useState([]);
  const [usuarios, setUsuarios] = useState([]);
  const [tiposAccion, setTiposAccion] = useState([]);
  const [pms, setPms] = useState([]);

  // === ESTADO: Datos derivados de PMs ===
  const [marcasPorPM, setMarcasPorPM] = useState([]);
  const [subcategoriasPorPM, setSubcategoriasPorPM] = useState([]);

  // === ESTADO: Configuración y cotizaciones ===
  // Dos porcentajes INDEPENDIENTES, no confundir:
  //   markupWebTarjeta    -> columna Web Tarjeta = web transf * (1 + m/100)
  //   porcentajeTarjetaTn -> brecha tarjeta/transferencia en Tienda Nube,
  //                          usada para derivar el "transf." desde tn_price
  const [markupWebTarjeta, setMarkupWebTarjeta] = useState(0);
  const [porcentajeTarjetaTn, setPorcentajeTarjetaTn] = useState(null);
  const [dolarVenta, setDolarVenta] = useState(null);

  // === ESTADO: Auditoría ===
  const [auditoriaVisible, setAuditoriaVisible] = useState(false);
  const [auditoriaData, setAuditoriaData] = useState([]);

  // === FUNCIONES DE CARGA ===

  // Every listing/stats request gets a number; only the latest one may write the page. A slower, older answer
  // (the unfiltered list, a previous search) is dropped instead of replacing the newer one.
  const productosSeq = useRef(0);
  const statsSeq = useRef(0);

  const cargarProductos = useCallback(async () => {
    const seq = ++productosSeq.current;
    if (itemIds === '') {
      setProductos([]);
      setTotalProductos(0);
      setLoading(false);
      return;
    }
    setLoading(true);
    try {
      const params = itemIds !== null ? { item_ids: itemIds } : construirFiltrosParams();

      params.page = itemIds !== null ? 1 : page;
      params.page_size = itemIds !== null ? MAX_ITEM_IDS : pageSize;

      if (itemIds === null && ordenColumnas.length > 0) {
        params.orden_campos = ordenColumnas.map(o => o.columna).join(',');
        params.orden_direcciones = ordenColumnas.map(o => o.direccion).join(',');
      }

      const productosRes = await productosAPI.listarTienda(params);
      if (seq !== productosSeq.current) return;
      setTotalProductos(productosRes.data.total || productosRes.data.productos.length);
      setProductos(productosRes.data.productos);
    } catch {
      if (seq === productosSeq.current) showToast('Error cargando datos', 'error');
    } finally {
      if (seq === productosSeq.current) setLoading(false);
    }
  }, [construirFiltrosParams, page, pageSize, ordenColumnas, showToast, itemIds]);

  const cargarStats = useCallback(async () => {
    const seq = ++statsSeq.current;
    try {
      // The rows show the live Web Transf. markup, so its card and filter count the live one (not the stored one).
      const params = { ...construirFiltrosParams(), markup_web_vivo: true };
      const statsRes = await productosAPI.statsDinamicos(params);
      if (seq !== statsSeq.current) return;
      setStats(statsRes.data);
    } catch {
      if (seq === statsSeq.current) showToast('Error cargando estadísticas', 'error');
    }
  }, [construirFiltrosParams, showToast]);

  const cargarMarcas = useCallback(async () => {
    try {
      const params = construirFiltrosParams({ incluirMarcas: false });
      const response = await productosAPI.marcas(params);
      setMarcas(response.data.marcas);
    } catch {
      showToast('Error cargando marcas', 'error');
    }
  }, [construirFiltrosParams, showToast]);

  const cargarSubcategorias = useCallback(async () => {
    try {
      const params = construirFiltrosParams({ incluirSubcategorias: false });
      const response = await productosAPI.subcategorias(params);
      setSubcategorias(response.data.categorias);
    } catch {
      showToast('Error cargando subcategorías', 'error');
    }
  }, [construirFiltrosParams, showToast]);

  const cargarUsuariosAuditoria = useCallback(async () => {
    try {
      const response = await api.get('/auditoria/usuarios');
      setUsuarios(response.data.usuarios);
    } catch {
      showToast('Error cargando usuarios', 'error');
    }
  }, [showToast]);

  const cargarTiposAccion = useCallback(async () => {
    try {
      const response = await api.get('/auditoria/tipos-accion');
      setTiposAccion(response.data.tipos);
    } catch {
      showToast('Error cargando tipos de acción', 'error');
    }
  }, [showToast]);

  const cargarPMs = useCallback(async () => {
    try {
      const response = await api.get('/usuarios/pms', { params: { solo_con_marcas: true } });
      setPms(response.data);
    } catch {
      showToast('Error cargando PMs', 'error');
    }
  }, [showToast]);

  const cargarConfigWebTarjeta = useCallback(async () => {
    try {
      const response = await api.get('/markups-tienda/config/markup_web_tarjeta');
      setMarkupWebTarjeta(response.data.valor || 0);
    } catch {
      showToast('Error cargando configuración web tarjeta', 'error');
    }
  }, [showToast]);

  const cargarConfigPorcentajeTarjetaTn = useCallback(async () => {
    try {
      const response = await api.get('/markups-tienda/config/porcentaje_tarjeta_tn');
      setPorcentajeTarjetaTn(response.data.valor);
    } catch {
      // Se deja en null a propósito: PrecioTransfHint no renderiza nada sin un
      // porcentaje válido, en vez de mostrar un precio de transferencia falso.
      setPorcentajeTarjetaTn(null);
      showToast('Error cargando porcentaje tarjeta Tienda Nube', 'error');
    }
  }, [showToast]);

  const cargarDolarVenta = useCallback(async () => {
    try {
      const response = await api.get('/tipo-cambio/actual');
      setDolarVenta(response.data.venta);
    } catch {
      showToast('Error cargando cotización dólar', 'error');
    }
  }, [showToast]);

  const verAuditoria = async (productoId) => {
    try {
      const response = await api.get(`/productos/${productoId}/auditoria`);
      setAuditoriaData(response.data);
      setAuditoriaVisible(true);
    } catch {
      showToast('Error al cargar el historial', 'error');
    }
  };

  // === useEffects DE CARGA ===

  // While `esperarLista` holds (the new view is still deciding its remembered preset), a load that would go out is
  // only noted; when the wait ends, one load goes out with the filters as they are then. A wait that held back
  // nothing loads nothing.
  const productosRetenidos = useRef(false);
  const statsRetenidas = useRef(false);

  // Cargar productos cuando cambian filtros/paginación/ordenamiento
  // Not before the link's filters are in state: that first request would be the unfiltered list.
  useEffect(() => {
    if (!filters.filtrosInicializados) return;
    if (esperarLista) {
      productosRetenidos.current = true;
      return;
    }
    productosRetenidos.current = false;
    cargarProductos();
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [
    filters.filtrosInicializados,
    page, debouncedSearch, pageSize, ordenColumnas, itemIds,
    filters.filtroStock, filters.filtroPrecio,
    filters.marcasSeleccionadas, filters.subcategoriasSeleccionadas,
    filters.filtrosAuditoria, filters.filtroRebate, filters.filtroOferta,
    filters.filtroWebTransf, filters.filtroTiendaNube,
    filters.filtroMarkupClasica, filters.filtroMarkupRebate,
    filters.filtroMarkupOferta, filters.filtroMarkupWebTransf,
    filters.filtroOutOfCards, filters.coloresSeleccionados,
    filters.pmsSeleccionados, filters.filtroMLA, filters.filtroEstadoMLA,
    filters.filtroNuevos, filters.filtroIngreso, filters.ingresoDias,
  ]);

  // Cargar stats cuando cambian filtros
  useEffect(() => {
    if (!filters.filtrosInicializados) return;
    if (esperarLista) {
      statsRetenidas.current = true;
      return;
    }
    statsRetenidas.current = false;
    cargarStats();
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [
    filters.filtrosInicializados,
    debouncedSearch,
    filters.filtroStock, filters.filtroPrecio,
    filters.marcasSeleccionadas, filters.subcategoriasSeleccionadas,
    filters.filtrosAuditoria, filters.filtroRebate, filters.filtroOferta,
    filters.filtroWebTransf, filters.filtroTiendaNube,
    filters.filtroMarkupClasica, filters.filtroMarkupRebate,
    filters.filtroMarkupOferta, filters.filtroMarkupWebTransf,
    filters.filtroOutOfCards, filters.coloresSeleccionados,
    filters.pmsSeleccionados, filters.filtroMLA, filters.filtroEstadoMLA,
    filters.filtroNuevos, filters.filtroIngreso, filters.ingresoDias,
  ]);

  // The wait is over: the loads it held back go out once, already with the preset's filters.
  useEffect(() => {
    if (esperarLista) return;
    if (productosRetenidos.current) {
      productosRetenidos.current = false;
      cargarProductos();
    }
    if (statsRetenidas.current) {
      statsRetenidas.current = false;
      cargarStats();
    }
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [esperarLista]);

  // Cargar marcas/subcats por PM
  useEffect(() => {
    const cargarDatosPorPM = async () => {
      if (filters.pmsSeleccionados.length > 0) {
        try {
          const [marcasRes, subcatsRes] = await Promise.all([
            productosAPI.obtenerMarcasPorPMs(filters.pmsSeleccionados.join(',')),
            productosAPI.obtenerSubcategoriasPorPMs(filters.pmsSeleccionados.join(','))
          ]);
          setMarcasPorPM(marcasRes.data.marcas);
          setSubcategoriasPorPM(subcatsRes.data.subcategorias.map(s => s.id));
        } catch {
          showToast('Error cargando datos por PM', 'error');
          setMarcasPorPM([]);
          setSubcategoriasPorPM([]);
        }
      } else {
        setMarcasPorPM([]);
        setSubcategoriasPorPM([]);
      }
    };
    cargarDatosPorPM();
  }, [filters.pmsSeleccionados, showToast]);

  // Cargar datos iniciales (solo al montar)
  // Ojo: NO agregar deps acá. Cualquier dep que cambie vuelve a disparar TODOS
  // estos loaders, no solo el que le interesa a esa dep.
  useEffect(() => {
    cargarUsuariosAuditoria();
    cargarTiposAccion();
    cargarPMs();
    cargarConfigPorcentajeTarjetaTn();
    cargarDolarVenta();
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // Config de web tarjeta: efecto propio porque es el único request que depende
  // del permiso. Sin el permiso la columna no se renderiza, así que no se pide.
  useEffect(() => {
    if (puedeVerWebTarjeta) cargarConfigWebTarjeta();
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [puedeVerWebTarjeta]);

  // Recargar marcas cuando cambien filtros (excepto marcasSeleccionadas)
  useEffect(() => {
    cargarMarcas();
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [
    debouncedSearch,
    filters.filtroStock, filters.filtroPrecio,
    filters.subcategoriasSeleccionadas, filters.filtroRebate, filters.filtroOferta,
    filters.filtroWebTransf, filters.filtroTiendaNube,
    filters.filtroMarkupClasica, filters.filtroMarkupRebate,
    filters.filtroMarkupOferta, filters.filtroMarkupWebTransf,
    filters.filtroOutOfCards, filters.coloresSeleccionados,
    filters.filtrosAuditoria,
  ]);

  // Recargar subcategorías cuando cambien filtros (excepto subcategoriasSeleccionadas)
  useEffect(() => {
    cargarSubcategorias();
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [
    debouncedSearch,
    filters.filtroStock, filters.filtroPrecio,
    filters.marcasSeleccionadas, filters.filtroRebate, filters.filtroOferta,
    filters.filtroWebTransf, filters.filtroTiendaNube,
    filters.filtroMarkupClasica, filters.filtroMarkupRebate,
    filters.filtroMarkupOferta, filters.filtroMarkupWebTransf,
    filters.filtroOutOfCards, filters.coloresSeleccionados,
    filters.filtrosAuditoria,
  ]);

  // The server hides brands without stock; a selected one (URL, saved filter) must stay listed so it can be unticked.
  const marcasOfrecidas = useMemo(
    () => withSelectedBrands(marcas, filters.marcasSeleccionadas),
    [marcas, filters.marcasSeleccionadas],
  );

  return {
    // Productos
    productos,
    setProductos,
    loading,
    totalProductos,

    // Stats
    stats,

    // Filter options (loaded from API)
    marcas: marcasOfrecidas,
    subcategorias,
    usuarios,
    tiposAccion,
    pms,
    marcasPorPM,
    subcategoriasPorPM,

    // Config & rates
    markupWebTarjeta,
    porcentajeTarjetaTn,
    dolarVenta,

    // Auditoría
    auditoriaVisible,
    setAuditoriaVisible,
    auditoriaData,
    verAuditoria,

    // Reload functions (called from other hooks/components after mutations)
    cargarProductos,
    cargarStats,
  };
}
