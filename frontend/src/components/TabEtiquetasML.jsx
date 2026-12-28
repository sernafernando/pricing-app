import { Fragment, useCallback, useEffect, useRef, useState } from 'react';
import { CalendarDays, ChevronDown, ChevronRight, Download, History, Printer, RefreshCw, RotateCcw, Truck } from 'lucide-react';
import api from '../services/api';
import { descargarZpl, guardarImpresora, impresoraGuardada, listarImpresoras, printZpl } from '../services/zebraPrint';
import { usePermisos } from '../contexts/PermisosContext';
import { useDebounce } from '../hooks/useDebounce';
import ModalTesla from './ModalTesla';
import PresetMenu from './publicacionesMl/presets/PresetMenu';
import usePresets from './publicacionesMl/presets/usePresets';
import ZebraGuiaModal from './zebra/ZebraGuiaModal';
import AvisoFueraDeZona from './enviosFlex/AvisoFueraDeZona';
import HistorialImpresiones from './etiquetasMl/HistorialImpresiones';
import styles from './TabEtiquetasML.module.css';
import {
  DOMICILIOS,
  TAMANOS,
  TIPOS_CON_ZONA,
  ZONAS,
  agrupar,
  domicilioLabel,
  unidades,
  zonaLabel,
} from './etiquetasMlGrupos';

const TIPOS = [
  { key: '', label: 'Todos' },
  { key: 'flex', label: 'Flex' },
  { key: 'turbo', label: 'Turbo' },
  { key: 'colecta', label: 'Colecta' },
];

// Shared filter presets of this tab (etiquetas-presets-mensajeria S1-S5): `ml_publicaciones_presets`, view
// `etiquetas_ml`. A preset is filters only (no columns) plus, optionally, one existing mensajería (`logisticas`) that
// is assigned to every shipment printed while it is active (S6). Who creates, edits and deletes them: envios_flex.config.
const PRESETS_VISTA = 'etiquetas_ml';
const PERMISO_PRESETS = 'envios_flex.config';
// Overwriting a shipment's other mensajería, as in Envíos Flex.
const PERMISO_ASIGNAR = 'envios_flex.asignar_logistica';
const SIN_COLUMNAS = { visibility: {}, order: [] };
const FILTROS = [
  'tipo',
  'tamano',
  'domicilio',
  'zona',
  'agrupar_zona',
  'agrupar_domicilio',
  'incluir_impresos',
  'precio_min',
  'precio_max',
  'mensajeria',
];
const SI = '1';

/** The tab's filters as a preset stores them: only the known keys with a value, all strings. */
function normalizarFiltros(params = {}) {
  const limpio = {};
  FILTROS.forEach((key) => {
    const valor = params[key];
    if (valor !== undefined && valor !== null && String(valor) !== '') limpio[key] = String(valor);
  });
  return limpio;
}

const formatoPrecio = new Intl.NumberFormat('es-AR', { maximumFractionDigits: 0 });
const precioLabel = (precio) => (precio === null || precio === undefined ? null : `$ ${formatoPrecio.format(Number(precio))}`);

function resumenAsignacion(a) {
  const partes = [`Mensajería ${a.mensajeria}: ${a.asignadas.length} asignadas`];
  if (a.conservadas.length) partes.push(`${a.conservadas.length} conservaron la suya`);
  if (a.sin_etiqueta.length) partes.push(`${a.sin_etiqueta.length} sin cargar en Envíos Flex (no se les asigna)`);
  if (a.fuera_de_zona?.length) partes.push(`${a.fuera_de_zona.length} de zonas que no hace (no se les asigna)`);
  return partes.join(', ');
}

// The server's reason: the app's HTTPException handler sends it in `error.message`; FastAPI's own `detail` only when
// it is text (a request validation error sends a list, which React cannot render).
const detalle = (err, porDefecto) => {
  const data = err.response?.data;
  const mensaje = data?.error?.message;
  if (typeof mensaje === 'string' && mensaje) return mensaje;
  const d = data?.detail;
  return typeof d === 'string' && d ? d : porDefecto;
};

const esPrecio = (valor) => /^\d+(\.\d{1,2})?$/.test(valor);

const MENSAJE_PENDIENTE = {
  permiso:
    'Zebra Browser Print está pidiendo permiso para usar este sitio. Aceptá el aviso de Zebra Browser Print en esta PC y tocá Reintentar.',
  error_envio:
    'No se pudo enviar a la impresora. Antes de reintentar, revisá si la etiqueta ya salió (la Zebra pudo imprimirla igual). Si no salió, revisá que esté prendida y conectada y tocá Reintentar, o descargá el archivo.',
};

// A batch print with shipments picked one by one would print more than the operator picked (S1).
const MOTIVO_LOTE = 'Hay envíos elegidos uno por uno: imprimí la selección o destildalos';
// "Todos" is for looking, not for printing: every print goes out for one tipo de envío (etiquetas-preset-log S4).
const MOTIVO_TIPO = 'Elegí Flex, Turbo o Colecta para imprimir';
// A printed label prints again only through Reimprimir (S2): batches, products and selections leave it out.
const MOTIVO_IMPRESOS = 'Ya están todas impresas: para volver a imprimir una usá Reimprimir';
const MOTIVO_SIN_DESPACHO = 'Los que quedan están sin fecha de despacho de ML: elegilos uno por uno para imprimirlos';
// Every print leaves a copy of its labels in the server for some days (Config Operaciones → Tamaños de bulto).
const URL_COPIAS = '/preparacion/etiquetas-ml/copias';
const FUERA = { despachado: 'Ya despachado', cancelado: 'Cancelado' };
const resumenCopias = ({ encontradas, sin_copia: sinCopia, canceladas = [], sin_confirmar: sinConfirmar = [] }) => {
  const lineas = [];
  if (encontradas.length) {
    lineas.push(`Se descargó la copia de ${encontradas.length} ${encontradas.length === 1 ? 'etiqueta' : 'etiquetas'}.`);
  }
  if (sinCopia.length) {
    lineas.push(
      `Sin copia guardada: ${sinCopia.join(', ')}. Se imprimió hace más días de los que se guardan, o no se imprimió desde acá.`,
    );
  }
  if (canceladas.length) lineas.push(`No se descargó, el envío está cancelado: ${canceladas.join(', ')}.`);
  if (sinConfirmar.length) {
    lineas.push(
      `No se descargó, no se pudo confirmar si el envío está cancelado: ${sinConfirmar.join(', ')}. Reintentá en unos minutos.`,
    );
  }
  return lineas.join('\n');
};
const resumenDeCopia = (n) =>
  n === 1
    ? 'Es la copia guardada.'
    : `${n} son la copia guardada.`;

/** The list request's params, the same ones a print records as its filters (S3). */
function paramsLista({ tipo, tamano, domicilio, zona, incluirImpresos, precioMin, precioMax, buscar, fecha, mensajeria }) {
  // The day of the list and the mensajería chosen: they hold whatever is looked for.
  const dia = {
    ...(fecha ? { fecha_despacho: fecha } : {}),
    ...(mensajeria ? { logistica_id: Number(mensajeria) } : {}),
  };
  // Looking for shipments by number leaves out every other filter but the tipo and the day of the list.
  if (buscar) return tipo ? { buscar, tipo, ...dia } : { buscar, ...dia };
  const params = { incluir_impresos: incluirImpresos, ...dia };
  if (tipo) params.tipo = tipo;
  if (tamano) params.tamano = tamano;
  if (domicilio) params.domicilio = domicilio;
  if (zona) params.zona = zona;
  // Only a valid amount (>= 0) reaches the API: anything else is the same as no limit.
  if (esPrecio(precioMin)) params.precio_min = precioMin;
  if (esPrecio(precioMax)) params.precio_max = precioMax;
  return params;
}

// "2026-12-15" -> "15/12/2026"; null (or anything else) -> null.
const fechaOriginal = (valor) => {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(valor ?? '');
  return m ? `${m[3]}/${m[2]}/${m[1]}` : null;
};

// Today in Argentina (YYYY-MM-DD), the business day the server lists the dispatches by, whatever the PC's zone.
const hoyArgentina = () => new Date().toLocaleDateString('en-CA', { timeZone: 'America/Argentina/Buenos_Aires' });
const mananaArgentina = () => {
  const d = new Date(`${hoyArgentina()}T00:00:00Z`);
  d.setUTCDate(d.getUTCDate() + 1);
  return d.toISOString().slice(0, 10);
};

// "Ver etiquetas de mañana" (owner, 28/12): the next dispatch day with labels has its own list, never mixed with
// today's. It is tomorrow, or a later day when tomorrow has none (a Sunday, a holiday): then it is named.
const URL_PROXIMO_DIA = '/preparacion/etiquetas-ml/proximo-dia';
const diaLargo = (valor) => {
  const semana = new Date(`${valor}T00:00:00Z`).toLocaleDateString('es-AR', { weekday: 'long', timeZone: 'UTC' });
  return `${semana} ${valor.slice(8, 10)}/${valor.slice(5, 7)}`;
};
const SIN_LISTA = { envios: [], fecha: null, mensajeria: '' };
const deQueDia = (valor) => (!valor || valor === mananaArgentina() ? 'de mañana' : `del ${diaLargo(valor)}`);
/** The next dispatch day and how many labels it has; null when it cannot be read (the button stays, without a number). */
async function leerProximoDia(tipo) {
  try {
    const { data } = await api.get(URL_PROXIMO_DIA, { params: tipo ? { tipo } : {} });
    return /^\d{4}-\d{2}-\d{2}$/.test(data?.fecha ?? '') ? data : null;
  } catch {
    return null;
  }
}

const atrasado = (valor) => valor < hoyArgentina();

// The day ML expects the shipment dispatched (only today's and late ones are listed): "Despacho 16/12", late ones
// marked; none = "Sin fecha de despacho", which no batch takes on its own.
const despachoLabel = (valor) => {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(valor ?? '');
  if (!m) return null;
  return atrasado(valor) ? `Despacho ${m[3]}/${m[2]} · atrasado` : `Despacho ${m[3]}/${m[2]}`;
};

const resumenYaImpresas = (n) =>
  n === 1 ? '1 ya estaba impresa: no se volvió a imprimir' : `${n} ya estaban impresas: no se volvieron a imprimir`;

// "¿Para cuándo?" (etiquetas-fecha-lote S2): a local calendar day as the API takes it (YYYY-MM-DD).
const diaLocal = (offset = 0) => {
  const d = new Date();
  d.setDate(d.getDate() + offset);
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
};
const FECHA_INICIAL = { opcion: 'hoy', elegida: '' };
// The day preselected in "¿Para cuándo?": the one of the list on screen, always changeable.
const fechaInicial = (dia) => {
  if (!dia || dia === diaLocal()) return FECHA_INICIAL;
  return dia === diaLocal(1) ? { opcion: 'manana', elegida: '' } : { opcion: 'elegir', elegida: dia };
};

function resumenCarga(r) {
  const partes = [];
  if (r.flex) partes.push(`Envíos Flex: ${r.flex.nuevas} nuevas, ${r.flex.duplicadas} ya estaban`);
  if (r.colecta) partes.push(`Colecta: ${r.colecta.nuevas} nuevas, ${r.colecta.duplicadas} ya estaban`);
  return partes.join(' · ');
}

export default function TabEtiquetasML() {
  const { tienePermiso } = usePermisos();
  const puedeEditarPresets = tienePermiso(PERMISO_PRESETS);
  const puedeSobrescribir = tienePermiso(PERMISO_ASIGNAR);
  const presets = usePresets(PRESETS_VISTA);
  const [presetId, setPresetId] = useState(null);
  const [filtros, setFiltros] = useState({});
  // The shipment numbers looked for: never part of a preset. It finds the ones already with the mensajería too.
  const [numero, setNumero] = useState('');
  const [logisticas, setLogisticas] = useState([]);
  // The list, and the dispatch day (null = today's) and the mensajería it was asked for: a print always goes with the
  // day of its rows, and "does not do that zone" is said of the mensajería that was asked.
  const [{ envios, fecha: fechaLista, mensajeria: mensajeriaLista }, setLista] = useState(SIN_LISTA);
  const [fallo, setFallo] = useState(false);
  const [verProximo, setVerProximo] = useState(false);
  const [proximo, setProximo] = useState(null);
  const ultimaCarga = useRef(0);
  const [loading, setLoading] = useState(false);
  const [imprimiendo, setImprimiendo] = useState(false);
  const [seleccion, setSeleccion] = useState(new Set());
  const [abiertos, setAbiertos] = useState(new Set());
  const [mensaje, setMensaje] = useState(null);
  // The shipments of the last print that failed only because ML was saturated or down, after the server's own
  // automatic retries, with what that print was asked with: ONE "Reintentar las que fallaron" prints exactly these.
  const [reintento, setReintento] = useState(null);
  // A print waiting for the operator: Browser Print's permission popup, or a failed send (retry or download).
  // Prints whose labels are not out yet (Browser Print asked for permission or the send failed): each keeps its own
  // retry and download, so starting another print never drops one.
  const [pendientes, setPendientes] = useState([]);
  // "N ya tienen otra mensajería": asked once before printing (S6).
  const [confirmacion, setConfirmacion] = useState(null);
  // "Asignar igual": the shipments accepted for that mensajería though it does not do their zone.
  const [aceptadas, setAceptadas] = useState({ mensajeria: '', ids: [] });
  // The print waiting for its "¿Para cuándo?" answer, and that answer.
  const [paraCuando, setParaCuando] = useState(null);
  const [fecha, setFecha] = useState(FECHA_INICIAL);
  const [zebra, setZebra] = useState({ estado: 'buscando', impresoras: [] });
  const [impresora, setImpresora] = useState(() => impresoraGuardada());
  const [guiaAbierta, setGuiaAbierta] = useState(false);
  // The printed shipment waiting for its "Reimprimir" confirm (S2), and the print history (S3).
  const [reimpresion, setReimpresion] = useState(null);
  const [historialAbierto, setHistorialAbierto] = useState(false);

  const setFiltro = (key, valor) => setFiltros((prev) => normalizarFiltros({ ...prev, [key]: valor }));
  const { tipo = '', tamano = '', domicilio = '', mensajeria = '' } = filtros;
  const incluirImpresos = filtros.incluir_impresos === SI;
  const agruparDomicilio = filtros.agrupar_domicilio === SI;
  // Zone (cordón) only exists for Flex and Turbo: with any other method its filter and grouping are off and hidden.
  const conZona = TIPOS_CON_ZONA.includes(tipo);
  const zona = conZona ? (filtros.zona ?? '') : '';
  const agruparZona = conZona && filtros.agrupar_zona === SI;
  // Typing a price does not ask the server on every key.
  const precioMin = useDebounce(filtros.precio_min ?? '', 400);
  const precioMax = useDebounce(filtros.precio_max ?? '', 400);
  const buscar = useDebounce(numero.trim(), 400);

  const presetActivo = presets.items.find((p) => p.id === presetId) ?? null;
  // The mensajería assigned at print time is the one saved in the active preset, never an unsaved change.
  const mensajeriaActiva = presetActivo?.payload?.params?.mensajeria ?? '';
  const nombreLogistica = (id) => logisticas.find((l) => String(l.id) === String(id))?.nombre ?? `#${id}`;

  // PresetMenu's view of a tab without columns: only which preset is active.
  const vistaPresets = {
    presetId,
    matches: () => true,
    current: SIN_COLUMNAS,
    applyLayout: (_columns, id) => setPresetId(id),
    setPresetId,
  };
  const aplicarFiltros = (params) => setFiltros(normalizarFiltros(params));

  useEffect(() => {
    api
      .get('/logisticas')
      .then(({ data }) => setLogisticas(Array.isArray(data) ? data.filter((l) => l.nombre && l.activa !== false) : []))
      .catch(() => setLogisticas([]));
  }, []);

  const buscarImpresoras = async () => {
    setZebra({ estado: 'buscando', impresoras: [] });
    setZebra(await listarImpresoras());
  };

  useEffect(() => {
    listarImpresoras().then(setZebra);
  }, []);

  const cargar = useCallback(async () => {
    ultimaCarga.current += 1;
    const esta = ultimaCarga.current;
    // A late answer never replaces the list of what was asked after it: today's rows would show as tomorrow's.
    const vigente = () => esta === ultimaCarga.current;
    setLoading(true);
    try {
      const pedidoProximo = leerProximoDia(tipo).then((dia) => {
        if (vigente()) setProximo(dia);
        return dia;
      });
      let fecha = null;
      if (verProximo) {
        const dia = await pedidoProximo;
        if (!dia) throw new Error('proximo-dia');
        fecha = dia.fecha;
      }
      const params = paramsLista({ tipo, tamano, domicilio, zona, incluirImpresos, precioMin, precioMax, buscar, fecha, mensajeria });
      const { data } = await api.get('/preparacion/etiquetas-ml', { params });
      if (!vigente()) return;
      setLista({ envios: data, fecha, mensajeria });
      setFallo(false);
      setSeleccion(new Set());
    } catch (err) {
      if (!vigente()) return;
      setFallo(true);
      // An error of something else replaces the print's notice: its retry button goes with it.
      setReintento(null);
      setMensaje({ tipo: 'error', texto: detalle(err, 'No se pudo cargar la lista') });
    } finally {
      if (vigente()) setLoading(false);
    }
  }, [tipo, tamano, domicilio, zona, incluirImpresos, precioMin, precioMax, buscar, verProximo, mensajeria]);

  useEffect(() => {
    cargar();
  }, [cargar]);

  const cambiarDia = () => {
    setLista(SIN_LISTA);
    setSeleccion(new Set());
    setVerProximo((prev) => !prev);
  };

  // After the labels are out (sent to the Zebra or downloaded): the summary and, with a preset, its mensajería.
  const terminar = async (trabajo, resultado) => {
    const lineas = [...trabajo.lineas];
    let tipoMensaje = trabajo.tipo;
    if (resultado.method === 'download') {
      lineas.push(
        resultado.estado === 'no_disponible'
          ? 'No se encontró Zebra Browser Print. Se descargó el archivo .zpl.'
          : 'Se descargó el archivo .zpl.',
      );
    }
    // Only the print batch the server recorded travels: it holds exactly what ML printed.
    if (trabajo.presetId && trabajo.loteId) {
      try {
        const { data } = await api.post('/preparacion/etiquetas-ml/mensajeria', {
          lote_id: trabajo.loteId,
          preset_id: trabajo.presetId,
          sobrescribir: trabajo.sobrescribir,
          ...(trabajo.asignarIgual ? { asignar_igual: trabajo.asignarIgual } : {}),
        });
        lineas.push(resumenAsignacion(data));
      } catch (err) {
        lineas.push(`No se pudo asignar la mensajería: ${detalle(err, 'error')}`);
        tipoMensaje = 'aviso';
      }
    }
    setMensaje({ tipo: tipoMensaje, texto: lineas.join('\n') });
    await cargar();
  };

  const quitarPendiente = (clave) => setPendientes((prev) => prev.filter((p) => p.clave !== clave));

  const enviar = async (trabajo) => {
    quitarPendiente(trabajo.clave);
    const resultado = await printZpl(trabajo.zpl, trabajo.nombre, { reintentable: true });
    if (resultado.method === 'none') {
      setPendientes((prev) => [...prev, { ...trabajo, estado: resultado.estado }]);
      return;
    }
    await terminar(trabajo, resultado);
  };

  // `presetConMensajeria`: the preset active when printing was asked (kept across the confirm).
  // `pedido`: what the print records besides its shipments (S3/S4): tipo, modo, reimpresion and the filters.
  const imprimirYAsignar = async (ids, nombre, sobrescribir, presetConMensajeria, fechaEnvio, pedido) => {
    setImprimiendo(true);
    setReintento(null);
    try {
      // The chosen day is the date the labels are loaded with, as in the manual uploads (S2c).
      // A reprint sends no date: the server keeps the one of its first print.
      const { data } = await api.post('/preparacion/etiquetas-ml/imprimir', {
        shipment_ids: ids,
        ...(fechaEnvio ? { fecha_envio: fechaEnvio } : {}),
        ...pedido,
      });
      const lineas = [`Impresas: ${data.impresos.length} de ${ids.length}`];
      if (data.copias?.length) lineas.push(resumenDeCopia(data.copias.length));
      if (data.carga_activa && !data.carga_omitida) {
        const carga = resumenCarga(data);
        if (carga) lineas.push(`Cargadas → ${carga}`);
      }
      if (data.carga_omitida) lineas.push(data.carga_omitida);
      // Already printed ones are told once, as a count, not one line each (S2).
      const yaImpresos = data.ya_impresos ?? [];
      if (yaImpresos.length) lineas.push(resumenYaImpresas(yaImpresos.length));
      data.errores
        .filter((e) => !yaImpresos.includes(e.shipment_id))
        .forEach((e) => lineas.push(`${e.shipment_id}: ${e.error}`));
      const fallidas = data.reintentar ?? [];
      if (fallidas.length) {
        setReintento({ ids: fallidas, nombre, sobrescribir, presetConMensajeria, fechaEnvio, pedido });
      }
      const trabajo = {
        clave: data.lote_id ?? `${nombre}-${Date.now()}`,
        loteId: data.lote_id ?? null,
        zpl: data.zpl,
        nombre,
        impresos: data.impresos,
        sobrescribir,
        presetId: presetConMensajeria,
        asignarIgual: pedido.asignar_igual,
        lineas,
        tipo: data.errores.length || data.carga_omitida ? 'aviso' : 'ok',
      };
      if (data.zpl) await enviar(trabajo);
      else setMensaje({ tipo: trabajo.tipo, texto: lineas.join('\n') });
    } catch (err) {
      setMensaje({ tipo: 'error', texto: detalle(err, 'No se pudo imprimir') });
    } finally {
      setImprimiendo(false);
    }
  };

  // Every print asks "¿Para cuándo?" first, with the day of the list preselected (S2). It goes out for one tipo (S4) and records its
  // mode, whether it is a reprint, and the filters and preset on screen (S3).
  const pedidoDe = (modo, reprint, ids = []) => {
    const iguales = ids.filter((id) => idsIguales.includes(id));
    const filtrosImpresion = paramsLista({
      tipo,
      tamano,
      domicilio,
      zona,
      incluirImpresos,
      precioMin,
      precioMax,
      buscar,
      fecha: fechaLista,
      mensajeria,
    });
    if (presetActivo) {
      filtrosImpresion.preset_id = presetActivo.id;
      filtrosImpresion.preset = presetActivo.nombre;
    }
    return {
      tipo,
      modo,
      reimpresion: reprint,
      filtros: filtrosImpresion,
      ...(fechaLista ? { fecha_despacho: fechaLista } : {}),
      // The server refuses the ones of a zone it does not do, whatever this screen sends.
      ...(mensajeria ? { logistica_id: Number(mensajeria) } : {}),
      ...(iguales.length ? { asignar_igual: iguales } : {}),
    };
  };

  const imprimir = (ids, nombre, modo, reprint = false) => {
    if (ids.length === 0 || !tipo) return;
    setFecha(fechaInicial(fechaLista));
    setParaCuando({ ids, nombre, pedido: pedidoDe(modo, reprint, ids) });
  };

  // A reprint keeps the date of its first print: its confirm says which, and no "¿Para cuándo?" is asked. A label that
  // was printed but never loaded has no such date: then the operator picks one, as for any print.
  const confirmarReimpresion = () => {
    const { shipment_id: id, fecha_envio_original: original } = reimpresion;
    setReimpresion(null);
    if (!tipo) return;
    if (fechaOriginal(original)) seguirImprimiendo([id], `reimpresion-${id}`, null, pedidoDe('individual', true));
    else imprimir([id], `reimpresion-${id}`, 'individual', true);
  };

  const fechaDe = ({ opcion, elegida }) => (opcion === 'hoy' ? diaLocal() : opcion === 'manana' ? diaLocal(1) : elegida);

  const confirmarParaCuando = () => {
    const { ids, nombre, pedido } = paraCuando;
    setParaCuando(null);
    seguirImprimiendo(ids, nombre, fechaDe(fecha), pedido);
  };

  const seguirImprimiendo = async (ids, nombre, fechaEnvio, pedido) => {
    setMensaje(null);
    const presetConMensajeria = mensajeriaActiva ? presetActivo.id : null;
    if (presetConMensajeria) {
      try {
        const { data } = await api.post('/preparacion/etiquetas-ml/mensajeria/conflictos', {
          preset_id: presetConMensajeria,
          shipment_ids: ids,
        });
        if (data.cambiarian.length) {
          setConfirmacion({
            ids,
            nombre,
            cambiarian: data.cambiarian,
            mensajeria: data.mensajeria,
            presetConMensajeria,
            fechaEnvio,
            pedido,
          });
          return;
        }
      } catch (err) {
        // An error of something else replaces the print's notice: its retry button goes with it.
        setReintento(null);
        setMensaje({ tipo: 'error', texto: detalle(err, 'No se pudo revisar la mensajería del preset') });
        return;
      }
    }
    await imprimirYAsignar(ids, nombre, false, presetConMensajeria, fechaEnvio, pedido);
  };

  const confirmar = (sobrescribir) => {
    const { ids, nombre, presetConMensajeria, fechaEnvio, pedido } = confirmacion;
    setConfirmacion(null);
    imprimirYAsignar(ids, nombre, sobrescribir, presetConMensajeria, fechaEnvio, pedido);
  };

  const descargarPendiente = (trabajo) => {
    quitarPendiente(trabajo.clave);
    descargarZpl(trabajo.zpl, trabajo.nombre);
    terminar(trabajo, { method: 'download', estado: 'manual' });
  };

  const descargarCopias = async (ids) => {
    try {
      const { data } = await api.post(URL_COPIAS, { shipment_ids: ids });
      if (data.encontradas.length) {
        descargarZpl(data.zpl, ids.length === 1 ? ids[0] : `copias-${data.encontradas.length}`);
      }
      setMensaje({ tipo: data.encontradas.length < ids.length ? 'aviso' : 'ok', texto: resumenCopias(data) });
    } catch (err) {
      setMensaje({ tipo: 'error', texto: detalle(err, 'No se pudo descargar la etiqueta') });
    }
  };

  const alternar = (setter, key) =>
    setter((prev) => {
      const next = new Set(prev);
      if (next.has(key)) next.delete(key);
      else next.add(key);
      return next;
    });

  // What ML has not enabled yet is listed apart, without anything to tick or print.
  const retenidas = envios.filter((e) => e.sin_habilitar);
  // Neither what the chosen mensajería does not reach: the notice says how many and which.
  const idsIguales = aceptadas.mensajeria === mensajeria ? aceptadas.ids : [];
  const aparte = (e) => Boolean(e.fuera_de_zona) && !idsIguales.includes(e.shipment_id);
  // Until the list of the mensajería just chosen arrives, there is nothing to accept for it.
  const fueraDeZona = mensajeriaLista === mensajeria ? envios.filter((e) => aparte(e) && !e.sin_habilitar) : [];
  const disponibles = envios.filter((e) => !e.sin_habilitar && !aparte(e));
  const asignarIgual = () =>
    setAceptadas({ mensajeria, ids: [...idsIguales, ...fueraDeZona.map((e) => e.shipment_id)] });
  const grupos = agrupar(disponibles, { zona: agruparZona, domicilio: agruparDomicilio });
  // A printed one is ticked only to download its copy: it is never printed with the selection.
  const elegidas = disponibles.filter((e) => seleccion.has(e.shipment_id));
  const aImprimir = elegidas.filter((e) => !e.impreso).map((e) => e.shipment_id);
  const aDescargar = elegidas.filter((e) => e.impreso).map((e) => e.shipment_id);
  const hayEleccion = aImprimir.length > 0;
  // What a batch or a product prints: only the ones not printed yet (S2) that ML expects dispatched by today; one
  // without a dispatch day is printed only when chosen one by one.
  const sinImprimir = (lista) => lista.filter((e) => !e.impreso);
  const idsDe = (lista) => sinImprimir(lista).filter((e) => e.fecha_despacho).map((e) => e.shipment_id);
  const motivoVacio = (lista) => (sinImprimir(lista).length > 0 ? MOTIVO_SIN_DESPACHO : MOTIVO_IMPRESOS);
  const sinTipo = !tipo;
  const motivoTipo = sinTipo ? MOTIVO_TIPO : undefined;
  const lote = (lista) => {
    const ids = idsDe(lista);
    const motivo = sinTipo ? MOTIVO_TIPO : hayEleccion ? MOTIVO_LOTE : ids.length === 0 ? motivoVacio(lista) : undefined;
    return { ids, disabled: imprimiendo || Boolean(motivo), title: motivo };
  };

  const productosDe = (t, g) =>
    g.productos.map((p) => {
      const clave = `${t.key}:${g.key}:${p.key}`;
      const abierto = abiertos.has(clave);
      return (
        <div key={p.key} className={styles.producto}>
          <div className={styles.productoFila}>
            <button
              className={styles.expandir}
              onClick={() => alternar(setAbiertos, clave)}
              aria-expanded={abierto}
              aria-label={`Ver envíos de ${p.nombre}`}
            >
              {abierto ? <ChevronDown size={16} /> : <ChevronRight size={16} />}
            </button>
            <span className={styles.productoNombre}>{p.nombre}</span>
            <span className={styles.conteo}>
              {p.envios.length} envíos · {unidades(p.envios)} u.
            </span>
            <button
              className={styles.boton}
              onClick={() => imprimir(idsDe(p.envios), `producto-${p.key}`, 'lote')}
              disabled={imprimiendo || sinTipo || idsDe(p.envios).length === 0}
              title={motivoTipo ?? (idsDe(p.envios).length === 0 ? motivoVacio(p.envios) : undefined)}
            >
              <Printer size={14} /> Imprimir producto
            </button>
          </div>
          {abierto && (
            <ul className={styles.envios}>
              {p.envios.map((e) => (
                <li key={e.shipment_id}>
                  <label className={styles.check}>
                    <input
                      type="checkbox"
                      checked={seleccion.has(e.shipment_id)}
                      onChange={() => alternar(setSeleccion, e.shipment_id)}
                      aria-label={`Seleccionar envío ${e.shipment_id}`}
                    />
                    {e.shipment_id}
                  </label>
                  <span className={styles.tipo}>{e.tipo}</span>
                  <span className={styles.tipo}>{domicilioLabel(e.domicilio ?? 'sin_dato')}</span>
                  {e.zona && <span className={styles.tipo}>{zonaLabel(e.zona)}</span>}
                  {e.fuera_de_zona && (
                    <span className={styles.fueraDeZona}>
                      {nombreLogistica(mensajeria)} no hace {e.fuera_de_zona}
                    </span>
                  )}
                  {e.impreso && <span className={styles.impreso}>Impreso</span>}
                  {e.fuera ? (
                    <span className={styles.impreso}>{FUERA[e.fuera]}</span>
                  ) : despachoLabel(e.fecha_despacho) ? (
                    <span
                      className={atrasado(e.fecha_despacho) ? styles.despachoAtrasado : styles.despacho}
                    >
                      {despachoLabel(e.fecha_despacho)}
                    </span>
                  ) : (
                    <span className={styles.sinDespacho}>Sin fecha de despacho</span>
                  )}
                  {precioLabel(e.precio) ? (
                    <span className={styles.precio}>{precioLabel(e.precio)}</span>
                  ) : (
                    <span className={styles.sinPrecio}>sin precio</span>
                  )}
                  <span className={styles.detalle}>
                    {e.productos.map((x) => `${x.cantidad} × ${x.codigo}`).join(', ')}
                  </span>
                  {e.impreso ? (
                    <>
                      <button
                        className={styles.boton}
                        onClick={() => setReimpresion(e)}
                        disabled={imprimiendo || sinTipo}
                        title={motivoTipo ?? 'Volver a imprimir esta etiqueta (pide confirmación)'}
                        aria-label={`Reimprimir envío ${e.shipment_id}`}
                      >
                        <RotateCcw size={14} aria-hidden="true" /> Reimprimir
                      </button>
                      <button
                        className={styles.boton}
                        onClick={() => descargarCopias([e.shipment_id])}
                        title="Descargar la copia guardada de esta etiqueta"
                        aria-label={`Descargar etiqueta ${e.shipment_id}`}
                      >
                        <Download size={14} aria-hidden="true" /> Descargar
                      </button>
                    </>
                  ) : (
                    <button
                      className={styles.boton}
                      onClick={() => imprimir([e.shipment_id], e.shipment_id, 'individual')}
                      disabled={imprimiendo || sinTipo}
                      title={motivoTipo}
                      aria-label={`Imprimir envío ${e.shipment_id}`}
                    >
                      <Printer size={14} />
                    </button>
                  )}
                </li>
              ))}
            </ul>
          )}
        </div>
      );
    });

  // The day of the rows on screen; while they load, the one that is being asked for.
  const diaDeLaVista = fechaLista ?? proximo?.fecha;

  return (
    <div className={styles.container}>
      <div className={`${styles.dia} ${verProximo ? styles.diaProximo : ''}`}>
        {verProximo && (
          <p className={styles.diaTexto} role="status">
            <strong>Estás viendo las etiquetas {deQueDia(diaDeLaVista)}</strong>
            {proximo && proximo.fecha === diaDeLaVista && (
              <span>
                {diaLargo(proximo.fecha)}: {proximo.para_imprimir} para imprimir
                {proximo.impresas > 0 && ` · ${proximo.impresas} ya impresas`}
                {proximo.sin_habilitar > 0 && ` · ${proximo.sin_habilitar} que ML todavía no habilita`}
              </span>
            )}
          </p>
        )}
        <button
          type="button"
          className={verProximo ? styles.boton : styles.botonPrimario}
          onClick={cambiarDia}
          title={verProximo ? undefined : 'Para adelantar: se imprimen aparte de las de hoy'}
        >
          <CalendarDays size={14} aria-hidden="true" />
          {verProximo
            ? 'Ver las de hoy'
            : `Ver etiquetas ${deQueDia(proximo?.fecha)}${proximo ? ` (${proximo.para_imprimir})` : ''}`}
        </button>
      </div>

      <div className={styles.controles}>
        <PresetMenu
          presets={presets}
          view={vistaPresets}
          presetParams={filtros}
          applyPresetParams={aplicarFiltros}
          normalizeParams={normalizarFiltros}
          canShare={puedeEditarPresets}
          soloCompartidos
          buttonClassName={styles.boton}
        />
        {mensajeriaActiva && (
          <span className={styles.chip}>
            <Truck size={14} aria-hidden="true" /> Mensajería al imprimir: {nombreLogistica(mensajeriaActiva)}
          </span>
        )}
        {puedeEditarPresets && (
          <select
            value={mensajeria}
            onChange={(e) => setFiltro('mensajeria', e.target.value)}
            aria-label="Mensajería del preset"
            title="Se guarda con el preset: al imprimir se asigna a los envíos"
            className={styles.select}
          >
            <option value="">Sin mensajería</option>
            {logisticas.map((l) => (
              <option key={l.id} value={String(l.id)}>{l.nombre}</option>
            ))}
          </select>
        )}
        <div className={styles.segmentos} role="group" aria-label="Tipo de envío">
          {TIPOS.map((t) => (
            <button
              key={t.key || 'todos'}
              className={`${styles.segmento} ${tipo === t.key ? styles.segmentoActivo : ''}`}
              onClick={() => setFiltro('tipo', t.key)}
            >
              {t.label}
            </button>
          ))}
        </div>
        <select value={tamano} onChange={(e) => setFiltro('tamano', e.target.value)} aria-label="Tamaño" className={styles.select}>
          <option value="">Todos los tamaños</option>
          {TAMANOS.map((t) => (
            <option key={t.key} value={t.key}>{t.label}</option>
          ))}
        </select>
        <select
          value={domicilio}
          onChange={(e) => setFiltro('domicilio', e.target.value)}
          aria-label="Tipo de domicilio"
          className={styles.select}
        >
          <option value="">Todos los domicilios</option>
          {DOMICILIOS.map((d) => (
            <option key={d.key} value={d.key}>{d.label}</option>
          ))}
        </select>
        {conZona && (
          <select value={zona} onChange={(e) => setFiltro('zona', e.target.value)} aria-label="Zona" className={styles.select}>
            <option value="">Todas las zonas</option>
            {ZONAS.map((z) => (
              <option key={z.key} value={z.key}>{z.label}</option>
            ))}
          </select>
        )}
        {conZona && (
          <button
            className={`${styles.boton} ${agruparZona ? styles.segmentoActivo : ''}`}
            aria-pressed={agruparZona}
            onClick={() => setFiltro('agrupar_zona', agruparZona ? '' : SI)}
          >
            Agrupar por zona
          </button>
        )}
        <button
          className={`${styles.boton} ${agruparDomicilio ? styles.segmentoActivo : ''}`}
          aria-pressed={agruparDomicilio}
          onClick={() => setFiltro('agrupar_domicilio', agruparDomicilio ? '' : SI)}
        >
          Agrupar por tipo
        </button>
        <span className={styles.rango} role="group" aria-label="Precio de venta ML">
          Precio ML
          <input
            type="number"
            min="0"
            inputMode="numeric"
            className={styles.inputPrecio}
            placeholder="Mín."
            aria-label="Precio de venta ML mínimo"
            value={filtros.precio_min ?? ''}
            onChange={(e) => setFiltro('precio_min', e.target.value)}
          />
          <input
            type="number"
            min="0"
            inputMode="numeric"
            className={styles.inputPrecio}
            placeholder="Máx."
            aria-label="Precio de venta ML máximo"
            value={filtros.precio_max ?? ''}
            onChange={(e) => setFiltro('precio_max', e.target.value)}
          />
        </span>
        <label className={styles.check}>
          <input
            type="checkbox"
            checked={incluirImpresos}
            onChange={(e) => setFiltro('incluir_impresos', e.target.checked ? SI : '')}
          />
          Incluir ya impresos
        </label>
        <input
          type="search"
          className={styles.inputNumero}
          placeholder="N° de envío"
          aria-label="Número de envío"
          title="Busca uno o varios envíos por su número, también los ya despachados con copia guardada"
          maxLength={1000}
          value={numero}
          onChange={(e) => setNumero(e.target.value)}
        />
        <button className={styles.boton} onClick={cargar} disabled={loading}>
          <RefreshCw size={14} /> Actualizar
        </button>
        <button
          className={styles.botonPrimario}
          onClick={() => imprimir(aImprimir, 'seleccion', 'seleccion')}
          disabled={imprimiendo || sinTipo || aImprimir.length === 0}
          title={motivoTipo}
        >
          <Printer size={14} /> Imprimir seleccionadas ({aImprimir.length})
        </button>
        <button
          type="button"
          className={styles.boton}
          onClick={() => descargarCopias(aDescargar)}
          disabled={aDescargar.length === 0}
          title="Descargar en un archivo las copias de las ya impresas que tildaste"
        >
          <Download size={14} aria-hidden="true" /> Descargar seleccionadas ({aDescargar.length})
        </button>
        <button type="button" className={styles.boton} onClick={() => setHistorialAbierto(true)}>
          <History size={14} aria-hidden="true" /> Historial de impresiones
        </button>
      </div>

      {sinTipo && envios.length > 0 && <p className={styles.avisoTipo}>{MOTIVO_TIPO}.</p>}

      <AvisoFueraDeZona
        logistica={nombreLogistica(mensajeria)}
        envios={fueraDeZona.map((e) => ({
          shipping_id: e.shipment_id,
          zona: e.fuera_de_zona,
          detalle: e.productos.map((x) => `${x.cantidad} × ${x.codigo}`).join(', '),
        }))}
        onAsignarIgual={asignarIgual}
      >
        Quedan aparte: elegiles otra mensajería, o asignalos igual para imprimirlos con esta.
      </AvisoFueraDeZona>

      <div className={styles.impresora}>
        {zebra.estado === 'buscando' && <span>Buscando impresora Zebra…</span>}
        {zebra.estado === 'ok' && zebra.impresoras.length === 1 && <span>Impresora: {zebra.impresoras[0].name}</span>}
        {zebra.estado === 'ok' && zebra.impresoras.length > 1 && (
          <label className={styles.check}>
            Impresora
            <select
              className={styles.select}
              aria-label="Impresora"
              value={zebra.impresoras.some((p) => p.uid === impresora) ? impresora : zebra.impresoras[0].uid}
              onChange={(e) => {
                guardarImpresora(e.target.value);
                setImpresora(e.target.value);
              }}
            >
              {zebra.impresoras.map((p) => (
                <option key={p.uid} value={p.uid}>{p.name}</option>
              ))}
            </select>
          </label>
        )}
        {zebra.estado === 'ok' && zebra.impresoras.length === 0 && (
          <span>Zebra Browser Print no ve ninguna impresora: las etiquetas se descargan como archivo.</span>
        )}
        {zebra.estado === 'permiso' && (
          <span>Zebra Browser Print está pidiendo permiso para este sitio: aceptá el aviso en esta PC.</span>
        )}
        {zebra.estado === 'no_disponible' && (
          <span>Sin Zebra Browser Print en esta PC: las etiquetas se descargan como archivo.</span>
        )}
        {zebra.estado !== 'buscando' && (zebra.estado !== 'ok' || zebra.impresoras.length === 0) && (
          <button type="button" className={styles.boton} onClick={buscarImpresoras}>
            Buscar impresora de nuevo
          </button>
        )}
        {zebra.estado !== 'ok' && zebra.estado !== 'buscando' && (
          <button type="button" className={styles.link} onClick={() => setGuiaAbierta(true)}>
            Cómo instalar Zebra Browser Print
          </button>
        )}
      </div>

      {pendientes.map((pendiente) => (
        <div key={pendiente.clave} className={`${styles.mensaje} ${styles.aviso}`} role="alert">
          <p className={styles.textoPendiente}>
            {pendiente.nombre}: {MENSAJE_PENDIENTE[pendiente.estado]}
          </p>
          <div className={styles.acciones}>
            <button type="button" className={styles.botonPrimario} onClick={() => enviar(pendiente)}>
              <Printer size={14} /> Reintentar
            </button>
            <button type="button" className={styles.boton} onClick={() => descargarPendiente(pendiente)}>
              Descargar .zpl
            </button>
          </div>
        </div>
      ))}

      {mensaje && (
        <div className={`${styles.mensaje} ${styles[mensaje.tipo]}`} role="status">
          {mensaje.texto}
          {reintento && (
            <div className={styles.acciones}>
              <button
                type="button"
                className={styles.botonPrimario}
                disabled={imprimiendo}
                onClick={() =>
                  imprimirYAsignar(
                    reintento.ids,
                    reintento.nombre,
                    reintento.sobrescribir,
                    reintento.presetConMensajeria,
                    reintento.fechaEnvio,
                    reintento.pedido,
                  )
                }
              >
                <Printer size={14} /> Reintentar las que fallaron ({reintento.ids.length})
              </button>
            </div>
          )}
        </div>
      )}

      {confirmacion && (
        <ModalTesla
          isOpen
          onClose={() => setConfirmacion(null)}
          title="Cambiar la mensajería"
          size="sm"
          closeOnOverlay={false}
          footer={
            <div className="btn-group-tesla right">
              <button type="button" className="btn-tesla ghost sm" onClick={() => setConfirmacion(null)}>
                Cancelar
              </button>
              <button type="button" className="btn-tesla outline sm" onClick={() => confirmar(false)}>
                Mantener la actual
              </button>
              {puedeSobrescribir && (
                <button type="button" className="btn-tesla outline-subtle-primary sm" onClick={() => confirmar(true)}>
                  Cambiar a {confirmacion.mensajeria}
                </button>
              )}
            </div>
          }
        >
          <p>
            {confirmacion.cambiarian.length === 1
              ? '1 envío ya tiene otra mensajería.'
              : `${confirmacion.cambiarian.length} envíos ya tienen otra mensajería.`}{' '}
            {puedeSobrescribir ? (
              <>
                ¿Los cambiamos a <strong>{confirmacion.mensajeria}</strong> al imprimir? Si los mantenés, la mensajería
                del preset se asigna solo al resto.
              </>
            ) : (
              <>
                Cambiar una mensajería ya asignada pide el permiso de asignar logística: esos mantienen la suya y{' '}
                <strong>{confirmacion.mensajeria}</strong> se asigna solo al resto.
              </>
            )}
          </p>
        </ModalTesla>
      )}

      {paraCuando && (
        <ModalTesla
          isOpen
          onClose={() => setParaCuando(null)}
          title="¿Para cuándo?"
          size="sm"
          closeOnOverlay={false}
          footer={
            <div className="btn-group-tesla right">
              <button type="button" className="btn-tesla ghost sm" onClick={() => setParaCuando(null)}>
                Cancelar
              </button>
              <button
                type="button"
                className="btn-tesla outline-subtle-primary sm"
                onClick={confirmarParaCuando}
                disabled={!fechaDe(fecha)}
              >
                Imprimir
              </button>
            </div>
          }
        >
          <fieldset className={styles.paraCuando}>
            <legend>Fecha de envío de los que se cargan con esta impresión</legend>
            {[
              ['hoy', 'Hoy'],
              ['manana', 'Mañana'],
              ['elegir', 'Elegir fecha'],
            ].map(([opcion, label]) => (
              <label key={opcion} className={styles.check}>
                <input
                  type="radio"
                  name="para-cuando"
                  value={opcion}
                  checked={fecha.opcion === opcion}
                  onChange={() => setFecha((prev) => ({ ...prev, opcion }))}
                />
                {label}
              </label>
            ))}
            {fecha.opcion === 'elegir' && (
              <input
                type="date"
                aria-label="Fecha de envío"
                min={diaLocal()}
                value={fecha.elegida}
                onChange={(e) => setFecha((prev) => ({ ...prev, elegida: e.target.value }))}
              />
            )}
            {!paraCuando.pedido?.reimpresion && (
              <p className={styles.ayudaFecha}>Una reimpresión conserva la fecha de su primera impresión.</p>
            )}
          </fieldset>
        </ModalTesla>
      )}

      {reimpresion && (
        <ModalTesla
          isOpen
          onClose={() => setReimpresion(null)}
          title="Reimprimir etiqueta"
          size="sm"
          closeOnOverlay={false}
          footer={
            <div className="btn-group-tesla right">
              <button type="button" className="btn-tesla ghost sm" onClick={() => setReimpresion(null)}>
                Cancelar
              </button>
              <button type="button" className="btn-tesla outline-subtle-primary sm" onClick={confirmarReimpresion}>
                Reimprimir
              </button>
            </div>
          }
        >
          <p>
            El envío <strong>{reimpresion.shipment_id}</strong> ya se imprimió. ¿Imprimir su etiqueta de nuevo? Queda en el
            historial como reimpresión.
          </p>
          <p>
            {fechaOriginal(reimpresion.fecha_envio_original)
              ? `Se va a reimprimir con la fecha de su primera impresión: ${fechaOriginal(reimpresion.fecha_envio_original)}.`
              : 'No tiene fecha de una primera impresión: elegí para cuándo.'}
          </p>
          {reimpresion.fuera === 'despachado' && (
            <p>Ya se despachó: se imprime la copia guardada.</p>
          )}
        </ModalTesla>
      )}

      {historialAbierto && <HistorialImpresiones onClose={() => setHistorialAbierto(false)} />}

      {guiaAbierta && <ZebraGuiaModal onClose={() => setGuiaAbierta(false)} />}

      {!loading && !fallo && grupos.length === 0 && (
        <p className={styles.vacio}>
          {buscar
            ? `No encontramos ese envío: no hay que despacharlo ${verProximo ? 'ese día' : 'hoy'} ni tiene una copia guardada.`
            : `No hay etiquetas ${verProximo ? `${deQueDia(diaDeLaVista)} ` : ''}para imprimir.`}
        </p>
      )}

      {grupos.map((t) => (
        <section key={t.key} className={styles.tamano} aria-label={t.label}>
          <header className={styles.tamanoHeader}>
            <h3>
              {t.label} <span className={styles.conteo}>· {t.envios.length} envíos · {unidades(t.envios)} u.</span>
            </h3>
            <button
              className={styles.botonPrimario}
              onClick={() => imprimir(lote(t.envios).ids, `lote-${t.key}`, 'lote')}
              disabled={lote(t.envios).disabled}
              title={lote(t.envios).title}
            >
              <Printer size={14} /> Imprimir lote {t.label.toLowerCase()}
            </button>
          </header>
          {t.subgrupos.map((g) =>
            g.label === null ? (
              <Fragment key={g.key || 'todos'}>{productosDe(t, g)}</Fragment>
            ) : (
              <section key={g.key} className={styles.subgrupo} aria-label={`${t.label} · ${g.label}`}>
                <header className={styles.subgrupoHeader}>
                  <h4>
                    {g.label} <span className={styles.conteo}>· {g.envios.length} envíos · {unidades(g.envios)} u.</span>
                  </h4>
                  <button
                    className={styles.boton}
                    onClick={() => imprimir(lote(g.envios).ids, `lote-${t.key}-${g.key.replace(/\|/g, '-')}`, 'lote')}
                    disabled={lote(g.envios).disabled}
                    title={lote(g.envios).title}
                  >
                    <Printer size={14} /> Imprimir lote {g.label.toLowerCase()}
                  </button>
                </header>
                {productosDe(t, g)}
              </section>
            ),
          )}
        </section>
      ))}

      {retenidas.length > 0 && (
        <section className={styles.tamano} aria-label="ML todavía no la habilita">
          <header className={styles.tamanoHeader}>
            <h3>
              ML todavía no la habilita <span className={styles.conteo}>· {retenidas.length} envíos</span>
            </h3>
          </header>
          <ul className={`${styles.envios} ${styles.retenidas}`}>
            {retenidas.map((e) => (
              <li key={e.shipment_id}>
                <span>{e.shipment_id}</span>
                <span className={styles.tipo}>{e.tipo}</span>
                <span className={styles.despacho}>
                  {fechaOriginal(e.habilita_el)
                    ? `Se habilita el ${fechaOriginal(e.habilita_el).slice(0, 5)}`
                    : 'ML no dice cuándo la habilita'}
                </span>
                <span className={styles.detalle}>{e.productos.map((x) => `${x.cantidad} × ${x.codigo}`).join(', ')}</span>
              </li>
            ))}
          </ul>
        </section>
      )}
    </div>
  );
}
