import { useState, useEffect } from 'react';
import { useSearchParams } from 'react-router-dom';
import { useDebounce } from './useDebounce';
import {
  INGRESO_DIAS_DEFAULT, INGRESO_TIPOS, ingresoParams, leerIngresoDias,
} from '../components/exportFilterParams';

// The URL params of Tienda's filters: what a link carries and what a preset of the new view keeps (vista `tienda`).
export const TIENDA_PRESET_PARAMS = [
  'search', 'stock', 'precio', 'marcas', 'subcats', 'pms', 'rebate', 'oferta', 'webtransf', 'tiendanube',
  'mkclasica', 'mkrebate', 'mkoferta', 'mkwebtransf', 'outofcards', 'mla', 'estado_mla', 'nuevos', 'ingreso', 'ingreso_dias',
  'colores',
  'audit_usuarios', 'audit_tipos', 'audit_desde', 'audit_hasta',
];

/** Tienda's filter params of a URL (`URLSearchParams`) or a saved preset (object): set ones only, as strings. */
export function normalizeTiendaPresetParams(source) {
  const get = source instanceof URLSearchParams ? (key) => source.get(key) : (key) => source?.[key];
  const params = {};
  for (const key of TIENDA_PRESET_PARAMS) {
    const value = get(key);
    if ((typeof value === 'string' || typeof value === 'number') && String(value) !== '') params[key] = String(value);
  }
  return params;
}

const lista = (value) => (value ? value.split(',').map((v) => v.trim()).filter(Boolean) : []);

/** Every filter's state from `get(param)` (a link's or a preset's): a missing param is the filter's default. */
function filtrosDeParams(get) {
  return {
    searchInput: get('search') || '',
    filtroStock: get('stock') || 'todos',
    filtroPrecio: get('precio') || 'todos',
    marcasSeleccionadas: lista(get('marcas')),
    subcategoriasSeleccionadas: lista(get('subcats')),
    pmsSeleccionados: lista(get('pms')),
    filtroRebate: get('rebate') || null,
    filtroOferta: get('oferta') || null,
    filtroWebTransf: get('webtransf') || null,
    filtroTiendaNube: get('tiendanube') || null,
    filtroMarkupClasica: get('mkclasica') || null,
    filtroMarkupRebate: get('mkrebate') || null,
    filtroMarkupOferta: get('mkoferta') || null,
    filtroMarkupWebTransf: get('mkwebtransf') || null,
    filtroOutOfCards: get('outofcards') || null,
    filtroMLA: get('mla') || null,
    filtroEstadoMLA: get('estado_mla') || null,
    filtroNuevos: get('nuevos') || null,
    filtroIngreso: INGRESO_TIPOS.includes(get('ingreso')) ? get('ingreso') : null,
    ingresoDias: get('ingreso_dias') ? leerIngresoDias(get('ingreso_dias')) : INGRESO_DIAS_DEFAULT,
    coloresSeleccionados: lista(get('colores')),
    filtrosAuditoria: {
      usuarios: lista(get('audit_usuarios')),
      tipos_accion: lista(get('audit_tipos')),
      fecha_desde: get('audit_desde') || '',
      fecha_hasta: get('audit_hasta') || '',
    },
  };
}

/**
 * Custom hook para manejar TODOS los filtros de la vista Tienda
 * Consolida 25+ useState de filtros en un solo hook reutilizable
 */
export function useTiendaFilters() {
  const [searchParams, setSearchParams] = useSearchParams();
  const [filtrosInicializados, setFiltrosInicializados] = useState(false);

  // Filtros básicos
  // The search starts from the link's value, so its debounced value is ready on the first render and the first
  // request already filters (handoffs/tienda-a-pubml-plan.md §1.8: "el producto aparece y después vuelve el
  // listado completo").
  const [searchInput, setSearchInput] = useState(() => searchParams.get('search') || '');
  // Requests use the debounced term only: the box changes on every key, the list follows once typing stops.
  const searchTipeado = useDebounce(searchInput, 500);
  // A preset's search is not typed: it goes into the requests at once, never as a second request 500 ms later.
  const [searchAplicado, setSearchAplicado] = useState(null);
  const debouncedSearch = searchAplicado !== null && searchInput === searchAplicado ? searchAplicado : searchTipeado;
  useEffect(() => {
    if (searchAplicado !== null && searchTipeado === searchAplicado) setSearchAplicado(null);
  }, [searchTipeado, searchAplicado]);
  const [filtroStock, setFiltroStock] = useState("todos");
  const [filtroPrecio, setFiltroPrecio] = useState("todos");
  
  // Filtros de selección múltiple
  const [marcasSeleccionadas, setMarcasSeleccionadas] = useState([]);
  const [subcategoriasSeleccionadas, setSubcategoriasSeleccionadas] = useState([]);
  const [pmsSeleccionados, setPmsSeleccionados] = useState([]);
  const [coloresSeleccionados, setColoresSeleccionados] = useState([]);
  
  // Filtros booleanos
  const [filtroRebate, setFiltroRebate] = useState(null);
  const [filtroOferta, setFiltroOferta] = useState(null);
  const [filtroWebTransf, setFiltroWebTransf] = useState(null);
  const [filtroTiendaNube, setFiltroTiendaNube] = useState(null);
  const [filtroOutOfCards, setFiltroOutOfCards] = useState(null);
  const [filtroMLA, setFiltroMLA] = useState(null);
  const [filtroEstadoMLA, setFiltroEstadoMLA] = useState(null);
  const [filtroNuevos, setFiltroNuevos] = useState(null);
  // Ingresos (D3d): 'nuevos' (first stock ever arrived) | 'reingresos' (back from 0), within the last ingresoDias days.
  const [filtroIngreso, setFiltroIngreso] = useState(null);
  const [ingresoDias, setIngresoDias] = useState(INGRESO_DIAS_DEFAULT);
  
  // Filtros de markup
  const [filtroMarkupClasica, setFiltroMarkupClasica] = useState(null);
  const [filtroMarkupRebate, setFiltroMarkupRebate] = useState(null);
  const [filtroMarkupOferta, setFiltroMarkupOferta] = useState(null);
  const [filtroMarkupWebTransf, setFiltroMarkupWebTransf] = useState(null);
  
  // Filtros de auditoría
  const [filtrosAuditoria, setFiltrosAuditoria] = useState({
    usuarios: [],
    tipos_accion: [],
    fecha_desde: '',
    fecha_hasta: ''
  });

  // Cargar filtros desde URL al montar (solo una vez)
  useEffect(() => {
    loadFiltersFromURL();
    setFiltrosInicializados(true);
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // Sincronizar filtros a URL cuando cambian
  useEffect(() => {
    if (filtrosInicializados) {
      syncFiltersToURL();
    }
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [
    filtrosInicializados,
    searchInput,
    filtroStock,
    filtroPrecio,
    marcasSeleccionadas,
    subcategoriasSeleccionadas,
    pmsSeleccionados,
    filtroRebate,
    filtroOferta,
    filtroWebTransf,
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
    filtrosAuditoria
  ]);

  // Every filter at once from a link's (or a preset's) params; a missing one goes back to its default.
  const setFiltros = (f) => {
    setSearchInput(f.searchInput);
    setFiltroStock(f.filtroStock);
    setFiltroPrecio(f.filtroPrecio);
    setMarcasSeleccionadas(f.marcasSeleccionadas);
    setSubcategoriasSeleccionadas(f.subcategoriasSeleccionadas);
    setPmsSeleccionados(f.pmsSeleccionados);
    setFiltroRebate(f.filtroRebate);
    setFiltroOferta(f.filtroOferta);
    setFiltroWebTransf(f.filtroWebTransf);
    setFiltroTiendaNube(f.filtroTiendaNube);
    setFiltroMarkupClasica(f.filtroMarkupClasica);
    setFiltroMarkupRebate(f.filtroMarkupRebate);
    setFiltroMarkupOferta(f.filtroMarkupOferta);
    setFiltroMarkupWebTransf(f.filtroMarkupWebTransf);
    setFiltroOutOfCards(f.filtroOutOfCards);
    setFiltroMLA(f.filtroMLA);
    setFiltroEstadoMLA(f.filtroEstadoMLA);
    setFiltroNuevos(f.filtroNuevos);
    setFiltroIngreso(f.filtroIngreso);
    setIngresoDias(f.ingresoDias);
    setColoresSeleccionados(f.coloresSeleccionados);
    setFiltrosAuditoria(f.filtrosAuditoria);
  };

  // State starts at the defaults, so setting them all is the same as setting only the link's.
  const loadFiltersFromURL = () => setFiltros(filtrosDeParams((key) => searchParams.get(key)));

  // A preset's params (`TIENDA_PRESET_PARAMS`) become the page's filters; the URL then follows them.
  const aplicarParams = (params) => {
    const propios = normalizeTiendaPresetParams(params);
    const filtros = filtrosDeParams((key) => propios[key] ?? null);
    setFiltros(filtros);
    setSearchAplicado(filtros.searchInput);
  };

  const syncFiltersToURL = () => {
    const params = new URLSearchParams();

    if (searchInput) params.set('search', searchInput);
    if (filtroStock && filtroStock !== 'todos') params.set('stock', filtroStock);
    if (filtroPrecio && filtroPrecio !== 'todos') params.set('precio', filtroPrecio);
    if (marcasSeleccionadas.length > 0) params.set('marcas', marcasSeleccionadas.join(','));
    if (subcategoriasSeleccionadas.length > 0) params.set('subcats', subcategoriasSeleccionadas.join(','));
    if (pmsSeleccionados.length > 0) params.set('pms', pmsSeleccionados.join(','));
    if (filtroRebate) params.set('rebate', filtroRebate);
    if (filtroOferta) params.set('oferta', filtroOferta);
    if (filtroWebTransf) params.set('webtransf', filtroWebTransf);
    if (filtroTiendaNube) params.set('tiendanube', filtroTiendaNube);
    if (filtroMarkupClasica) params.set('mkclasica', filtroMarkupClasica);
    if (filtroMarkupRebate) params.set('mkrebate', filtroMarkupRebate);
    if (filtroMarkupOferta) params.set('mkoferta', filtroMarkupOferta);
    if (filtroMarkupWebTransf) params.set('mkwebtransf', filtroMarkupWebTransf);
    if (filtroOutOfCards) params.set('outofcards', filtroOutOfCards);
    if (filtroMLA) params.set('mla', filtroMLA);
    if (filtroEstadoMLA) params.set('estado_mla', filtroEstadoMLA);
    if (filtroNuevos) params.set('nuevos', filtroNuevos);
    const ingreso = ingresoParams(filtroIngreso, ingresoDias);
    if (ingreso.ingreso) params.set('ingreso', ingreso.ingreso);
    if (ingreso.ingreso_dias) params.set('ingreso_dias', String(ingreso.ingreso_dias));
    if (coloresSeleccionados.length > 0) params.set('colores', coloresSeleccionados.join(','));
    if (filtrosAuditoria.usuarios.length > 0) params.set('audit_usuarios', filtrosAuditoria.usuarios.join(','));
    if (filtrosAuditoria.tipos_accion.length > 0) params.set('audit_tipos', filtrosAuditoria.tipos_accion.join(','));
    if (filtrosAuditoria.fecha_desde) params.set('audit_desde', filtrosAuditoria.fecha_desde);
    if (filtrosAuditoria.fecha_hasta) params.set('audit_hasta', filtrosAuditoria.fecha_hasta);

    setSearchParams(params, { replace: true });
  };

  const limpiarTodosFiltros = () => {
    setSearchInput('');
    setFiltroStock("todos");
    setFiltroPrecio("todos");
    setMarcasSeleccionadas([]);
    setSubcategoriasSeleccionadas([]);
    setPmsSeleccionados([]);
    setFiltrosAuditoria({
      usuarios: [],
      tipos_accion: [],
      fecha_desde: '',
      fecha_hasta: ''
    });
    setFiltroRebate(null);
    setFiltroOferta(null);
    setFiltroWebTransf(null);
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
    setSearchParams({}, { replace: true });
  };

  // Helper para construir params de API
  const construirFiltrosParams = (opciones = {}) => {
    const { 
      incluirMarcas = true, 
      incluirSubcategorias = true,
      incluirAuditoria = true 
    } = opciones;
    
    const params = {};
    
    if (debouncedSearch) params.search = debouncedSearch;
    if (filtroStock === 'con_stock') params.con_stock = true;
    if (filtroStock === 'sin_stock') params.con_stock = false;
    if (filtroPrecio === 'con_precio') params.con_precio = true;
    if (filtroPrecio === 'sin_precio') params.con_precio = false;
    
    if (incluirMarcas && marcasSeleccionadas.length > 0) {
      params.marcas = marcasSeleccionadas.join(',');
    }
    if (incluirSubcategorias && subcategoriasSeleccionadas.length > 0) {
      params.subcategorias = subcategoriasSeleccionadas.join(',');
    }
    
    if (incluirAuditoria) {
      if (filtrosAuditoria.usuarios.length > 0) params.audit_usuarios = filtrosAuditoria.usuarios.join(',');
      if (filtrosAuditoria.tipos_accion.length > 0) params.audit_tipos_accion = filtrosAuditoria.tipos_accion.join(',');
      if (filtrosAuditoria.fecha_desde) params.audit_fecha_desde = filtrosAuditoria.fecha_desde;
      if (filtrosAuditoria.fecha_hasta) params.audit_fecha_hasta = filtrosAuditoria.fecha_hasta;
    }
    
    if (filtroRebate === 'con_rebate') params.con_rebate = true;
    if (filtroRebate === 'sin_rebate') params.con_rebate = false;
    if (filtroOferta === 'con_oferta') params.con_oferta = true;
    if (filtroOferta === 'sin_oferta') params.con_oferta = false;
    if (filtroWebTransf === 'con_web_transf') params.con_web_transf = true;
    if (filtroWebTransf === 'sin_web_transf') params.con_web_transf = false;
    if (filtroTiendaNube === 'con_descuento') params.tn_con_descuento = true;
    if (filtroTiendaNube === 'sin_descuento') params.tn_sin_descuento = true;
    if (filtroTiendaNube === 'no_publicado') params.tn_no_publicado = true;
    if (filtroMarkupClasica === 'positivo') params.markup_clasica_positivo = true;
    if (filtroMarkupClasica === 'negativo') params.markup_clasica_positivo = false;
    if (filtroMarkupRebate === 'positivo') params.markup_rebate_positivo = true;
    if (filtroMarkupRebate === 'negativo') params.markup_rebate_positivo = false;
    if (filtroMarkupOferta === 'positivo') params.markup_oferta_positivo = true;
    if (filtroMarkupOferta === 'negativo') params.markup_oferta_positivo = false;
    if (filtroMarkupWebTransf === 'positivo') params.markup_web_transf_positivo = true;
    if (filtroMarkupWebTransf === 'negativo') params.markup_web_transf_positivo = false;
    if (filtroOutOfCards === 'con_out_of_cards') params.out_of_cards = true;
    if (filtroOutOfCards === 'sin_out_of_cards') params.out_of_cards = false;
    if (filtroMLA === 'con_mla') params.con_mla = true;
    if (filtroMLA === 'sin_mla') params.con_mla = false;
    if (filtroEstadoMLA === 'activa') params.estado_mla = 'activa';
    if (filtroEstadoMLA === 'pausada') params.estado_mla = 'pausada';
    if (filtroNuevos === 'ultimos_7_dias') params.nuevos_ultimos_7_dias = true;
    Object.assign(params, ingresoParams(filtroIngreso, ingresoDias));
    if (coloresSeleccionados.length > 0) params.colores = coloresSeleccionados.join(',');
    if (pmsSeleccionados.length > 0) params.pms = pmsSeleccionados.join(',');
    
    return params;
  };

  return {
    // Estados
    searchInput,
    debouncedSearch,
    filtroStock,
    filtroPrecio,
    marcasSeleccionadas,
    subcategoriasSeleccionadas,
    pmsSeleccionados,
    coloresSeleccionados,
    filtroRebate,
    filtroOferta,
    filtroWebTransf,
    filtroTiendaNube,
    filtroOutOfCards,
    filtroMLA,
    filtroEstadoMLA,
    filtroNuevos,
    filtroIngreso,
    ingresoDias,
    filtroMarkupClasica,
    filtroMarkupRebate,
    filtroMarkupOferta,
    filtroMarkupWebTransf,
    filtrosAuditoria,
    filtrosInicializados,
    
    // Setters
    setSearchInput,
    setFiltroStock,
    setFiltroPrecio,
    setMarcasSeleccionadas,
    setSubcategoriasSeleccionadas,
    setPmsSeleccionados,
    setColoresSeleccionados,
    setFiltroRebate,
    setFiltroOferta,
    setFiltroWebTransf,
    setFiltroTiendaNube,
    setFiltroOutOfCards,
    setFiltroMLA,
    setFiltroEstadoMLA,
    setFiltroNuevos,
    setFiltroIngreso,
    setIngresoDias,
    setFiltroMarkupClasica,
    setFiltroMarkupRebate,
    setFiltroMarkupOferta,
    setFiltroMarkupWebTransf,
    setFiltrosAuditoria,
    
    // Helpers
    construirFiltrosParams,
    limpiarTodosFiltros,
    // Presets of the new view: the link's filter params and the setter of them all.
    presetParams: normalizeTiendaPresetParams(searchParams),
    aplicarParams,
  };
}
