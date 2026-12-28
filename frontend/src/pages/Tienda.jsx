import { useState, useEffect, useCallback, useMemo, useRef } from 'react';
import PricingModalTesla from '../components/PricingModalTesla';
import { useToast } from '../hooks/useToast';
import Toast from '../components/Toast';
import { useTiendaFilters } from '../hooks/useTiendaFilters';
import { useTiendaData } from '../hooks/useTiendaData';
import { useTiendaPricing } from '../hooks/useTiendaPricing';
import { useTiendaSelection } from '../hooks/useTiendaSelection';
import { useTiendaKeyboard } from '../hooks/useTiendaKeyboard';
import './Tienda.css';
import '../styles/table-tesla.css';
import '../styles/buttons-tesla.css';
import '../styles/utilities.css';
import '../styles/tabla-productos-shared.css';
import api, { productosAPI } from '../services/api';
import { useAuthStore } from '../store/authStore';
import { usePermisos } from '../contexts/PermisosContext';
import ExportModal from '../components/ExportModal';
import CalcularWebModal from '../components/CalcularWebModal';
import ModalInfoProducto from '../components/ModalInfoProducto';
import MercadoModal from '../components/mercado/MercadoModal';
import SetupMarkups from '../components/SetupMarkups';
import StatCard from '../components/StatCard';
import SearchInput from '../components/SearchInput';
import {
  DescripcionCell, CostoListaCell, CostoSiListaCell, ClasicaCell, WebTarjetaCell, CuotaCell,
} from '../components/tienda/TiendaCells';
import { SugeridoCell } from '../components/tienda/SugeridoCell';
import { enDolares } from '../utils/tiendaMoneda';
import { GremioCell } from '../components/tienda/GremioCell';
import { WebTransfCell } from '../components/tienda/WebTransfCell';
import { AccionesCell } from '../components/tienda/AccionesCell';
import { COLORES_DISPONIBLES, sinEdicionDe } from '../components/tienda/tiendaCellUtils';
import TiendaTabla from '../components/tienda/TiendaTabla';
import { TableFind, useFindNavigation, useTableFind } from '../components/kit';
import TiendaPanel from '../components/tienda/TiendaPanel';
import FiltrosEquipos from '../components/tienda/FiltrosEquipos';
import { abiertosDe, filasDeEquipos, idsDeEquipos } from '../components/tienda/catalogoEquipos';
import PhoneTable from '../components/kit/PhoneTable';
import equiposStyles from '../components/tienda/CatalogoEquipos.module.css';
import { GRUPOS_POR_PAGINA, useCatalogoEquipos } from '../hooks/useCatalogoEquipos';
import { HistorialCambios } from '../components/tienda/HistorialCambios';
import { SwitchChip } from '../components/kit';
import TiendaKpiStrip from '../components/tienda/TiendaKpiStrip';
import { kpisTienda } from '../components/tienda/tiendaKpis';
import phone from '../styles/phone.module.css';
import toolbarStyles from '../components/tienda/TiendaToolbar.module.css';
import { DollarSign, Keyboard, Package, PackageCheck, Settings, SlidersHorizontal } from 'lucide-react';
import { INGRESO_DIAS_DEFAULT, opcionesIngresoDias } from '../components/exportFilterParams';
import { createPortal } from 'react-dom';
import useIsPhone from '../hooks/useIsPhone';
import PhoneSheet from '../components/publicacionesMl/mobile/PhoneSheet';
import { StockConOc } from '../components/StockOcChip';

const VISTA_NUEVA_KEY = 'tienda.vistaNueva';
// The new view's catalog (catalogo-notebooks-pcs L5): every product, or the Notebooks / PCs views.
const VISTA_EQUIPOS_KEY = 'tienda.vistaEquipos';
const VISTAS_EQUIPOS = [['productos', 'Todos'], ['notebook', 'Notebooks'], ['pc', 'PCs']];
const SIN_COLUMNAS = [];

export default function Tienda() {
  const { tienePermiso } = usePermisos();
  const puedeGestionarMarkups = tienePermiso('productos.gestionar_markups_tienda');
  // Declarado acá y no en el bloque === PERMISOS === de más abajo porque
  // useTiendaData lo recibe como parámetro: leerlo después de esa llamada
  // caería en la TDZ del const.
  const puedeVerWebTarjeta = tienePermiso('tienda.ver_web_tarjeta');
  // The list cost (Costo) is not costo SI: hidden (***) and not sortable without this permission.
  const puedeVerCostos = tienePermiso('productos.ver_costos');
  const [tabActivo, setTabActivo] = useState('productos'); // 'productos' o 'setup-markups'
  const [productoSeleccionado, setProductoSeleccionado] = useState(null);
  
  // Custom hook para filtros (consolida 25+ estados)
  const filters = useTiendaFilters();
  const {
    searchInput, setSearchInput, debouncedSearch,
    filtroStock, setFiltroStock,
    filtroPrecio, setFiltroPrecio,
    marcasSeleccionadas, setMarcasSeleccionadas,
    subcategoriasSeleccionadas, setSubcategoriasSeleccionadas,
    pmsSeleccionados, setPmsSeleccionados,
    coloresSeleccionados, setColoresSeleccionados,
    filtroRebate, setFiltroRebate,
    filtroOferta, setFiltroOferta,
    filtroWebTransf: filtroWebTransfFiltro,
    setFiltroWebTransf: setFiltroWebTransfFiltro,
    filtroTiendaNube, setFiltroTiendaNube,
    filtroOutOfCards, setFiltroOutOfCards,
    filtroMLA, setFiltroMLA,
    filtroEstadoMLA, setFiltroEstadoMLA,
    filtroNuevos, setFiltroNuevos,
    filtroIngreso, setFiltroIngreso,
    ingresoDias, setIngresoDias,
    filtroMarkupClasica, setFiltroMarkupClasica,
    filtroMarkupRebate, setFiltroMarkupRebate,
    filtroMarkupOferta, setFiltroMarkupOferta,
    filtroMarkupWebTransf, setFiltroMarkupWebTransf,
    filtrosAuditoria, setFiltrosAuditoria,
    construirFiltrosParams,
    limpiarTodosFiltros,
    presetParams, aplicarParams,
  } = filters;

  // Pagination & sorting (local to component, drives data loading)
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(50);
  const [ordenColumnas, setOrdenColumnas] = useState([]);
  // A preset of the new view sets the page's own filters (no second filter state) and starts from the first page,
  // like any filter change.
  const aplicarPresetParams = (params) => {
    aplicarParams(params);
    setPage(1);
  };

  // "Vista nueva": the new table is the default; per viewer, off only when this browser turned it off ('0'). The
  // previous table stays as a choice (owner L5). Storage may be blocked: never fatal, and the new table shows.
  const [vistaNueva, setVistaNueva] = useState(() => {
    try {
      return localStorage.getItem(VISTA_NUEVA_KEY) !== '0';
    } catch {
      return true;
    }
  });
  const cambiarVistaNueva = (on) => {
    setVistaNueva(on);
    // Notebooks / PCs page by model: leaving them goes back to the listing's first page.
    if (vistaEquipos !== 'productos') setPage(1);
    try {
      localStorage.setItem(VISTA_NUEVA_KEY, on ? '1' : '0');
    } catch {
      // Not remembered in this browser; the switch still works for this visit.
    }
  };
  // Productos / Notebooks / PCs (owner L5: "dentro de tienda ... vista de notebooks y lo mismo con pcs"): per browser.
  const [vistaEquipos, setVistaEquipos] = useState(() => {
    try {
      const guardada = localStorage.getItem(VISTA_EQUIPOS_KEY);
      return VISTAS_EQUIPOS.some(([clave]) => clave === guardada) ? guardada : 'productos';
    } catch {
      return 'productos';
    }
  });
  const cambiarVistaEquipos = (vista) => {
    setVistaEquipos(vista);
    setPage(1);
    try {
      localStorage.setItem(VISTA_EQUIPOS_KEY, vista);
    } catch {
      // Not remembered in this browser; the choice still works for this visit.
    }
  };
  const tipoEquipos = vistaNueva && vistaEquipos !== 'productos' ? vistaEquipos : null;
  const { toast, showToast, hideToast } = useToast();
  const volverAPrimeraPagina = useCallback(() => setPage(1), []);
  const catalogo = useCatalogoEquipos({
    tipo: tipoEquipos, q: debouncedSearch, page, onCambioFiltro: volverAPrimeraPagina, showToast,
  });
  const idsEquipos = tipoEquipos ? idsDeEquipos(catalogo.datos.grupos).join(',') : null;
  // The base -> variants spoilers the user opened or closed; the rest follow the filters (abiertosDe).
  const [spoilers, setSpoilers] = useState(() => new Map());
  useEffect(() => setSpoilers(new Map()), [tipoEquipos]);

  // The new view decides its remembered preset on entry ("gana el link"): until then the list and its stats wait,
  // so the first request already carries the preset's filters. TiendaTabla reports it; the old view never waits.
  const [presetPendiente, setPresetPendiente] = useState(vistaNueva);

  // === DATA HOOK: productos, stats, marcas, subcats, PMs, dólar, web tarjeta ===
  const {
    productos, setProductos, loading, totalProductos,
    stats,
    marcas, subcategorias, usuarios, tiposAccion, pms,
    marcasPorPM, subcategoriasPorPM,
    markupWebTarjeta, porcentajeTarjetaTn, dolarVenta,
    auditoriaVisible, setAuditoriaVisible, auditoriaData, verAuditoria,
    cargarProductos, cargarStats,
  } = useTiendaData({
    construirFiltrosParams,
    page,
    pageSize,
    ordenColumnas,
    debouncedSearch,
    filters,
    showToast,
    puedeVerWebTarjeta,
    esperarLista: vistaNueva && presetPendiente,
    itemIds: idsEquipos,
  });

  // The rows as shown: in the Notebooks / PCs views, each item base and its open variants (with their specs) in the
  // catalog's order; otherwise the listing. The keyboard and the panel's arrows walk these.
  const hayFiltroEquipos = Boolean(debouncedSearch || catalogo.conStock || Object.keys(catalogo.filtros).length);
  const filasEquipos = useMemo(
    () => (tipoEquipos
      ? filasDeEquipos(catalogo.datos.grupos, productos, abiertosDe(catalogo.datos.grupos, spoilers, hayFiltroEquipos))
      : null),
    [tipoEquipos, catalogo.datos.grupos, productos, spoilers, hayFiltroEquipos],
  );
  const filasVisibles = filasEquipos ?? productos;
  const alternarSpoiler = useCallback((itemId) => {
    const grupo = catalogo.datos.grupos.find((g) => g.base.item_id === itemId);
    const abierto = abiertosDe(grupo ? [grupo] : [], spoilers, hayFiltroEquipos).has(itemId);
    setSpoilers((previos) => new Map(previos).set(itemId, !abierto));
  }, [catalogo.datos.grupos, spoilers, hayFiltroEquipos]);
  const esTelefono = useIsPhone();
  // The page's search box (each view places it): Ctrl+F's when the table find is not shown.
  const buscadorRef = useRef(null);
  // Not on a phone (either view) nor in the Notebooks / PCs views: their rows are the catalog's groups, not the
  // listing's order the find counts in.
  const findOn = !esTelefono && !tipoEquipos;
  // buscar-en-tabla: find a text in the WHOLE list (every page), asked with the list's own filters and sort; the page
  // goes to the match and the table marks its row. Ctrl+F (Cmd+F) opens it wherever it is shown.
  const findParams = {
    ...construirFiltrosParams(),
    ...(ordenColumnas.length > 0 && {
      orden_campos: ordenColumnas.map((o) => o.columna).join(','),
      orden_direcciones: ordenColumnas.map((o) => o.direccion).join(','),
    }),
  };
  const find = useTableFind({
    fetchMatches: (text) => productosAPI.buscarEnTienda({ ...findParams, find: text }).then(({ data }) => data),
    resetKey: JSON.stringify(findParams),
    enabled: findOn,
  });
  useFindNavigation({
    marked: find.marked,
    offset: (page - 1) * pageSize,
    pageSize,
    setOffset: (next) => setPage(Math.floor(next / pageSize) + 1),
  });


  // === PRICING HOOK: edición de precios, toggles, colores ===
  const {
    editandoPrecio, setEditandoPrecio,
    editandoRebate, setEditandoRebate,
    editandoWebTransf, setEditandoWebTransf,
    webTransfTemp, setWebTransfTemp,
    editandoCuota, setEditandoCuota,
    cuotaTemp, setCuotaTemp,
    editandoPrecioGremio, setEditandoPrecioGremio,
    modoEdicionGremio,
    precioGremioTemp, setPrecioGremioTemp,
    iniciarEdicionWebTransf, guardarWebTransf,
    cambiarColorProducto, cambiarColorRapido,
    iniciarEdicionCuota, guardarCuota,
    calcularPrecioDesdeMarkup,
    costoDPorcentaje,
    iniciarEdicionPrecioGremio, guardarPrecioGremio,
    eliminarPrecioGremioManual, eliminarTodosPreciosGremioManuales,
    toggleRebateRapido, toggleWebTransfRapido, toggleOutOfCardsRapido,
    iniciarEdicionDesdeTeclado,
    editandoMarkupSugerido, setEditandoMarkupSugerido,
    markupSugeridoTemp, setMarkupSugeridoTemp,
    iniciarEdicionMarkupSugerido, guardarMarkupSugerido,
  } = useTiendaPricing({
    setProductos,
    productos,
    cargarProductos,
    cargarStats,
    showToast,
  });

  // === ESTADOS DE UI ===
  const [mostrarExportModal, setMostrarExportModal] = useState(false);
  const [mostrarCalcularWebModal, setMostrarCalcularWebModal] = useState(false);
  const [busquedaMarca, setBusquedaMarca] = useState('');
  const [busquedaSubcategoria, setBusquedaSubcategoria] = useState('');
  const [panelFiltroActivo, setPanelFiltroActivo] = useState(null);
  const [mostrarFiltrosAvanzados, setMostrarFiltrosAvanzados] = useState(false);
  const [colorDropdownAbierto, setColorDropdownAbierto] = useState(null);

  // Navigation state is managed by useTiendaKeyboard (see below)

  // === ESTADOS DE VISTA ===
  const [vistaModoCuotas, setVistaModoCuotas] = useState(false);
  const [recalcularCuotasAuto, setRecalcularCuotasAuto] = useState(() => {
    const saved = localStorage.getItem('recalcularCuotasAuto');
    return saved === null ? true : JSON.parse(saved);
  });
  const [vistaModoPrecioGremioUSD, setVistaModoPrecioGremioUSD] = useState(false);
  // Sugerido in dollars (D3e), its own toggle like Gremio's: same dollar (`dolarVenta`) and format.
  const [vistaModoPrecioSugeridoUSD, setVistaModoPrecioSugeridoUSD] = useState(false);
  // The new table's price columns as shown (picker order, hidden ones out): what its keyboard walks. TiendaTabla
  // reports them; until it does, nothing is navigable.
  const [columnasVistaNueva, setColumnasVistaNueva] = useState(SIN_COLUMNAS);
  // The new view's toolbar spot where TiendaTabla puts its preset / Columnas / Filas finas (S10).
  const [herramientasTabla, setHerramientasTabla] = useState(null);
  // The new view on a phone (S13): cards, and the filters and actions in a bottom sheet. The old view is untouched.
  const telefono = esTelefono && vistaNueva;
  const markedKey = findOn ? find.marked?.key : undefined;
  const [hojaFiltros, setHojaFiltros] = useState(false);
  // Where the sheet hosts the filters' own panels (Marcas, Avanzados, ...), so they open in it and not behind it.
  const [panelesEnHoja, setPanelesEnHoja] = useState(null);
  const panelesDeFiltro = (paneles) => {
    if (!telefono) return paneles;
    return panelesEnHoja && createPortal(paneles, panelesEnHoja);
  };

  // === SELECTION HOOK: multi-select, batch paint ===
  const {
    productosSeleccionados,
    toggleSeleccion,
    seleccionarTodos,
    limpiarSeleccion,
    pintarLote,
  } = useTiendaSelection({
    // "Seleccionar todos" and shift ranges act on the rows shown (closed spoilers hide their variants).
    productos: filasVisibles,
    setProductos,
    cargarStats,
    showToast,
  });

  // === MODALES ===
  const [mostrarModalConfig, setMostrarModalConfig] = useState(false);
  const [productoConfig, setProductoConfig] = useState(null);
  const [configTemp, setConfigTemp] = useState({ recalcular_cuotas_auto: null, markup_adicional_cuotas_custom: null });
  const [mostrarModalInfo, setMostrarModalInfo] = useState(false);
  const [productoInfo, setProductoInfo] = useState(null);
  const [mostrarModalBan, setMostrarModalBan] = useState(false);
  const [productoBan, setProductoBan] = useState(null);
  const [palabraVerificacion, setPalabraVerificacion] = useState('');
  const [palabraObjetivo, setPalabraObjetivo] = useState('');
  const [motivoBan, setMotivoBan] = useState('');

  const user = useAuthStore((state) => state.user);

  // === PERMISOS ===
  // (`puedeVerWebTarjeta` se declara arriba, junto a `puedeGestionarMarkups`,
  //  porque useTiendaData lo consume antes de este punto.)
  const puedeEditarPrecioGremioManual = tienePermiso('tienda.editar_precio_gremio_manual');
  const puedeEditarMarkupSugerido = tienePermiso('productos.gestionar_markups_tienda');
  // The Web Transf. editor (click and W) opens with exactly what its save checks
  // (PATCH /productos/{id}/web-transferencia: `productos.toggle_web_transferencia`).
  const puedeEditarWebTransf = tienePermiso('productos.toggle_web_transferencia');
  const puedeMarcarColor = tienePermiso('productos.marcar_color');
  const puedeMarcarColorLote = tienePermiso('productos.marcar_color_lote');
  const puedeCalcularWebMasivo = tienePermiso('productos.calcular_web_masivo');
  // Nubimetrics' market of a product (PR4): `{ itemId, producto }` while its modal is open. With access to the product's
  // ficha the modal reads its master (EAN, model); otherwise it uses the row.
  const puedeVerMercado = tienePermiso('nubimetrics.ver');
  const [mercadoProducto, setMercadoProducto] = useState(null);
  const abrirMercado = (p) =>
    setMercadoProducto({
      itemId: p.item_id,
      producto: { ean: p.codigo, nombre: p.descripcion, marca: p.marca, stock: p.stock, precioLista: p.precio_lista_ml },
    });
  const puedeEditar =
    tienePermiso('tienda.editar_precio_gremio') ||
    tienePermiso('tienda.editar_precio_web_transf') ||
    tienePermiso('productos.editar_precio_cuotas');

  // === ROW PANEL (new view, S11): the open row, its tab, and which side of the screen an edit started on ===
  const [panelItemId, setPanelItemId] = useState(null);
  const [panelTab, setPanelTab] = useState('precios');
  // The row and the panel show the same prices over one edit state: only the side clicked shows the editor.
  const [edicionEnPanel, setEdicionEnPanel] = useState(false);
  const productoPanel = vistaNueva && panelItemId !== null
    ? productos.find((p) => p.item_id === panelItemId) ?? null
    : null;
  const panelAbierto = Boolean(productoPanel);
  const abrirPanel = useCallback((producto) => setPanelItemId(producto.item_id), []);
  const cerrarPanel = useCallback(() => setPanelItemId(null), []);
  // The previous / next row of the page, keeping the tab; at either end it stays.
  const moverPanel = useCallback((paso) => {
    setPanelItemId((actual) => {
      const index = filasVisibles.findIndex((p) => p.item_id === actual);
      return filasVisibles[index + paso]?.item_id ?? actual;
    });
  }, [filasVisibles]);
  // A row that leaves the list (a filter, another page) closes its panel rather than reopening it if it comes back.
  useEffect(() => {
    if (panelItemId !== null && !loading && !productos.some((p) => p.item_id === panelItemId)) setPanelItemId(null);
  }, [panelItemId, loading, productos]);
  // An edit started from the keyboard is the table's.
  const iniciarEdicionDesdeTecladoEnTabla = useCallback((producto, columna) => {
    setEdicionEnPanel(false);
    return iniciarEdicionDesdeTeclado(producto, columna);
  }, [iniciarEdicionDesdeTeclado]);

  // === KEYBOARD HOOK: navigation, shortcuts, clipboard ===
  const {
    celdaActiva, setCeldaActiva,
    modoNavegacion,
    mostrarShortcutsHelp, setMostrarShortcutsHelp,
    columnasEditables,
  } = useTiendaKeyboard({
    pricing: {
      editandoPrecio, setEditandoPrecio,
      editandoRebate, setEditandoRebate,
      editandoWebTransf, setEditandoWebTransf,
      editandoCuota,
      iniciarEdicionDesdeTeclado: iniciarEdicionDesdeTecladoEnTabla,
      cambiarColorRapido,
      toggleRebateRapido, toggleWebTransfRapido, toggleOutOfCardsRapido,
    },
    selection: { toggleSeleccion },
    data: { productos: filasVisibles, setProductos, cargarStats },
    ui: {
      panelFiltroActivo, setPanelFiltroActivo,
      mostrarFiltrosAvanzados, setMostrarFiltrosAvanzados,
      vistaModoCuotas, setVistaModoCuotas,
      recalcularCuotasAuto, setRecalcularCuotasAuto,
      vistaModoPrecioGremioUSD, setVistaModoPrecioGremioUSD,
      mostrarExportModal, setMostrarExportModal,
      mostrarCalcularWebModal, setMostrarCalcularWebModal,
      mostrarModalConfig, mostrarModalInfo,
      setProductoInfo, setMostrarModalInfo,
      colorDropdownAbierto, setColorDropdownAbierto,
      // The new table's columns replace the fixed Normal/Cuotas maps; null keeps today's table as it is.
      columnasNavegables: vistaNueva ? columnasVistaNueva : null,
      // The new view's row panel: P opens it, Esc closes it, the arrows step it to the previous / next row.
      panelAbierto, abrirPanel, cerrarPanel, moverPanel,
      // The history modal ("📋 Historial de Cambios"): Esc closes it before anything under it.
      auditoriaVisible, setAuditoriaVisible,
      // Ctrl+F: the table find's when it is shown, else the search box (the one shown: each view places it).
      ctrlFAbreBuscarEnTabla: findOn, buscadorRef,
    },
    // `puedeVerWebTarjeta` también acá: decide si la columna Web Tarjeta es
    // navegable, en sintonía con el guard del <th>/<td> más abajo.
    permissions: { puedeEditar, puedeMarcarColor, puedeEditarWebTransf, puedeCalcularWebMasivo, puedeVerWebTarjeta },
    showToast,
  });

  // While the panel is open, it follows the keyboard's active row.
  const filaActivaId = modoNavegacion && celdaActiva ? filasVisibles[celdaActiva.rowIndex]?.item_id ?? null : null;
  useEffect(() => {
    if (filaActivaId !== null) setPanelItemId((actual) => (actual === null ? null : filaActivaId));
  }, [filaActivaId]);

  // Auto-focus en inputs de búsqueda cuando se abren los paneles de filtro
  useEffect(() => {
    if (panelFiltroActivo === 'marcas' || panelFiltroActivo === 'subcategorias') {
      // Pequeño delay para asegurar que el panel esté renderizado
      setTimeout(() => {
        const input = document.querySelector('.dropdown-search input');
        if (input) {
          input.focus();
        }
      }, 100);
    }
  }, [panelFiltroActivo]);

  // Guardar preferencia de recalcular cuotas en localStorage
  useEffect(() => {
    localStorage.setItem('recalcularCuotasAuto', JSON.stringify(recalcularCuotasAuto));
  }, [recalcularCuotasAuto]);

  const handleOrdenar = (columna, event) => {
    const shiftPressed = event?.shiftKey;

    if (!shiftPressed) {
      // Sin Shift: ordenamiento simple (como antes)
      const existente = ordenColumnas.find(o => o.columna === columna);

      if (existente) {
        if (existente.direccion === 'asc') {
          setOrdenColumnas([{ columna, direccion: 'desc' }]);
        } else {
          setOrdenColumnas([]);
        }
      } else {
        setOrdenColumnas([{ columna, direccion: 'asc' }]);
      }
    } else {
      // Con Shift: ordenamiento múltiple
      const existente = ordenColumnas.find(o => o.columna === columna);

      if (existente) {
        if (existente.direccion === 'asc') {
          // Cambiar a descendente
          setOrdenColumnas(
            ordenColumnas.map(o =>
              o.columna === columna ? { ...o, direccion: 'desc' } : o
            )
          );
        } else {
          // Quitar esta columna del ordenamiento
          setOrdenColumnas(ordenColumnas.filter(o => o.columna !== columna));
        }
      } else {
        // Agregar nueva columna al ordenamiento
        setOrdenColumnas([...ordenColumnas, { columna, direccion: 'asc' }]);
      }
    }
  };

  const getIconoOrden = (columna) => {
    const orden = ordenColumnas.find(o => o.columna === columna);
    if (!orden) return '↕';
    return orden.direccion === 'asc' ? '▲' : '▼';
  };

  const getNumeroOrden = (columna) => {
    const index = ordenColumnas.findIndex(o => o.columna === columna);
    return index >= 0 ? index + 1 : null;
  };

  // Los productos ya vienen ordenados desde el backend
  const productosOrdenados = productos;

  // buscar-en-tabla, today's table (no TableShell): bring the marked row into view once it is on the page.
  useEffect(() => {
    if (vistaNueva || markedKey == null) return;
    document.querySelector('.table-tesla tr[data-find-match]')?.scrollIntoView?.({ block: 'center' });
  }, [vistaNueva, markedKey, productos]);

  // Filtrar marcas por búsqueda y por PM seleccionado
  const marcasFiltradas = marcas.filter(m => {
    // Filtrar por búsqueda
    const matchBusqueda = m.toLowerCase().includes(busquedaMarca.toLowerCase());

    // Si hay PMs seleccionados, solo mostrar marcas de esos PMs
    if (marcasPorPM.length > 0) {
      return matchBusqueda && marcasPorPM.includes(m);
    }

    return matchBusqueda;
  });


  const abrirModalBan = (producto) => {
    // Obtener palabras de la descripción (filtrar palabras de más de 3 caracteres)
    const palabras = producto.descripcion
      .split(/\s+/)
      .filter(p => p.length > 3)
      .map(p => p.replace(/[^a-zA-Z0-9áéíóúñÁÉÍÓÚÑ]/g, ''));

    if (palabras.length === 0) {
      showToast('No hay palabras suficientes en la descripción del producto', 'error');
      return;
    }

    // Elegir una palabra aleatoria
    const palabraAleatoria = palabras[Math.floor(Math.random() * palabras.length)];

    setProductoBan(producto);
    setPalabraObjetivo(palabraAleatoria);
    setPalabraVerificacion('');
    setMotivoBan('');
    setMostrarModalBan(true);
  };

  const confirmarBan = async () => {
    // Verificar palabra
    if (palabraVerificacion.toLowerCase() !== palabraObjetivo.toLowerCase()) {
      showToast('La palabra de verificación no coincide', 'error');
      return;
    }

    try {
      await api.post(
        `/producto-banlist`,
        {
          item_ids: productoBan.item_id ? String(productoBan.item_id) : null,
          eans: productoBan.ean || null,
          motivo: motivoBan || 'Sin motivo especificado'
        }
      );

      showToast('Producto agregado a la banlist', 'success');
      setMostrarModalBan(false);
      setProductoBan(null);
      setPalabraVerificacion('');
      setPalabraObjetivo('');
      setMotivoBan('');

      // Recargar productos para reflejar el cambio
      cargarProductos();
    } catch (error) {
      showToast(`Error: ${error.response?.data?.detail || error.message}`, 'error');
    }
  };

  // Modal de configuración individual
  const abrirModalConfig = (producto) => {
    setProductoConfig(producto);
    setConfigTemp({
      recalcular_cuotas_auto: producto.recalcular_cuotas_auto,
      markup_adicional_cuotas_custom: producto.markup_adicional_cuotas_custom ?? ''
    });
    setMostrarModalConfig(true);
  };

  const guardarConfigIndividual = async () => {
    try {

      // Preparar datos: null significa usar global
      const data = {
        recalcular_cuotas_auto: configTemp.recalcular_cuotas_auto === 'null' ? null :
                                configTemp.recalcular_cuotas_auto === 'true' ? true :
                                configTemp.recalcular_cuotas_auto === 'false' ? false : null,
        markup_adicional_cuotas_custom: configTemp.markup_adicional_cuotas_custom === '' ? null :
                                        parseFloat(configTemp.markup_adicional_cuotas_custom)
      };

      await api.patch(
        `/productos/${productoConfig.item_id}/config-cuotas`,
        data
      );

      // Actualizar producto en el estado
      setProductos(prods => prods.map(p =>
        p.item_id === productoConfig.item_id
          ? {
              ...p,
              recalcular_cuotas_auto: data.recalcular_cuotas_auto,
              markup_adicional_cuotas_custom: data.markup_adicional_cuotas_custom
            }
          : p
      ));

      setMostrarModalConfig(false);
      showToast('Configuración actualizada correctamente', 'success');
    } catch (error) {
      showToast('Error al guardar configuración: ' + (error.response?.data?.detail || error.message), 'error');
    }
  };

  // Funciones para aplicar filtros desde las stats
  const aplicarFiltroStat = (filtros) => {
    // Limpiar los filtros que no están siendo aplicados
    if (filtros.stock === undefined) setFiltroStock("todos");
    else setFiltroStock(filtros.stock);

    if (filtros.precio === undefined) setFiltroPrecio("todos");
    else setFiltroPrecio(filtros.precio);

    if (filtros.rebate === undefined) setFiltroRebate(null);
    else setFiltroRebate(filtros.rebate);

    if (filtros.oferta === undefined) setFiltroOferta(null);
    else setFiltroOferta(filtros.oferta);

    if (filtros.markupClasica === undefined) setFiltroMarkupClasica(null);
    else setFiltroMarkupClasica(filtros.markupClasica);

    if (filtros.markupRebate === undefined) setFiltroMarkupRebate(null);
    else setFiltroMarkupRebate(filtros.markupRebate);

    if (filtros.markupOferta === undefined) setFiltroMarkupOferta(null);
    else setFiltroMarkupOferta(filtros.markupOferta);

    if (filtros.markupWebTransf === undefined) setFiltroMarkupWebTransf(null);
    else setFiltroMarkupWebTransf(filtros.markupWebTransf);

    if (filtros.mla === undefined) setFiltroMLA(null);
    else setFiltroMLA(filtros.mla);

    if (filtros.nuevos === undefined) setFiltroNuevos(null);
    else setFiltroNuevos(filtros.nuevos);

    // Limpiar otros filtros avanzados
    if (filtros.webTransf === undefined) setFiltroWebTransfFiltro(null);
    else setFiltroWebTransfFiltro(filtros.webTransf);

    setFiltroOutOfCards(null);

    setPage(1);
  };


  // What the product cells read and call (components/tienda): the same state and `useTiendaPricing` functions for
  // every table that renders them.
  const cellCtx = {
    puedeEditar, puedeMarcarColor, puedeEditarMarkupSugerido, puedeEditarPrecioGremioManual, puedeEditarWebTransf, user,
    editandoMarkupSugerido, setEditandoMarkupSugerido, markupSugeridoTemp, setMarkupSugeridoTemp,
    iniciarEdicionMarkupSugerido, guardarMarkupSugerido,
    editandoPrecioGremio, setEditandoPrecioGremio, modoEdicionGremio, precioGremioTemp, setPrecioGremioTemp,
    guardarPrecioGremio, eliminarPrecioGremioManual, calcularPrecioDesdeMarkup, costoDPorcentaje,
    iniciarEdicionPrecioGremio, vistaModoPrecioGremioUSD, vistaModoPrecioSugeridoUSD, dolarVenta,
    porcentajeTarjetaTn, editandoWebTransf, setEditandoWebTransf, webTransfTemp, setWebTransfTemp,
    guardarWebTransf, iniciarEdicionWebTransf,
    markupWebTarjeta,
    editandoCuota, setEditandoCuota, cuotaTemp, setCuotaTemp, guardarCuota, iniciarEdicionCuota,
    setProductoInfo, setMostrarModalInfo, setProductoSeleccionado, verAuditoria, abrirModalConfig,
    colorDropdownAbierto, setColorDropdownAbierto, cambiarColorProducto, abrirModalBan,
    puedeVerMercado, abrirMercado, recargarPrecios: cargarProductos,
  };

  // The toolbar's controls (S10): the old view lays them out as always, the new one on one toolbar.
  const kpis = kpisTienda(stats, { limpiar: limpiarTodosFiltros, aplicar: aplicarFiltroStat });
  // The phone's "Filtros" badge: the filters set in the URL, the search apart (it is on the bar).
  const filtrosActivos = Object.keys(presetParams).filter((key) => key !== 'search').length;
  const buscador = (size) => (
    <SearchInput
      ref={buscadorRef}
      value={searchInput}
      onChange={(val) => { setSearchInput(val); setPage(1); }}
      placeholder="Buscar productos..."
      size={size}
    />
  );
  const controlesFiltros = (
    <>
      {/* Selectores compactos de Stock y Precio */}
      <select
        value={filtroStock}
        onChange={(e) => { setFiltroStock(e.target.value); setPage(1); }}
        className="filter-select-compact"
        title="Filtrar por stock"
      >
        <option value="todos">Stock</option>
        <option value="con_stock">Con stock</option>
        <option value="sin_stock">Sin stock</option>
      </select>

      <select
        value={filtroPrecio}
        onChange={(e) => { setFiltroPrecio(e.target.value); setPage(1); }}
        className="filter-select-compact"
        title="Filtrar por precio"
      >
        <option value="todos">Precio</option>
        <option value="con_precio">Con precio</option>
        <option value="sin_precio">Sin precio</option>
      </select>

      {/* Botones de filtro */}
      <button
        onClick={() => setPanelFiltroActivo(panelFiltroActivo === 'marcas' ? null : 'marcas')}
        className={`filter-button ${marcasSeleccionadas.length > 0 ? 'active' : ''}`}
      >
        Marcas
        {marcasSeleccionadas.length > 0 && (
          <span className="filter-badge">{marcasSeleccionadas.length}</span>
        )}
      </button>

      <button
        onClick={() => setPanelFiltroActivo(panelFiltroActivo === 'subcategorias' ? null : 'subcategorias')}
        className={`filter-button ${subcategoriasSeleccionadas.length > 0 ? 'active' : ''}`}
      >
        Subcategorías
        {subcategoriasSeleccionadas.length > 0 && (
          <span className="filter-badge">{subcategoriasSeleccionadas.length}</span>
        )}
      </button>

      <button
        onClick={() => setPanelFiltroActivo(panelFiltroActivo === 'pms' ? null : 'pms')}
        className={`filter-button ${pmsSeleccionados.length > 0 ? 'active' : ''}`}
      >
        PM
        {pmsSeleccionados.length > 0 && (
          <span className="filter-badge">{pmsSeleccionados.length}</span>
        )}
      </button>

      <button
        onClick={() => setPanelFiltroActivo(panelFiltroActivo === 'auditoria' ? null : 'auditoria')}
        className={`filter-button ${(filtrosAuditoria.usuarios.length > 0 || filtrosAuditoria.tipos_accion.length > 0 || filtrosAuditoria.fecha_desde || filtrosAuditoria.fecha_hasta) ? 'active' : ''}`}
      >
        Auditoría
        {(filtrosAuditoria.usuarios.length > 0 || filtrosAuditoria.tipos_accion.length > 0) && (
          <span className="filter-badge">
            {filtrosAuditoria.usuarios.length + filtrosAuditoria.tipos_accion.length}
          </span>
        )}
      </button>

      <button
        onClick={() => setMostrarFiltrosAvanzados(!mostrarFiltrosAvanzados)}
        className={`filter-button ${(filtroRebate || filtroOferta || filtroWebTransfFiltro || filtroMarkupClasica || filtroMarkupRebate || filtroMarkupOferta || filtroMarkupWebTransf || filtroOutOfCards || coloresSeleccionados.length > 0 || filtroIngreso) ? 'active' : ''}`}
      >
        Avanzados
        {(filtroRebate || filtroOferta || filtroWebTransfFiltro || filtroMarkupClasica || filtroMarkupRebate || filtroMarkupOferta || filtroMarkupWebTransf || filtroOutOfCards || coloresSeleccionados.length > 0 || filtroIngreso) && (
          <span className="filter-badge">
            {[filtroRebate, filtroOferta, filtroWebTransfFiltro, filtroMarkupClasica, filtroMarkupRebate, filtroMarkupOferta, filtroMarkupWebTransf, filtroOutOfCards, filtroIngreso].filter(Boolean).length + coloresSeleccionados.length}
          </span>
        )}
      </button>

      <button
        onClick={limpiarTodosFiltros}
        className="btn-tesla outline-subtle-danger sm"
        title="Limpiar todos los filtros"
      >
        Limpiar
      </button>
    </>
  );
  const controlesAcciones = (
    <>
      {/* Toggle Precio Gremio ARS/USD */}
      <button
        className="filter-button"
        onClick={() => setVistaModoPrecioGremioUSD(!vistaModoPrecioGremioUSD)}
        title="Alt+D para cambiar"
      >
        {vistaModoPrecioGremioUSD ? '💵 Gremio USD' : '💰 Gremio ARS'}
      </button>

      {/* Toggle Precio Sugerido ARS/USD */}
      <button
        className="filter-button"
        onClick={() => setVistaModoPrecioSugeridoUSD(!vistaModoPrecioSugeridoUSD)}
      >
        <DollarSign size={14} aria-hidden="true" /> {vistaModoPrecioSugeridoUSD ? 'Sugerido USD' : 'Sugerido ARS'}
      </button>

      {/* Auto-recalcular */}
      <button
        onClick={() => setRecalcularCuotasAuto(!recalcularCuotasAuto)}
        className={`btn-tesla outline-subtle-primary sm ${recalcularCuotasAuto ? 'toggle-active' : ''}`}
        title="Alt+R para toggle"
      >
        {recalcularCuotasAuto ? '✓ ' : ''}Auto-recalcular
      </button>

      {/* Separador visual */}
      <div className="filter-separator"></div>

      {/* Botones de Exportar y Calcular */}
      <button
        onClick={() => setMostrarExportModal(true)}
        className="btn-tesla outline-subtle-success sm"
      >
        <svg width="16" height="16" viewBox="0 0 24 24" fill="currentColor"><path d="M19 12v7H5v-7H3v7c0 1.1.9 2 2 2h14c1.1 0 2-.9 2-2v-7h-2zm-6 .67l2.59-2.58L17 11.5l-5 5-5-5 1.41-1.41L11 12.67V3h2z"/></svg>
        Exportar
      </button>

      {puedeCalcularWebMasivo && (
      <button
        onClick={() => setMostrarCalcularWebModal(true)}
        className="btn-tesla outline-subtle-primary sm"
      >
        Calcular Web Transf.
      </button>
      )}

      {tienePermiso('tienda.editar_precio_gremio_manual') && (
      <button
        onClick={eliminarTodosPreciosGremioManuales}
        className="btn-tesla outline-subtle-warning sm"
        title="Eliminar todos los precios gremio manuales y volver al cálculo automático"
      >
        Resetear Precios Gremio
      </button>
      )}
    </>
  );

  // The Notebooks / PCs views filter by component (their facets) and stock; Productos keeps every Tienda filter.
  const filtrosDeLaVista = tipoEquipos ? (
    <FiltrosEquipos
      facetas={catalogo.datos.facetas}
      unidades={Object.fromEntries(catalogo.datos.columnas.filter((c) => c.unidad).map((c) => [c.nombre, c.unidad]))}
      conStock={catalogo.conStock}
      onToggle={catalogo.toggle}
      onConStock={catalogo.setConStock}
      onLimpiar={catalogo.limpiar}
    />
  ) : controlesFiltros;

  // "Vista nueva" and the page size: beside "Mostrando…", or in the phone's filter sheet.
  const vistaYMostrar = (
    <>
      {vistaNueva && (
        <div className={equiposStyles.vistas} role="group" aria-label="Catálogo">
          {VISTAS_EQUIPOS.map(([clave, etiqueta]) => (
            <button
              key={clave}
              type="button"
              aria-pressed={vistaEquipos === clave}
              onClick={() => cambiarVistaEquipos(clave)}
            >
              {etiqueta}
            </button>
          ))}
        </div>
      )}
      <SwitchChip
        label="Vista nueva"
        checked={vistaNueva}
        onChange={(on) => {
          // Turned off from the phone's sheet: the sheet goes with the new view, and is closed if it comes back.
          setHojaFiltros(false);
          cambiarVistaNueva(on);
        }}
        title="Prendida: la tabla nueva. Apagada: la tabla anterior. Tu navegador se acuerda de la elección"
        className="tienda-vista-nueva-switch"
      />

      <div className={`page-size-selector ${phone.wrap}`}>
        <span>Mostrar:</span>
        <select
          aria-label="Mostrar"
          value={pageSize}
          onChange={(e) => {
            setPageSize(Number(e.target.value));
            setPage(1);
          }}
        >
          <option value={50}>50</option>
          <option value={100}>100</option>
          <option value={200}>200</option>
          <option value={500}>500</option>
          <option value={9999}>Todos</option>
        </select>
      </div>
    </>
  );

  return (
    <div className="productos-container">
      {/* Tabs de navegación */}
      <div className={`tabs-container ${phone.slide}`}>
        <button
          className={`tab-button tienda-tab ${tabActivo === 'productos' ? 'tab-active' : ''}`}
          onClick={() => setTabActivo('productos')}
        >
          <Package size={16} aria-hidden="true" />
          Productos
        </button>
        {puedeGestionarMarkups && (
          <button
            className={`tab-button tienda-tab ${tabActivo === 'setup-markups' ? 'tab-active' : ''}`}
            onClick={() => setTabActivo('setup-markups')}
          >
            <Settings size={16} aria-hidden="true" />
            Setup Markups
          </button>
        )}
      </div>

      {tabActivo === 'setup-markups' ? (
        <SetupMarkups />
      ) : (
        <>
      {telefono ? (
        <>
          {!tipoEquipos && <TiendaKpiStrip kpis={kpis} />}
          {/* A phone (S13): the search and "Filtros"; the filters and actions open in a bottom sheet. */}
          <section className={toolbarStyles.toolbar} aria-label="Filtros y acciones">
            <div className={toolbarStyles.buscar}>{buscador('sm')}</div>
            <button
              type="button"
              className={`btn-tesla outline-subtle-primary sm ${toolbarStyles.botonFiltros}`}
              onClick={() => setHojaFiltros(true)}
            >
              <SlidersHorizontal size={14} aria-hidden="true" />
              Filtros
              {filtrosActivos > 0 && <span className="filter-badge">{filtrosActivos}</span>}
            </button>
          </section>
          <PhoneSheet
            open={hojaFiltros}
            title="Filtros y acciones"
            onClose={() => setHojaFiltros(false)}
            footer={(
              <button type="button" className={`btn-tesla primary ${toolbarStyles.hojaVer}`} onClick={() => setHojaFiltros(false)}>
                {tipoEquipos
                  ? `Ver ${catalogo.datos.total.toLocaleString('es-AR')} modelos`
                  : `Ver ${totalProductos.toLocaleString('es-AR')} productos`}
              </button>
            )}
          >
            <div className={toolbarStyles.hojaGrupo} role="group" aria-label="Filtros">{filtrosDeLaVista}</div>
            <div ref={setPanelesEnHoja} className={toolbarStyles.hojaPaneles} />
            <div className={toolbarStyles.hojaGrupo} role="group" aria-label="Acciones">{controlesAcciones}</div>
            <div className={toolbarStyles.hojaGrupo} role="group" aria-label="Vista">{vistaYMostrar}</div>
          </PhoneSheet>
        </>
      ) : vistaNueva ? (
        <>
          {!tipoEquipos && <TiendaKpiStrip kpis={kpis} />}
          <section className={toolbarStyles.toolbar} aria-label="Filtros y acciones">
            <div className={toolbarStyles.buscar}>{buscador('sm')}</div>
            {filtrosDeLaVista}
            {/* Filters on the first line, actions and the table's tools on the second. */}
            <div className={toolbarStyles.salto} aria-hidden="true" />
            {controlesAcciones}
            <button
              type="button"
              className={`btn-tesla outline-subtle-primary sm ${toolbarStyles.ayuda}`}
              onClick={() => setMostrarShortcutsHelp(true)}
              aria-label="Atajos de teclado"
              title="Atajos de teclado (?)"
            >
              <Keyboard size={16} aria-hidden="true" />
            </button>
            {/* Preset / Columnas / Filas finas: TiendaTabla renders them here. */}
            <div ref={setHerramientasTabla} className={toolbarStyles.herramientasTabla} />
          </section>
        </>
      ) : (
        <>
      <div className="stats-grid">
        {kpis.map((kpi) => (
          <StatCard
            key={kpi.id}
            label={kpi.label}
            value={kpi.value}
            color={kpi.color}
            onClick={kpi.onClick}
            subItems={kpi.subItems}
          />
        ))}
      </div>

      <div className="search-bar">
        {buscador()}
      </div>

      <div className="filters-container-modern">
        {/* Todos los filtros en una sola línea compacta */}
        <div className="filters-unified">
          {controlesFiltros}

          {/* Separador visual */}
          <div className="filter-separator"></div>

          {/* Toggle Vista Cuotas: only the old table; in the new one the column picker chooses the columns. */}
          <button
            className="filter-button"
            onClick={() => {
              setVistaModoCuotas(!vistaModoCuotas);
              // Resetear columna activa para evitar ir a columnas ocultas
              if (celdaActiva) {
                setCeldaActiva({ ...celdaActiva, colIndex: 0 });
              }
            }}
            title="Alt+V para cambiar vista"
          >
            {vistaModoCuotas ? '📊 Cuotas' : 'Normal'}
          </button>

          {controlesAcciones}
        </div>
      </div>
        </>
      )}

      {/* The filters' own panels: in place, or inside the phone's filter sheet (S13). */}
      {panelesDeFiltro(
      <>
      {/* Panel compartido de filtros */}
      {panelFiltroActivo && (
          <div className="advanced-filters-panel">
            {/* Contenido de Marcas */}
            {panelFiltroActivo === 'marcas' && (
              <>
                <div className="advanced-filters-header">
                  <h3>Marcas</h3>
                  {marcasSeleccionadas.length > 0 && (
                    <button
                      onClick={() => {
                        setMarcasSeleccionadas([]);
                        setPage(1);
                      }}
                      className="btn-tesla outline-subtle-danger sm"
                    >
                      Limpiar filtros ({marcasSeleccionadas.length})
                    </button>
                  )}
                </div>

                <div className="dropdown-header">
                  <div className="dropdown-search">
                    <input
                      type="text"
                      placeholder="Buscar marca..."
                      value={busquedaMarca}
                      onChange={(e) => setBusquedaMarca(e.target.value)}
                      onFocus={(e) => e.target.select()}
                    />
                    {busquedaMarca && (
                      <button
                        onClick={() => setBusquedaMarca('')}
                        className="dropdown-search-clear"
                        aria-label="Limpiar búsqueda de marca"
                      >
                        ✕
                      </button>
                    )}
                  </div>
                </div>

                <div className="dropdown-content">
                  {marcasFiltradas.map(marca => (
                    <label
                      key={marca}
                      className={`dropdown-item ${marcasSeleccionadas.includes(marca) ? 'selected' : ''}`}
                    >
                      <input
                        type="checkbox"
                        checked={marcasSeleccionadas.includes(marca)}
                        onChange={(e) => {
                          if (e.target.checked) {
                            setMarcasSeleccionadas([...marcasSeleccionadas, marca]);
                          } else {
                            setMarcasSeleccionadas(marcasSeleccionadas.filter(m => m !== marca));
                          }
                          setPage(1);
                        }}
                      />
                      <span>{marca}</span>
                    </label>
                  ))}
                </div>
              </>
            )}

            {/* Contenido de Subcategorías */}
            {panelFiltroActivo === 'subcategorias' && (
              <>
                <div className="advanced-filters-header">
                  <h3>Subcategorías</h3>
                  <div className="dropdown-actions">
                    <button
                      onClick={(e) => {
                        e.stopPropagation();
                        setSubcategoriasSeleccionadas([]);
                        setPage(1);
                      }}
                      className="btn-tesla outline-subtle-danger sm"
                    >
                      Limpiar
                    </button>
                  </div>
                </div>

                <div className="dropdown-header">
                  <div className="dropdown-search">
                    <input
                      type="text"
                      placeholder="Buscar subcategoría..."
                      value={busquedaSubcategoria}
                      onChange={(e) => setBusquedaSubcategoria(e.target.value)}
                      onFocus={(e) => e.target.select()}
                      onClick={(e) => e.stopPropagation()}
                    />
                    {busquedaSubcategoria && (
                      <button
                        onClick={(e) => {
                          e.stopPropagation();
                          setBusquedaSubcategoria('');
                        }}
                        className="dropdown-search-clear"
                        aria-label="Limpiar búsqueda de subcategoría"
                      >
                        ✕
                      </button>
                    )}
                  </div>
                </div>

                <div className="dropdown-content">
                  {(subcategorias || [])
                    .filter(cat =>
                      !busquedaSubcategoria ||
                      cat.nombre.toLowerCase().includes(busquedaSubcategoria.toLowerCase()) ||
                      cat.subcategorias.some(sub => sub.nombre.toLowerCase().includes(busquedaSubcategoria.toLowerCase()))
                    )
                    .map(categoria => {
                      const categoriaCoincide = !busquedaSubcategoria ||
                        categoria.nombre.toLowerCase().includes(busquedaSubcategoria.toLowerCase());

                      let subcatsDeCategoria = categoriaCoincide
                        ? categoria.subcategorias
                        : categoria.subcategorias.filter(sub =>
                            sub.nombre.toLowerCase().includes(busquedaSubcategoria.toLowerCase())
                          );

                      // Si hay PMs seleccionados, filtrar también por subcategorías del PM
                      if (subcategoriasPorPM.length > 0) {
                        subcatsDeCategoria = subcatsDeCategoria.filter(sub =>
                          subcategoriasPorPM.includes(sub.id)
                        );
                      }

                      const todasSeleccionadas = subcatsDeCategoria.length > 0 && subcatsDeCategoria.every(sub =>
                        subcategoriasSeleccionadas.includes(sub.id.toString())
                      );

                      const algunaSeleccionada = subcatsDeCategoria.some(sub =>
                        subcategoriasSeleccionadas.includes(sub.id.toString())
                      );

                      return (
                        <div key={categoria.nombre} className="category-group">
                          <label onClick={(e) => e.stopPropagation()} className="category-header">
                            <input
                              type="checkbox"
                              checked={todasSeleccionadas}
                              ref={input => {
                                if (input) input.indeterminate = algunaSeleccionada && !todasSeleccionadas;
                              }}
                              onChange={(e) => {
                                e.stopPropagation();
                                const subcatIds = subcatsDeCategoria.map(s => s.id.toString());
                                if (todasSeleccionadas) {
                                  setSubcategoriasSeleccionadas(prev =>
                                    prev.filter(id => !subcatIds.includes(id))
                                  );
                                } else {
                                  setSubcategoriasSeleccionadas(prev => {
                                    const nuevas = [...prev];
                                    subcatIds.forEach(id => {
                                      if (!nuevas.includes(id)) {
                                        nuevas.push(id);
                                      }
                                    });
                                    return nuevas;
                                  });
                                }
                                setPage(1);
                              }}
                            />
                            {categoria.nombre}
                            {algunaSeleccionada && (
                              <span className="category-count">
                                {subcatsDeCategoria.filter(sub =>
                                  subcategoriasSeleccionadas.includes(sub.id.toString())
                                ).length}/{subcatsDeCategoria.length}
                              </span>
                            )}
                          </label>

                          {subcatsDeCategoria.map(subcat => (
                            <label
                              key={subcat.id}
                              onClick={(e) => e.stopPropagation()}
                              className={`subcategory-item ${subcategoriasSeleccionadas.includes(subcat.id.toString()) ? 'selected' : ''}`}
                            >
                              <input
                                type="checkbox"
                                checked={subcategoriasSeleccionadas.includes(subcat.id.toString())}
                                onChange={(e) => {
                                  e.stopPropagation();
                                  const subcatId = subcat.id.toString();
                                  if (subcategoriasSeleccionadas.includes(subcatId)) {
                                    setSubcategoriasSeleccionadas(prev => prev.filter(m => m !== subcatId));
                                  } else {
                                    setSubcategoriasSeleccionadas(prev => [...prev, subcatId]);
                                  }
                                  setPage(1);
                                }}
                              />
                              <div>
                                {subcat.nombre}
                                {subcat.grupo_id && (
                                  <span className="subcategory-badge">
                                    G{subcat.grupo_id}
                                  </span>
                                )}
                              </div>
                            </label>
                          ))}
                        </div>
                      );
                    })}
                </div>
              </>
            )}

            {/* Contenido de PMs */}
            {panelFiltroActivo === 'pms' && (
              <>
                <div className="advanced-filters-header">
                  <h3>Product Managers</h3>
                  {pmsSeleccionados.length > 0 && (
                    <button
                      onClick={() => {
                        setPmsSeleccionados([]);
                        setPage(1);
                      }}
                      className="btn-tesla outline-subtle-danger sm"
                    >
                      Limpiar filtros ({pmsSeleccionados.length})
                    </button>
                  )}
                </div>

                <div className="dropdown-content">
                  {pms.map(pm => (
                    <label
                      key={pm.id}
                      className={`dropdown-item ${pmsSeleccionados.includes(pm.id) ? 'selected' : ''}`}
                    >
                      <input
                        type="checkbox"
                        checked={pmsSeleccionados.includes(pm.id)}
                        onChange={(e) => {
                          if (e.target.checked) {
                            setPmsSeleccionados([...pmsSeleccionados, pm.id]);
                          } else {
                            setPmsSeleccionados(pmsSeleccionados.filter(id => id !== pm.id));
                          }
                          setPage(1);
                        }}
                      />
                      <span>{pm.nombre} ({pm.email})</span>
                    </label>
                  ))}
                  {pms.length === 0 && (
                    <div className="empty-state">
                      No hay PMs disponibles
                    </div>
                  )}
                </div>
              </>
            )}

            {/* Contenido de Auditoría */}
            {panelFiltroActivo === 'auditoria' && (
              <>
                <div className="advanced-filters-header">
                  <h3>Filtros de Auditoría</h3>
                  <button
                    onClick={(e) => {
                      e.stopPropagation();
                      setFiltrosAuditoria({
                        usuarios: [],
                        tipos_accion: [],
                        fecha_desde: '',
                        fecha_hasta: ''
                      });
                      setPage(1);
                    }}
                    className="btn-tesla outline-subtle-danger sm"
                  >
                    Limpiar Todo
                  </button>
                </div>

                <div className="dropdown-content with-padding">
                  <div className="audit-section">
                    <div className="audit-section-header">
                      👤 Usuario que modificó
                      {filtrosAuditoria.usuarios.length > 0 && (
                        <span className="audit-section-badge">
                          {filtrosAuditoria.usuarios.length}
                        </span>
                      )}
                    </div>
                    <div className="audit-section-content">
                      {usuarios.map(usuario => (
                        <label
                          key={usuario.id}
                          onClick={(e) => e.stopPropagation()}
                          className={`dropdown-item ${filtrosAuditoria.usuarios.includes(usuario.id) ? 'selected' : ''}`}
                        >
                          <input
                            type="checkbox"
                            checked={filtrosAuditoria.usuarios.includes(usuario.id)}
                            onChange={(e) => {
                              e.stopPropagation();
                              setFiltrosAuditoria(prev => ({
                                ...prev,
                                usuarios: e.target.checked
                                  ? [...prev.usuarios, usuario.id]
                                  : prev.usuarios.filter(u => u !== usuario.id)
                              }));
                              setPage(1);
                            }}
                          />
                          {usuario.nombre}
                        </label>
                      ))}
                    </div>
                  </div>

                  <div className="audit-section">
                    <div className="audit-section-header">
                      ⚡ Tipo de Modificación
                      {filtrosAuditoria.tipos_accion.length > 0 && (
                        <span className="audit-section-badge">
                          {filtrosAuditoria.tipos_accion.length}
                        </span>
                      )}
                    </div>
                    <div className="audit-section-content">
                      {tiposAccion.map(tipo => (
                        <label
                          key={tipo}
                          onClick={(e) => e.stopPropagation()}
                          className={`dropdown-item ${filtrosAuditoria.tipos_accion.includes(tipo) ? 'selected' : ''}`}
                        >
                          <input
                            type="checkbox"
                            checked={filtrosAuditoria.tipos_accion.includes(tipo)}
                            onChange={(e) => {
                              e.stopPropagation();
                              setFiltrosAuditoria(prev => ({
                                ...prev,
                                tipos_accion: e.target.checked
                                  ? [...prev.tipos_accion, tipo]
                                  : prev.tipos_accion.filter(t => t !== tipo)
                              }));
                              setPage(1);
                            }}
                          />
                          {tipo.split('_').map(p => p.charAt(0).toUpperCase() + p.slice(1)).join(' ')}
                        </label>
                      ))}
                    </div>
                  </div>

                  <div className="audit-section">
                    <div className="audit-section-header">
                      📅 Rango de Fechas
                    </div>
                    <div className="audit-section-content">
                      <div className="date-input-group">
                        <label className="date-input-label">Desde</label>
                        <input
                          type="datetime-local"
                          value={filtrosAuditoria.fecha_desde.replace(' ', 'T')}
                          onChange={(e) => {
                            e.stopPropagation();
                            setFiltrosAuditoria(prev => ({
                              ...prev,
                              fecha_desde: e.target.value.replace('T', ' ')
                            }));
                            setPage(1);
                          }}
                          onClick={(e) => e.stopPropagation()}
                          className="date-input"
                        />
                      </div>

                      <div className="date-input-group">
                        <label className="date-input-label">Hasta</label>
                        <input
                          type="datetime-local"
                          value={filtrosAuditoria.fecha_hasta.replace(' ', 'T')}
                          onChange={(e) => {
                            e.stopPropagation();
                            setFiltrosAuditoria(prev => ({
                              ...prev,
                              fecha_hasta: e.target.value.replace('T', ' ')
                            }));
                            setPage(1);
                          }}
                          onClick={(e) => e.stopPropagation()}
                          className="date-input"
                        />
                      </div>
                    </div>
                  </div>
                </div>
              </>
            )}
          </div>
        )}

      {/* Panel de filtros avanzados */}
      {mostrarFiltrosAvanzados && (
        <div className="advanced-filters-panel">
          <div className="advanced-filters-header">
            <h3>Filtros Avanzados</h3>
            <button
              onClick={() => {
                setFiltroRebate(null);
                setFiltroOferta(null);
                setFiltroWebTransfFiltro(null);
                setFiltroTiendaNube(null);
                setFiltroMarkupClasica(null);
                setFiltroMarkupRebate(null);
                setFiltroMarkupOferta(null);
                setFiltroMarkupWebTransf(null);
                setFiltroOutOfCards(null);
                setFiltroMLA(null);
                setFiltroEstadoMLA(null);
                setFiltroNuevos(null);
                setFiltroIngreso(null);
                setIngresoDias(INGRESO_DIAS_DEFAULT);
                setColoresSeleccionados([]);
                setPage(1);
              }}
              className="btn-tesla outline-subtle-danger sm"
            >
              Limpiar Todos
            </button>
          </div>

          <div className="advanced-filters-grid tienda-avanzados">
            {/* Filtros de Presencia */}
            <div className="filter-group">
              <div className="filter-group-title">💰 Filtros de Presencia</div>
              <div className="filter-group-content">
                <div className="filter-item">
                  <label>🎁 Rebate</label>
                  <select
                    value={filtroRebate || 'todos'}
                    onChange={(e) => { setFiltroRebate(e.target.value === 'todos' ? null : e.target.value); setPage(1); }}
                    className="filter-select-compact"
                  >
                    <option value="todos">Todos</option>
                    <option value="con_rebate">Con Rebate</option>
                    <option value="sin_rebate">Sin Rebate</option>
                  </select>
                </div>

                <div className="filter-item">
                  <label>🏷️ Mejor Oferta</label>
                  <select
                    value={filtroOferta || 'todos'}
                    onChange={(e) => { setFiltroOferta(e.target.value === 'todos' ? null : e.target.value); setPage(1); }}
                    className="filter-select-compact"
                  >
                    <option value="todos">Todos</option>
                    <option value="con_oferta">Con Oferta</option>
                    <option value="sin_oferta">Sin Oferta</option>
                  </select>
                </div>

                <div className="filter-item">
                  <label>💳 Web Transferencia</label>
                  <select
                    value={filtroWebTransfFiltro || 'todos'}
                    onChange={(e) => { setFiltroWebTransfFiltro(e.target.value === 'todos' ? null : e.target.value); setPage(1); }}
                    className="filter-select-compact"
                  >
                    <option value="todos">Todos</option>
                    <option value="con_web_transf">Con Web Transf.</option>
                    <option value="sin_web_transf">Sin Web Transf.</option>
                  </select>
                </div>

                <div className="filter-item">
                  <label>🛒 Tienda Nube</label>
                  <select
                    value={filtroTiendaNube || 'todos'}
                    onChange={(e) => { setFiltroTiendaNube(e.target.value === 'todos' ? null : e.target.value); setPage(1); }}
                    className="filter-select-compact"
                  >
                    <option value="todos">Todos</option>
                    <option value="con_descuento">🏷️ Con Descuento</option>
                    <option value="sin_descuento">💵 Sin Descuento</option>
                    <option value="no_publicado">📦 No Publicado</option>
                  </select>
                </div>

                <div className="filter-item">
                  <label>🚫 Out of Cards</label>
                  <select
                    value={filtroOutOfCards || 'todos'}
                    onChange={(e) => { setFiltroOutOfCards(e.target.value === 'todos' ? null : e.target.value); setPage(1); }}
                    className="filter-select-compact"
                  >
                    <option value="todos">Todos</option>
                    <option value="con_out_of_cards">Marcados</option>
                    <option value="sin_out_of_cards">No Marcados</option>
                  </select>
                </div>
              </div>
            </div>

            {/* Filtros de Markup */}
            <div className="filter-group">
              <div className="filter-group-title">📊 Filtros de Markup</div>
              <div className="filter-group-content">
                <div className="filter-item">
                  <label>Markup Clásica</label>
                  <select
                    value={filtroMarkupClasica || 'todos'}
                    onChange={(e) => { setFiltroMarkupClasica(e.target.value === 'todos' ? null : e.target.value); setPage(1); }}
                    className="filter-select-compact"
                  >
                    <option value="todos">Todos</option>
                    <option value="positivo">✅ Positivo</option>
                    <option value="negativo">❌ Negativo</option>
                  </select>
                </div>

                <div className="filter-item">
                  <label>Markup Rebate</label>
                  <select
                    value={filtroMarkupRebate || 'todos'}
                    onChange={(e) => { setFiltroMarkupRebate(e.target.value === 'todos' ? null : e.target.value); setPage(1); }}
                    className="filter-select-compact"
                  >
                    <option value="todos">Todos</option>
                    <option value="positivo">✅ Positivo</option>
                    <option value="negativo">❌ Negativo</option>
                  </select>
                </div>

                <div className="filter-item">
                  <label>Markup Oferta</label>
                  <select
                    value={filtroMarkupOferta || 'todos'}
                    onChange={(e) => { setFiltroMarkupOferta(e.target.value === 'todos' ? null : e.target.value); setPage(1); }}
                    className="filter-select-compact"
                  >
                    <option value="todos">Todos</option>
                    <option value="positivo">✅ Positivo</option>
                    <option value="negativo">❌ Negativo</option>
                  </select>
                </div>

                <div className="filter-item">
                  <label>Markup Web Transf.</label>
                  <select
                    value={filtroMarkupWebTransf || 'todos'}
                    onChange={(e) => { setFiltroMarkupWebTransf(e.target.value === 'todos' ? null : e.target.value); setPage(1); }}
                    className="filter-select-compact"
                  >
                    <option value="todos">Todos</option>
                    <option value="positivo">✅ Positivo</option>
                    <option value="negativo">❌ Negativo</option>
                  </select>
                </div>
              </div>
            </div>

            {/* Filtros de Estado */}
            <div className="filter-group">
              <div className="filter-group-title">📋 Filtros de Estado</div>
              <div className="filter-group-content">
                <div className="filter-item">
                  <label>🔍 MercadoLibre</label>
                  <select
                    value={filtroMLA || 'todos'}
                    onChange={(e) => { setFiltroMLA(e.target.value === 'todos' ? null : e.target.value); setPage(1); }}
                    className="filter-select-compact"
                  >
                    <option value="todos">Todos</option>
                    <option value="con_mla">Con MLA</option>
                    <option value="sin_mla">Sin MLA</option>
                  </select>
                </div>

                <div className="filter-item">
                  <label>📊 Estado MLA</label>
                  <select
                    value={filtroEstadoMLA || 'todos'}
                    onChange={(e) => {
                      const valor = e.target.value === 'todos' ? null : e.target.value;
                      setFiltroEstadoMLA(valor);
                      setPage(1);
                    }}
                    className="filter-select"
                  >
                    <option value="todos">Todos</option>
                    <option value="activa">Activas</option>
                    <option value="pausada">Pausadas</option>
                  </select>
                </div>

                <div className="filter-item">
                  <label>✨ Altas en el ERP</label>
                  <select
                    value={filtroNuevos || 'todos'}
                    onChange={(e) => { setFiltroNuevos(e.target.value === 'todos' ? null : e.target.value); setPage(1); }}
                    className="filter-select-compact"
                  >
                    <option value="todos">Todos</option>
                    <option value="ultimos_7_dias">Últimos 7 días</option>
                  </select>
                </div>

                <div className="filter-item">
                  <label htmlFor="tienda-filtro-ingreso">
                    <PackageCheck size={14} aria-hidden="true" /> Ingresos
                  </label>
                  <select
                    id="tienda-filtro-ingreso"
                    value={filtroIngreso || 'todos'}
                    onChange={(e) => { setFiltroIngreso(e.target.value === 'todos' ? null : e.target.value); setPage(1); }}
                    className="filter-select-compact"
                  >
                    <option value="todos">Todos</option>
                    <option value="nuevos">Nuevos ingresos</option>
                    <option value="reingresos">Reingresos</option>
                  </select>
                  <select
                    aria-label="Período de ingresos"
                    value={String(ingresoDias)}
                    onChange={(e) => { setIngresoDias(Number(e.target.value)); setPage(1); }}
                    className="filter-select-compact"
                  >
                    {opcionesIngresoDias(ingresoDias).map((dias) => (
                      <option key={dias} value={dias}>{dias} días</option>
                    ))}
                  </select>
                </div>
              </div>
            </div>

            {/* Filtros de Color */}
            <div className="filter-group">
              <div className="filter-group-title">🎨 Marcado por Color</div>
              <div className="filter-group-content color-filter-grid">
                {COLORES_DISPONIBLES.map(c => (
                <label
                  key={c.id || 'sin_color'}
                  className="color-checkbox color-checkbox-base"
                  style={{
                    backgroundColor: c.color || 'var(--bg-primary)',
                    border: coloresSeleccionados.includes(c.id === null ? 'sin_color' : c.id) ? '3px solid var(--text-primary)' : '2px solid var(--border-primary)'
                  }}
                  title={c.nombre}
                >
                    <input
                      type="checkbox"
                      checked={coloresSeleccionados.includes(c.id === null ? 'sin_color' : c.id)}
                      onChange={(e) => {
                        const colorValue = c.id === null ? 'sin_color' : c.id;
                        if (e.target.checked) {
                          setColoresSeleccionados([...coloresSeleccionados, colorValue]);
                        } else {
                          setColoresSeleccionados(coloresSeleccionados.filter(color => color !== colorValue));
                        }
                        setPage(1);
                      }}
                      className="hidden"
                    />
                    {coloresSeleccionados.includes(c.id === null ? 'sin_color' : c.id) && <span className="checkbox-icon">✓</span>}
                    {c.id === null && !coloresSeleccionados.includes('sin_color') && <span className="checkbox-icon">🚫</span>}
                  </label>
                ))}
              </div>
            </div>
          </div>
        </div>
      )}
      </>,
      )}

      <div className={vistaNueva ? `results-info ${toolbarStyles.resultados}` : 'results-info'}>
        <div>
          {tipoEquipos
            ? `Mostrando ${catalogo.datos.grupos.length} de ${catalogo.datos.total.toLocaleString('es-AR')} modelos`
            : `Mostrando ${productos.length} de ${totalProductos.toLocaleString('es-AR')} productos`}
          {debouncedSearch && ` (filtrado por "${debouncedSearch}")`}
        </div>

        {/* On a phone they live in the filter sheet (S13): the cards start right under "Mostrando". */}
        {!telefono && vistaYMostrar}
      </div>

      {findOn && (
        <div className="tienda-find-bar">
          <TableFind find={find} />
        </div>
      )}

      {/* The new table brings its own scroller (TableShell): its wrapper must not scroll too. It stays mounted while
          the rows load (it shows its own "Cargando..."), so its saved columns and presets are asked once. */}
      <div
        className={vistaNueva ? 'tienda-tabla-nueva-container' : 'table-container-tesla'}
        onClickCapture={vistaNueva ? (e) => {
          // Which side an edit starts on: a click in the panel, or on a price cell of the table.
          if (e.target.closest?.('[data-split-panel]')) setEdicionEnPanel(true);
          else if (e.target.closest?.('.tienda-nav-cell')) setEdicionEnPanel(false);
        } : undefined}
      >
        {vistaNueva && (
          <TiendaTabla
            productos={filasEquipos ?? productosOrdenados}
            loading={loading || (Boolean(tipoEquipos) && catalogo.loading)}
            equipos={tipoEquipos ? { columnas: catalogo.datos.columnas, onAlternar: alternarSpoiler } : null}
            ordenColumnas={ordenColumnas}
            onOrdenar={handleOrdenar}
            panel={productoPanel && (
              <TiendaPanel
                producto={productoPanel}
                ctx={edicionEnPanel ? cellCtx : sinEdicionDe(cellCtx, productoPanel.item_id)}
                tab={panelTab}
                onTabChange={setPanelTab}
                onClose={cerrarPanel}
                puedeVerWebTarjeta={puedeVerWebTarjeta}
                puedeVerPublicaciones={tienePermiso('productos.ver_info_mercadolibre')}
                subcategorias={subcategorias}
              />
            )}
            filaPanel={productoPanel?.item_id}
            onAbrirFila={abrirPanel}
            markedKey={markedKey}
            ctx={{
              ...(productoPanel && edicionEnPanel ? sinEdicionDe(cellCtx, productoPanel.item_id) : cellCtx),
              productosSeleccionados, seleccionarTodos, toggleSeleccion,
              puedeVerWebTarjeta,
              puedeVerCostos,
              navegacion: modoNavegacion && celdaActiva
                ? { itemId: filasVisibles[celdaActiva.rowIndex]?.item_id, columna: columnasEditables[celdaActiva.colIndex] }
                : null,
            }}
            presetParams={presetParams}
            aplicarPresetParams={aplicarPresetParams}
            puedeCompartirPresets={tienePermiso('tienda.presets_compartidos')}
            onColumnasNavegables={setColumnasVistaNueva}
            onPresetPendiente={setPresetPendiente}
            herramientasEn={herramientasTabla}
            telefono={telefono}
          />
        )}
        {loading ? (
          !vistaNueva && <div className="loading">Cargando...</div>
        ) : (
          <>
            {!vistaNueva && (
            <PhoneTable fixed={3}>
              <table className="table-tesla striped">
                <thead className="table-tesla-head">
                  <tr>
                    <th className="w-40 text-center">
                      <input
                        type="checkbox"
                        checked={productosSeleccionados.size === productos.length && productos.length > 0}
                        onChange={seleccionarTodos}
                        className="cursor-pointer"
                      />
                    </th>
                    <th onClick={(e) => handleOrdenar('codigo', e)}>
                      Código {getIconoOrden('codigo')} {getNumeroOrden('codigo') && <span>{getNumeroOrden('codigo')}</span>}
                    </th>
                    <th onClick={(e) => handleOrdenar('descripcion', e)}>
                      Descripción {getIconoOrden('descripcion')} {getNumeroOrden('descripcion') && <span>{getNumeroOrden('descripcion')}</span>}
                    </th>
                    <th onClick={(e) => handleOrdenar('marca', e)}>
                      Marca {getIconoOrden('marca')} {getNumeroOrden('marca') && <span>{getNumeroOrden('marca')}</span>}
                    </th>
                    <th className="tienda-stock-cell" onClick={(e) => handleOrdenar('stock', e)}>
                      Stock {getIconoOrden('stock')} {getNumeroOrden('stock') && <span>{getNumeroOrden('stock')}</span>}
                    </th>
                    {puedeVerCostos ? (
                      <th onClick={(e) => handleOrdenar('costo', e)}>
                        Costo {getIconoOrden('costo')} {getNumeroOrden('costo') && <span>{getNumeroOrden('costo')}</span>}
                      </th>
                    ) : (
                      <th>Costo</th>
                    )}
                    <th onClick={(e) => handleOrdenar('costo_si', e)}>
                      Costo SI {getIconoOrden('costo_si')} {getNumeroOrden('costo_si') && <span>{getNumeroOrden('costo_si')}</span>}
                    </th>
                    <th onClick={(e) => handleOrdenar('precio_clasica', e)}>
                      Precio Clásica {getIconoOrden('precio_clasica')} {getNumeroOrden('precio_clasica') && <span>{getNumeroOrden('precio_clasica')}</span>}
                    </th>

                    {!vistaModoCuotas ? (
                      <>
                        <th onClick={(e) => handleOrdenar('precio_sugerido', e)}>
                          Precio Sugerido {enDolares(vistaModoPrecioSugeridoUSD, dolarVenta) ? 'USD' : 'ARS'} {getIconoOrden('precio_sugerido')} {getNumeroOrden('precio_sugerido') && <span>{getNumeroOrden('precio_sugerido')}</span>}
                        </th>
                        <th onClick={(e) => handleOrdenar('precio_gremio', e)}>
                          Precio Gremio {vistaModoPrecioGremioUSD ? 'USD' : 'ARS'} {getIconoOrden('precio_gremio')} {getNumeroOrden('precio_gremio') && <span>{getNumeroOrden('precio_gremio')}</span>}
                        </th>
                        <th onClick={(e) => handleOrdenar('web_transf', e)}>
                          Web Transf. {getIconoOrden('web_transf')} {getNumeroOrden('web_transf') && <span>{getNumeroOrden('web_transf')}</span>}
                        </th>
                        {/* Mismo guard que el <td> de Web Tarjeta en el body:
                            si se cambia uno hay que cambiar el otro o las
                            columnas se desalinean. */}
                        {puedeVerWebTarjeta && (
                          <th onClick={(e) => handleOrdenar('web_tarjeta', e)}>
                            Web Tarjeta {getIconoOrden('web_tarjeta')} {getNumeroOrden('web_tarjeta') && <span>{getNumeroOrden('web_tarjeta')}</span>}
                          </th>
                        )}
                      </>
                    ) : (
                      <>
                        <th onClick={(e) => handleOrdenar('precio_3_cuotas', e)}>
                          3 Cuotas {getIconoOrden('precio_3_cuotas')} {getNumeroOrden('precio_3_cuotas') && <span>{getNumeroOrden('precio_3_cuotas')}</span>}
                        </th>
                        <th onClick={(e) => handleOrdenar('precio_6_cuotas', e)}>
                          6 Cuotas {getIconoOrden('precio_6_cuotas')} {getNumeroOrden('precio_6_cuotas') && <span>{getNumeroOrden('precio_6_cuotas')}</span>}
                        </th>
                        <th onClick={(e) => handleOrdenar('precio_9_cuotas', e)}>
                          9 Cuotas {getIconoOrden('precio_9_cuotas')} {getNumeroOrden('precio_9_cuotas') && <span>{getNumeroOrden('precio_9_cuotas')}</span>}
                        </th>
                        <th onClick={(e) => handleOrdenar('precio_12_cuotas', e)}>
                          12 Cuotas {getIconoOrden('precio_12_cuotas')} {getNumeroOrden('precio_12_cuotas') && <span>{getNumeroOrden('precio_12_cuotas')}</span>}
                        </th>
                      </>
                    )}

                    <th>Acciones</th>
                  </tr>
                </thead>
                <tbody className="table-tesla-body">
                  {productosOrdenados.map((p, rowIndex) => {
                    const isRowActive = modoNavegacion && celdaActiva?.rowIndex === rowIndex;
                    const colorClass = p.color_marcado_tienda ? `row-color-${p.color_marcado_tienda}` : '';
                    return (
                    <tr
                      key={p.item_id}
                      className={`${colorClass} ${p.color_marcado_tienda ? 'row-colored' : ''} ${isRowActive ? 'keyboard-row-active' : ''}`}
                      data-find-match={markedKey === String(p.item_id) || undefined}
                    >
                      <td className="text-center">
                        <input
                          type="checkbox"
                          checked={productosSeleccionados.has(p.item_id)}
                          onChange={(e) => toggleSeleccion(p.item_id, e.shiftKey)}
                          onClick={(e) => e.stopPropagation()}
                          className="cursor-pointer"
                        />
                      </td>
                      <td>{p.codigo}</td>
                      <td>
                        <DescripcionCell p={p} />
                      </td>
                      <td>{p.marca}</td>
                      <td className="tienda-stock-cell"><StockConOc stock={p.stock} ocPendiente={p.oc_pendiente} /></td>
                      <td>
                        <CostoListaCell p={p} />
                      </td>
                      <td>
                        <CostoSiListaCell p={p} />
                      </td>
                      <td className={isRowActive && celdaActiva?.colIndex === 0 ? 'keyboard-cell-active' : ''}>
                        <ClasicaCell p={p} />
                      </td>

                      {/* Vista Normal: Sugerido, Gremio, Web Transf, Web Tarjeta */}
                      {!vistaModoCuotas ? (
                        <>
                      <td className={isRowActive && celdaActiva?.colIndex === 1 ? 'keyboard-cell-active' : ''} data-tap={puedeEditarMarkupSugerido ? '' : undefined}>
                        <SugeridoCell p={p} ctx={cellCtx} />
                      </td>
                      <td className={isRowActive && celdaActiva?.colIndex === 2 ? 'keyboard-cell-active' : ''} data-tap={puedeEditarPrecioGremioManual ? '' : undefined}>
                        <GremioCell p={p} ctx={cellCtx} />
                      </td>
                      <td className={isRowActive && celdaActiva?.colIndex === 3 ? 'keyboard-cell-active' : ''} data-tap={puedeEditarWebTransf ? '' : undefined}>
                        <WebTransfCell p={p} ctx={cellCtx} />
                      </td>
                      {/* Mismo guard que el <th> de Web Tarjeta en el header:
                          si se cambia uno hay que cambiar el otro o las
                          columnas se desalinean. */}
                      {puedeVerWebTarjeta && (
                      <td className={isRowActive && celdaActiva?.colIndex === 4 ? 'keyboard-cell-active' : ''}>
                        <WebTarjetaCell p={p} ctx={cellCtx} />
                      </td>
                      )}
                      </>
                      ) : (
                        /* Vista Cuotas: 3, 6, 9, 12 cuotas */
                        <>
                          <td className={isRowActive && celdaActiva?.colIndex === 1 ? 'keyboard-cell-active' : ''} data-tap={puedeEditar ? '' : undefined}>
                            <CuotaCell p={p} ctx={cellCtx} cuotas="3" />
                          </td>
                          <td className={isRowActive && celdaActiva?.colIndex === 2 ? 'keyboard-cell-active' : ''} data-tap={puedeEditar ? '' : undefined}>
                            <CuotaCell p={p} ctx={cellCtx} cuotas="6" />
                          </td>
                          <td className={isRowActive && celdaActiva?.colIndex === 3 ? 'keyboard-cell-active' : ''} data-tap={puedeEditar ? '' : undefined}>
                            <CuotaCell p={p} ctx={cellCtx} cuotas="9" />
                          </td>
                          <td className={isRowActive && celdaActiva?.colIndex === 4 ? 'keyboard-cell-active' : ''} data-tap={puedeEditar ? '' : undefined}>
                            <CuotaCell p={p} ctx={cellCtx} cuotas="12" />
                          </td>
                        </>
                      )}

                      <td className="table-actions">
                        <AccionesCell p={p} ctx={cellCtx} />
                      </td>
                    </tr>
                    );
                  })}
                </tbody>
              </table>
            </PhoneTable>
            )}

{auditoriaVisible && (
              <div className="modal-overlay">
                <div className="modal-content modal-auditoria">
                  <div className="modal-header">
                    <h2>📋 Historial de Cambios</h2>
                    <button onClick={() => setAuditoriaVisible(false)} className="modal-close">
                      Cerrar
                    </button>
                  </div>

                  <HistorialCambios datos={auditoriaData} />
                </div>
              </div>
            )}

            <div className="pagination">
              <button
                onClick={() => setPage(p => Math.max(1, p - 1))}
                disabled={page === 1}
                className="btn-tesla outline-subtle-primary"
              >
                <svg width="16" height="16" viewBox="0 0 24 24" fill="currentColor" className="mr-4">
                  <path d="M15.41 7.41L14 6l-6 6 6 6 1.41-1.41L10.83 12z"/>
                </svg>
                Anterior
              </button>
              <span className="pagination-info">Página {page} {tipoEquipos ? `de ${Math.max(1, Math.ceil(catalogo.datos.total / GRUPOS_POR_PAGINA))}` : totalProductos > 0 && productos.length > 0 && `(${((page - 1) * pageSize + 1).toLocaleString('es-AR')} - ${((page - 1) * pageSize + productos.length).toLocaleString('es-AR')} de ${totalProductos.toLocaleString('es-AR')})`}</span>
              <button
                onClick={() => setPage(p => p + 1)}
                disabled={tipoEquipos ? page * GRUPOS_POR_PAGINA >= catalogo.datos.total : productos.length < pageSize}
                className="btn-tesla outline-subtle-primary"
              >
                Siguiente
                <svg width="16" height="16" viewBox="0 0 24 24" fill="currentColor" className="ml-4">
                  <path d="M10 6L8.59 7.41 13.17 12l-4.58 4.59L10 18l6-6z"/>
                </svg>
              </button>
            </div>
          </>
        )}
      </div>

      <PricingModalTesla
        isOpen={!!productoSeleccionado}
        producto={productoSeleccionado}
        onClose={() => setProductoSeleccionado(null)}
        onSave={() => {
          setProductoSeleccionado(null);
          cargarProductos();
          cargarStats();
        }}
      />

      {mercadoProducto && (
        <MercadoModal
          itemId={mercadoProducto.itemId}
          producto={mercadoProducto.producto}
          leerMaestro={tienePermiso('productos.ver')}
          onClose={() => setMercadoProducto(null)}
        />
      )}
      {mostrarModalInfo && (
        <ModalInfoProducto
          isOpen={mostrarModalInfo}
          onClose={() => {
            setMostrarModalInfo(false);
            setProductoInfo(null);
          }}
          itemId={productoInfo}
        />
      )}

      {mostrarCalcularWebModal && (
        <CalcularWebModal
          onClose={() => setMostrarCalcularWebModal(false)}
          onSuccess={() => {
            cargarProductos();
            cargarStats();
          }}
          filtrosActivos={{
            // The backend applies the Tienda list's own filters: the run covers exactly what the list shows.
            vista: 'tienda',
            search: debouncedSearch,
            con_stock: filtroStock === 'con_stock' ? true : filtroStock === 'sin_stock' ? false : null,
            con_precio: filtroPrecio === 'con_precio' ? true : filtroPrecio === 'sin_precio' ? false : null,
            marcas: marcasSeleccionadas,
            subcategorias: subcategoriasSeleccionadas,
            pmsSeleccionados,
            filtroRebate,
            filtroOferta,
            // The modals read `filtroWebTransf` and `filtroTiendaNube`: under any other name they work over more
            // products than the list shows.
            filtroWebTransf: filtroWebTransfFiltro,
            filtroTiendaNube,
            filtroMarkupClasica,
            filtroMarkupRebate,
            filtroMarkupOferta,
            filtroMarkupWebTransf,
            filtroOutOfCards,
            filtroMLA,
            filtroEstadoMLA,
            filtroNuevos,
            filtroIngreso,
            ingresoDias,
            coloresSeleccionados,
            audit_usuarios: filtrosAuditoria.usuarios,
            audit_tipos_accion: filtrosAuditoria.tipos_accion,
            audit_fecha_desde: filtrosAuditoria.fecha_desde,
            audit_fecha_hasta: filtrosAuditoria.fecha_hasta
          }}
          showToast={showToast}
        />
      )}

      {mostrarExportModal && (
        <ExportModal
          onClose={() => setMostrarExportModal(false)}
          filtrosActivos={{
            search: debouncedSearch,
            con_stock: filtroStock === 'con_stock' ? true : filtroStock === 'sin_stock' ? false : null,
            con_precio: filtroPrecio === 'con_precio' ? true : filtroPrecio === 'sin_precio' ? false : null,
            marcas: marcasSeleccionadas,
            subcategorias: subcategoriasSeleccionadas,
            pmsSeleccionados,
            filtroRebate,
            filtroOferta,
            filtroWebTransf: filtroWebTransfFiltro,
            filtroTiendaNube,
            filtroMarkupClasica,
            filtroMarkupRebate,
            filtroMarkupOferta,
            filtroMarkupWebTransf,
            filtroOutOfCards,
            filtroMLA,
            filtroEstadoMLA,
            filtroNuevos,
            filtroIngreso,
            ingresoDias,
            coloresSeleccionados,
            audit_usuarios: filtrosAuditoria.usuarios,
            audit_tipos_accion: filtrosAuditoria.tipos_accion,
            audit_fecha_desde: filtrosAuditoria.fecha_desde,
            audit_fecha_hasta: filtrosAuditoria.fecha_hasta
          }}
          showToast={showToast}
          esTienda={true}
        />
      )}

      {/* Modal de confirmación de ban */}
      {mostrarModalBan && productoBan && (
        <div className="modal-ban-overlay">
          <div className="modal-ban-content">
            <h2 className="modal-ban-title">⚠️ Confirmar Ban</h2>

            <div className="modal-ban-info">
              <p><strong>Producto:</strong> {productoBan.codigo}</p>
              <p><strong>Descripción:</strong> {productoBan.descripcion}</p>
              <p><strong>Item ID:</strong> {productoBan.item_id}</p>
              {productoBan.ean && <p><strong>EAN:</strong> {productoBan.ean}</p>}
            </div>

            <div className="modal-ban-warning">
              <p>Para confirmar, escribe la siguiente palabra:</p>
              <p className="modal-ban-word">{palabraObjetivo}</p>
            </div>

            <div className="modal-ban-field">
              <label>Palabra de verificación:</label>
              <input
                type="text"
                value={palabraVerificacion}
                onChange={(e) => setPalabraVerificacion(e.target.value)}
                placeholder="Escribe la palabra aquí"
                className="modal-ban-input"
                autoFocus
              />
            </div>

            <div className="modal-ban-field">
              <label>Motivo (opcional):</label>
              <textarea
                value={motivoBan}
                onChange={(e) => setMotivoBan(e.target.value)}
                placeholder="Razón por la cual se banea este producto"
                className="modal-ban-textarea"
              />
            </div>

            <div className="modal-ban-actions">
              <button
                onClick={() => {
                  setMostrarModalBan(false);
                  setProductoBan(null);
                  setPalabraVerificacion('');
                  setPalabraObjetivo('');
                  setMotivoBan('');
                }}
                className="modal-ban-btn-cancel"
              >
                Cancelar
              </button>
              <button
                onClick={confirmarBan}
                className="modal-ban-btn-confirm"
              >
                Confirmar Ban
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Barra de acciones flotante para selección múltiple */}
      {productosSeleccionados.size > 0 && (
        <div className="selection-bar">
          <span className="selection-bar-count">
            {productosSeleccionados.size} producto{productosSeleccionados.size !== 1 ? 's' : ''} seleccionado{productosSeleccionados.size !== 1 ? 's' : ''}
          </span>
          {puedeMarcarColorLote && (
          <div className="selection-bar-colors">
            {COLORES_DISPONIBLES.map(c => (
              <button
                key={c.id}
                onClick={() => pintarLote(c.id)}
                className="selection-bar-color-btn"
                style={{ backgroundColor: c.color || 'var(--bg-secondary)' }}
                title={c.nombre}
                aria-label={`Pintar lote como ${c.nombre}`}
              >
                {!c.id && '✕'}
              </button>
            ))}
          </div>
          )}
          <button
            onClick={limpiarSeleccion}
            className="selection-bar-btn selection-bar-btn-cancel"
            aria-label="Cancelar selección"
          >
            Cancelar
          </button>
        </div>
      )}

      {/* Modal de configuración individual */}
      {mostrarModalConfig && productoConfig && (
        <div className="shortcuts-modal-overlay" onClick={() => setMostrarModalConfig(false)}>
          <div className="shortcuts-modal max-w-500" onClick={(e) => e.stopPropagation()}>
            <div className="shortcuts-header">
              <h2>⚙️ Configuración de Cuotas</h2>
              <button onClick={() => setMostrarModalConfig(false)} className="close-btn">✕</button>
            </div>
            <div className="p-20">
              <h3 className="mb-10">{productoConfig.descripcion}</h3>
              <p className="text-secondary mb-20 text-14">
                Código: {productoConfig.codigo} | Marca: {productoConfig.marca}
              </p>

              <div className="mb-20">
                <label className="label-bold-block">
                  Recalcular cuotas automáticamente:
                </label>
                <select
                  value={configTemp.recalcular_cuotas_auto === null ? 'null' : configTemp.recalcular_cuotas_auto.toString()}
                  onChange={(e) => setConfigTemp({ ...configTemp, recalcular_cuotas_auto: e.target.value })}
                  className="form-select"
                >
                  <option value="null">Usar configuración global ({recalcularCuotasAuto ? 'Sí' : 'No'})</option>
                  <option value="true">Siempre recalcular</option>
                  <option value="false">Nunca recalcular</option>
                </select>
              </div>

              <div className="mb-20">
                <label className="label-bold-block">
                  Markup adicional para cuotas (%):
                </label>
                <input
                  type="number"
                  min="0"
                  max="100"
                  step="0.1"
                  value={configTemp.markup_adicional_cuotas_custom}
                  onChange={(e) => setConfigTemp({ ...configTemp, markup_adicional_cuotas_custom: e.target.value })}
                  onFocus={(e) => e.target.select()}
                  placeholder="Dejar vacío para usar configuración global"
                  className="form-input"
                />
                <p className="text-12 text-secondary mt-5">
                  Dejar vacío para usar la configuración global
                </p>
              </div>

              <div className="flex gap-10 justify-end">
                <button
                  onClick={() => setMostrarModalConfig(false)}
                  className="btn-neutral"
                >
                  Cancelar
                </button>
                <button
                  onClick={guardarConfigIndividual}
                  className="btn-primary-solid font-bold"
                >
                  Guardar
                </button>
              </div>
            </div>
          </div>
        </div>
      )}

      {/* Modal de ayuda de shortcuts */}
      {mostrarShortcutsHelp && (
        <div className="shortcuts-modal-overlay" onClick={() => setMostrarShortcutsHelp(false)}>
          <div className="shortcuts-modal" onClick={(e) => e.stopPropagation()}>
            <div className="shortcuts-header">
              <h2>⌨️ Atajos de Teclado</h2>
              <button onClick={() => setMostrarShortcutsHelp(false)} className="close-btn">✕</button>
            </div>
            <div className="shortcuts-content">
              <div className="shortcuts-section">
                <h3>Navegación en Tabla</h3>
                <div className="shortcut-item">
                  <kbd>Enter</kbd>
                  <span>Activar modo navegación</span>
                </div>
                <div className="shortcut-item">
                  <kbd>↑</kbd> <kbd>↓</kbd> <kbd>←</kbd> <kbd>→</kbd>
                  <span>
                    Navegar por las celdas de precio (en la vista nueva, las columnas que se ven, en su orden)
                  </span>
                </div>
                <div className="shortcut-item">
                  <kbd>Shift</kbd> + <kbd>↑</kbd> <kbd>↓</kbd>
                  <span>Extender la selección a la fila de arriba o de abajo</span>
                </div>
                <div className="shortcut-item">
                  <kbd>Re Pág</kbd> (PageUp)
                  <span>Subir 10 filas</span>
                </div>
                <div className="shortcut-item">
                  <kbd>Av Pág</kbd> (PageDown)
                  <span>Bajar 10 filas</span>
                </div>
                <div className="shortcut-item">
                  <kbd>Home</kbd>
                  <span>Ir a primera columna</span>
                </div>
                <div className="shortcut-item">
                  <kbd>End</kbd>
                  <span>Ir a última columna</span>
                </div>
                <div className="shortcut-item">
                  <kbd>Enter</kbd> o <kbd>Espacio</kbd>
                  <span>Editar celda activa</span>
                </div>
                <div className="shortcut-item">
                  <kbd>Tab</kbd> (en edición)
                  <span>Navegar entre campos del formulario</span>
                </div>
                <div className="shortcut-item">
                  <kbd>Esc</kbd>
                  <span>Salir de edición (mantiene navegación)</span>
                </div>
              </div>

              {vistaNueva && (
                <div className="shortcuts-section">
                  <h3>Panel del producto (vista nueva)</h3>
                  <div className="shortcut-item">
                    <kbd>P</kbd>
                    <span>Abrir o cerrar el panel de la fila activa (también con un clic en la fila)</span>
                  </div>
                  <div className="shortcut-item">
                    <kbd>↑</kbd> <kbd>↓</kbd>
                    <span>Con el panel abierto: producto anterior o siguiente</span>
                  </div>
                  <div className="shortcut-item">
                    <kbd>Esc</kbd>
                    <span>Cerrar el panel (mantiene navegación)</span>
                  </div>
                </div>
              )}

              <div className="shortcuts-section">
                <h3>Acciones Rápidas (en fila activa)</h3>
                <div className="shortcut-item">
                  <kbd>Ctrl</kbd>+<kbd>I</kbd>
                  <span>Ver información detallada del producto</span>
                </div>
                <div className="shortcut-item">
                  <kbd>0</kbd>-<kbd>7</kbd>
                  <span>Asignar color (0=Sin color, 1=Rojo, 2=Naranja, 3=Amarillo, 4=Verde, 5=Azul, 6=Púrpura, 7=Gris)</span>
                </div>
                <div className="shortcut-item">
                  <kbd>R</kbd>
                  <span>Toggle Rebate ON/OFF</span>
                </div>
                <div className="shortcut-item">
                  <kbd>W</kbd>
                  <span>Toggle Web Transferencia ON/OFF</span>
                </div>
                <div className="shortcut-item">
                  <kbd>O</kbd>
                  <span>Toggle Out of Cards</span>
                </div>
                <div className="shortcut-item">
                  <kbd>Ctrl</kbd>+<kbd>F1</kbd> o <kbd>Ctrl</kbd>+<kbd>Shift</kbd>+<kbd>1</kbd>
                  <span>Copiar código del producto</span>
                </div>
                <div className="shortcut-item">
                  <kbd>Ctrl</kbd>+<kbd>F2</kbd> o <kbd>Ctrl</kbd>+<kbd>Shift</kbd>+<kbd>2</kbd>
                  <span>Copiar primer enlace ML</span>
                </div>
                <div className="shortcut-item">
                  <kbd>Ctrl</kbd>+<kbd>F3</kbd> o <kbd>Ctrl</kbd>+<kbd>Shift</kbd>+<kbd>3</kbd>
                  <span>Copiar segundo enlace ML</span>
                </div>
              </div>

              <div className="shortcuts-section">
                <h3>Filtros</h3>
                <div className="shortcut-item">
                  <kbd>Ctrl</kbd> + <kbd>F</kbd>
                  <span>Buscar en la tabla (en Notebooks y PCs, buscar productos)</span>
                </div>
                <div className="shortcut-item">
                  <kbd>Alt</kbd> + <kbd>M</kbd>
                  <span>Toggle filtro Marcas</span>
                </div>
                <div className="shortcut-item">
                  <kbd>Alt</kbd> + <kbd>S</kbd>
                  <span>Toggle filtro Subcategorías</span>
                </div>
                <div className="shortcut-item">
                  <kbd>Alt</kbd> + <kbd>P</kbd>
                  <span>Toggle filtro PMs</span>
                </div>
                <div className="shortcut-item">
                  <kbd>Alt</kbd> + <kbd>C</kbd>
                  <span>Toggle filtros avanzados</span>
                </div>
                <div className="shortcut-item">
                  <kbd>Alt</kbd> + <kbd>A</kbd>
                  <span>Toggle filtro Auditoría</span>
                </div>
                <div className="shortcut-item">
                  <kbd>Alt</kbd> + <kbd>F</kbd>
                  <span>Toggle filtros avanzados</span>
                </div>
              </div>

              <div className="shortcuts-section">
                <h3>🔍 Búsqueda</h3>
                <div className="shortcut-item">
                  <kbd>texto</kbd>
                  <span>Busca el texto en el código, descripción o marca del producto</span>
                </div>
              </div>

              <div className="shortcuts-section">
                <h3>Acciones Globales</h3>
                <div className="shortcut-item">
                  <kbd>Ctrl</kbd> + <kbd>E</kbd>
                  <span>Abrir modal de exportar</span>
                </div>
                <div className="shortcut-item">
                  <kbd>Ctrl</kbd> + <kbd>K</kbd>
                  <span>Calcular Web Transferencia masivo</span>
                </div>
                <div className="shortcut-item">
                  <kbd>Alt</kbd> + <kbd>V</kbd>
                  <span>Toggle Vista Normal / Vista Cuotas (tabla anterior; en la vista nueva, con Columnas)</span>
                </div>
                <div className="shortcut-item">
                  <kbd>Alt</kbd> + <kbd>D</kbd>
                  <span>Toggle Precio Gremio ARS / USD</span>
                </div>
                <div className="shortcut-item">
                  <kbd>Alt</kbd> + <kbd>R</kbd>
                  <span>Toggle Auto-recalcular cuotas</span>
                </div>
                <div className="shortcut-item">
                  <kbd>?</kbd>
                  <span>Mostrar/ocultar esta ayuda</span>
                </div>
              </div>
            </div>
          </div>
        </div>
      )}

      {/* Indicador de modo navegación */}
      {modoNavegacion && (
        <div className="navigation-indicator">
          ⌨️ Modo Navegación Activo - Presiona <kbd>Esc</kbd> para salir o <kbd>?</kbd> para ayuda
        </div>
      )}

      {/* Toast notification */}
      <Toast toast={toast} onClose={hideToast} />
      </>
      )}
    </div>
      );
    }
