/**
 * TacticalNuevo — the "Nuevo tactical" screen (tactical T2), built from the owner-approved OpenDesign screens
 * handoffs/diseno-tactical/nuevo-tactical-aprobado.html (sell out) and nuevo-tactical-sell-in-aprobado.html (sell in).
 *
 * The tactical's data (type, name, brand, validity, currency, conditions) and all its lines are created in one step
 * with `POST /tacticals`. `?tipo=sell_in|sell_out` picks the type it opens on; a type the user cannot manage is off.
 * `?renovar=<id>` (Renovar, tacticals F1) opens it prefilled from that tactical (`renovacionDe`), dates empty: saving
 * creates a NEW tactical and leaves the old one as it is.
 * `?editar=<id>` (Editar, SISO S8) opens it prefilled from that tactical with its dates and invoices (`edicionDe`):
 * after a confirmation that names what is recomputed (`impactoDe`), saving replaces that same tactical
 * (`PUT /tacticals/{id}`), as if it were loaded again from scratch. A collected tactical opens the same full form
 * (owner 18/12): it saves only the name, the note, the end date and the caps (`PATCH`), and asks to undo the
 * collection first for any other change.
 * A per-unit invoice line with products left without an amount names them in a dialog before saving (owner 2026-12-29);
 * the user may go on.
 */
import { useEffect, useMemo, useState } from 'react';
import { useNavigate, useSearchParams } from 'react-router-dom';
import { usePermisos } from '../contexts/PermisosContext';
import { productosAPI } from '../services/api';
import { tacticalsAPI } from '../services/tacticalsAPI';
import { apiErrorMessage } from '../utils/apiErrorMessage';
import TacticalDatos from '../components/tactical/TacticalDatos';
import TacticalConfirmarEdicion from '../components/tactical/TacticalConfirmarEdicion';
import TacticalConfirmarSinMonto from '../components/tactical/TacticalConfirmarSinMonto';
import AvisoAprobacion from '../components/tacticals/AvisoAprobacion';
import { cambiosSeguros } from '../components/tacticals/tacticalEditar';
import TacticalDescartar from '../components/tactical/TacticalDescartar';
import TacticalLinea from '../components/tactical/TacticalLinea';
import {
  conLineaDeLaPantalla,
  copiarLinea,
  cuerpoDe,
  dinero,
  lineasPara,
  maximoTotal,
  nuevaLinea,
  numeroDe,
  faltantesDeForm,
  faltantesDeLinea,
  porFactura,
  problemaDe,
  productosSinMonto,
  topesDeLineas,
  unidadesDelTope,
} from '../components/tactical/tacticalLineas';
import { ALCANCE_INICIAL, ALCANCE_POR_TIENDA, contadoresDelTope } from '../components/tactical/tacticalTiendas';
import { conFacturas, edicionDe, impactoDe, renovacionDe } from '../components/tactical/tacticalRenovar';
import { useTiendasOficiales } from '../hooks/useTiendasOficiales';
import styles from './TacticalNuevo.module.css';

const TIPOS = {
  sell_in: {
    label: 'Sell in',
    permiso: 'sell_in.gestionar',
    moneda: 'ARS',
    subtitulo: 'Baja el costo de lo que vendés en el rango. Cargá el tactical y sus líneas en un solo paso.',
    hint: 'Cada línea es un producto, varios productos, una marca, una categoría o una factura, con su monto y sus topes. Los topes cortan en lo que pase primero.',
    volver: '/sell-in?tab=tacticals',
  },
  sell_out: {
    label: 'Sell out',
    permiso: 'sell_out.gestionar',
    moneda: 'USD',
    subtitulo: 'La marca te paga por cada unidad vendida en el rango. Cargá el tactical y sus líneas en un solo paso.',
    hint: 'Cada línea es un producto, varios productos, una marca o una categoría, con su monto y sus topes. Los topes cortan en lo que pase primero.',
    volver: '/sell-in?tab=tacticals',
  },
};

const ddmm = (iso) => (iso ? iso.split('-').reverse().slice(0, 2).join('/') : '—');
const plural = (n, uno, varios) => (n === 1 ? uno : varios);

function tipoInicial(pedido, puede) {
  if (puede(pedido)) return pedido;
  return ['sell_in', 'sell_out'].find(puede) ?? pedido;
}

/** Products a line names, as the sell out summary counts them: a shared line counts its products once each too. */
const productosDe = (linea) => (linea.alcance === 'productos' ? linea.productos.length : 0);

function Resumen({ tipo, form, lineas, contadores = 1 }) {
  const n = lineas.length;
  if (tipo === 'sell_in') {
    return (
      <>
        <span>
          <b>{n}</b> {plural(n, 'línea', 'líneas')}
        </span>
        <span className={styles.dot}>·</span>
        <span>
          {form.marcas.length > 1 ? 'Marcas' : 'Marca'} <b>{form.marcas.join(', ') || '—'}</b>
        </span>
        <span className={styles.dot}>·</span>
        <span className={styles.big}>
          {porFactura(form, lineas) ? (
            <b>Por factura</b>
          ) : (
            <>
              <b>{ddmm(form.fechaDesde)}</b> al <b>{ddmm(form.fechaHasta)}</b>
            </>
          )}
        </span>
      </>
    );
  }
  const productos = lineas.reduce((a, l) => a + productosDe(l), 0);
  const unidades = lineas.reduce((a, l) => a + unidadesDelTope(l), 0) * contadores;
  const maximo = maximoTotal(lineas, contadores);
  return (
    <>
      <span>
        <b>{n}</b> {plural(n, 'línea', 'líneas')}
      </span>
      <span className={styles.dot}>·</span>
      <span>
        <b>{productos}</b> {plural(productos, 'producto', 'productos')}
      </span>
      <span className={styles.dot}>·</span>
      <span>
        Tope total <b>{unidades.toLocaleString('es-AR')}</b> unidades
      </span>
      <span className={styles.dot}>·</span>
      <span className={styles.big}>
        Máximo a cobrar <b>{dinero(form.moneda, maximo)}</b>
        {contadores > 1 && ` (${contadores} topes, uno por tienda o canal)`}
      </span>
    </>
  );
}

/**
 * What the invoice lines of an edited tactical leave to review (sell in factura items): the items a later invoice
 * brought that have no value yet ("Ítem nuevo sin cargar", owner L3 Q4) and the items whose % purchase got no % for
 * costo SI. Null when there is nothing.
 */
function aRevisar(tactical) {
  const suma = (campo) => (tactical?.lineas ?? []).reduce((a, l) => a + (l[campo] ?? 0), 0);
  const nuevos = suma('items_sin_cargar');
  const sinPorcentaje = suma('items_sin_porcentaje');
  const partes = [
    nuevos ? `${nuevos} ${nuevos === 1 ? 'ítem nuevo sin cargar' : 'ítems nuevos sin cargar'}` : null,
    sinPorcentaje ? `${sinPorcentaje} sin % para costo SI` : null,
  ].filter(Boolean);
  return partes.length ? `Hay ítems para revisar en las facturas de este tactical: ${partes.join(', ')}.` : null;
}

export default function TacticalNuevo() {
  const navigate = useNavigate();
  const [params] = useSearchParams();
  const { tienePermiso } = usePermisos();
  const puede = (tipo) => tienePermiso(TIPOS[tipo].permiso);
  const pedido = params.get('tipo') === 'sell_in' ? 'sell_in' : 'sell_out';

  const [form, setForm] = useState(() => {
    const tipo = tipoInicial(pedido, puede);
    return {
      tipo,
      nombre: '',
      marcas: [],
      referencia: '',
      fechaDesde: '',
      fechaHasta: '',
      moneda: TIPOS[tipo].moneda,
      tcModo: 'al_cobro',
      tipoCambio: '',
      incluyeIva: false,
      acumulable: true,
      ...ALCANCE_INICIAL,
      nota: '',
    };
  });
  const [lineas, setLineas] = useState(() => [nuevaLinea()]);
  const [grillas, setGrillas] = useState({}); // the rows each invoice grid shows, for the notice of the empty ones
  const [abierta, setAbierta] = useState(null);
  const [marcas, setMarcas] = useState([]);
  const [categorias, setCategorias] = useState([]);
  const [error, setError] = useState(null);
  // After a failed create/save validation, paint incomplete fields until the next successful check.
  const [marcarFaltantes, setMarcarFaltantes] = useState(false);
  const [enviando, setEnviando] = useState(false);
  const [descartar, setDescartar] = useState(false);
  const { grupos: gruposTiendas, activas: tiendasOficialesActivas, loaded: tiendasCargadas } = useTiendasOficiales();
  const ejemploTope = lineas.map((l) => numeroDe(l.topeUnidades)).find((n) => n != null && n > 0) ?? null;
  // Stores apply only to sell out (owner, 2026-11-10): a sell in tactical lowers the cost of every sale.
  const alcancePorTienda = ALCANCE_POR_TIENDA && form.tipo === 'sell_out';
  const contadores = contadoresDelTope({
    alcancePorTienda,
    todasTiendas: form.todasTiendas !== false,
    seleccionKeys: form.tiendaKeys ?? ALCANCE_INICIAL.tiendaKeys,
    grupos: gruposTiendas,
    tiendasActivas: tiendasOficialesActivas.length,
    topeCompartido: Boolean(form.topeCompartido),
  });

  const editar = params.get('editar');
  const renovar = editar ? null : params.get('renovar');
  const desde = editar ?? renovar;
  // Renovar and Editar draw no form until the tactical arrives: what the user typed meanwhile would be overwritten.
  const [cargando, setCargando] = useState(Boolean(desde));
  const [aRenovar, setARenovar] = useState(null);
  const [original, setOriginal] = useState(null); // the tactical being edited, for the confirmation
  const [inicial, setInicial] = useState(null); // its form as loaded: a collected one sends only what changed safely
  const [confirmar, setConfirmar] = useState(false);
  // The tactical is read once; its stores map to the picker's groups once those arrive too.
  useEffect(() => {
    if (!desde) return undefined;
    let activo = true;
    tacticalsAPI
      .detalle(desde)
      .then(({ data }) => activo && setARenovar(data))
      .catch(() => {
        if (!activo) return;
        setError(editar ? 'No se pudo cargar el tactical a editar.' : 'No se pudo cargar el tactical a renovar.');
        setCargando(false);
      });
    return () => {
      activo = false;
    };
  }, [desde, editar]);
  useEffect(() => {
    if (!aRenovar || !tiendasCargadas) return;
    const cargado = (editar ? edicionDe : renovacionDe)(aRenovar, gruposTiendas);
    const lineasCargadas = cargado.lineas.length ? cargado.lineas : [nuevaLinea(cargado.form.marcas[0])];
    setForm(cargado.form);
    setLineas(lineasCargadas);
    if (editar) {
      setOriginal(aRenovar);
      setInicial({ form: cargado.form, lineas: lineasCargadas });
    }
    setARenovar(null);
    setCargando(false);
  }, [aRenovar, tiendasCargadas, gruposTiendas, editar]);
  // An edited invoice line shows its invoice with the picker's details (provider, date) once the search answers.
  const numerosDeFactura = original
    ? original.lineas.filter((l) => l.alcance === 'factura' && l.pedido_numero).map((l) => l.pedido_numero)
    : [];
  const claveFacturas = numerosDeFactura.join('|');
  useEffect(() => {
    if (!claveFacturas) return undefined;
    let activo = true;
    Promise.all(claveFacturas.split('|').map((n) => tacticalsAPI.buscarFacturas(n).catch(() => [])))
      .then((resultados) => activo && setLineas((ls) => conFacturas(ls, resultados.flat())))
      .catch(() => {});
    return () => {
      activo = false;
    };
  }, [claveFacturas]);
  useEffect(() => {
    let activo = true;
    productosAPI
      .marcas()
      .then(({ data }) => activo && setMarcas(data?.marcas ?? []))
      .catch(() => activo && setMarcas([]));
    productosAPI
      .categorias()
      .then(({ data }) => activo && setCategorias(data?.categorias ?? []))
      .catch(() => activo && setCategorias([]));
    return () => {
      activo = false;
    };
  }, []);

  const tipo = TIPOS[form.tipo];
  const revisar = aRevisar(original);
  const sinMonto = form.tipo === 'sell_in' ? productosSinMonto(lineas, grillas) : [];
  const marcasDelSelect = useMemo(() => marcas.map((m) => (typeof m === 'string' ? m : m.marca ?? m.nombre)), [marcas]);

  const cambiarTipo = (nuevo) => {
    setAbierta(null);
    setForm((f) => ({ ...f, tipo: nuevo, moneda: TIPOS[nuevo].moneda }));
    setLineas((ls) => lineasPara(nuevo, ls));
  };

  const cambiarLinea = (linea) => setLineas((ls) => ls.map((l) => (l.id === linea.id ? linea : l)));
  const duplicar = (index) =>
    setLineas((ls) => [...ls.slice(0, index + 1), copiarLinea(ls[index]), ...ls.slice(index + 1)]);
  const eliminar = (id) => {
    if (abierta === id) setAbierta(null);
    setLineas((ls) => ls.filter((l) => l.id !== id));
  };
  const agregarLinea = () => {
    const linea = nuevaLinea(form.marcas[0]);
    setLineas((ls) => [...ls, linea]);
    setAbierta(linea.id);
  };

  const crear = () => {
    const problema = problemaDe(form, lineas);
    if (problema) {
      setError(problema);
      setMarcarFaltantes(true);
      return;
    }
    setError(null);
    setMarcarFaltantes(false);
    if (editar && original?.cobranza) {
      guardarCobrado();
      return;
    }
    if (editar) {
      setConfirmar(true);
      return;
    }
    if (sinMonto.length) {
      setConfirmar(true);
      return;
    }
    crearTactical();
  };

  const crearTactical = async () => {
    const { body, origen } = cuerpoDe(form, lineas, gruposTiendas, alcancePorTienda);
    setEnviando(true);
    try {
      await tacticalsAPI.crear(body);
      const aviso =
        form.tipo === 'sell_in'
          ? `Tactical creado: ${body.nombre} · ${lineas.length} ${plural(lineas.length, 'línea', 'líneas')} · ${porFactura(form, lineas) ? 'baja el costo de sus facturas hasta vender sus unidades' : `baja el costo del ${ddmm(form.fechaDesde)} al ${ddmm(form.fechaHasta)}`}.`
          : `Tactical creado: ${body.nombre} · ${lineas.length} ${plural(lineas.length, 'línea', 'líneas')} · máximo a cobrar ${dinero(form.moneda, maximoTotal(lineas, contadores))}.`;
      // A new tactical applies nothing until it is approved (tacticals approval S2).
      navigate(tipo.volver, { state: { aviso: `${aviso} Queda pendiente de aprobación.` } });
    } catch (err) {
      setConfirmar(false);
      setError(conLineaDeLaPantalla(apiErrorMessage(err, 'No se pudo crear el tactical.'), origen));
      setEnviando(false);
    }
  };

  // A collected tactical keeps its money until the collection is undone (S8, D1; owner 18/12 the full form anyway):
  // the safe fields go with PATCH, no confirmation (nothing is recomputed); any other change is refused here.
  const guardarCobrado = async () => {
    const { body, origen } = cuerpoDe(form, lineas, gruposTiendas, alcancePorTienda);
    const antes = cuerpoDe(inicial.form, inicial.lineas, gruposTiendas, ALCANCE_POR_TIENDA && inicial.form.tipo === 'sell_out').body;
    const cambios = cambiosSeguros(antes, body);
    if (!cambios) {
      setError('El tactical está cobrado: solo se guardan el nombre, la nota, la fecha hasta y los topes. Para cambiar el resto, primero deshacé el cobro.');
      return;
    }
    setEnviando(true);
    try {
      if (Object.keys(cambios).length) await tacticalsAPI.editar(editar, cambios);
      const aviso = `Tactical actualizado: ${body.nombre} · ${lineas.length} ${plural(lineas.length, 'línea', 'líneas')}.`;
      navigate(tipo.volver, { state: { aviso } });
    } catch (err) {
      setError(conLineaDeLaPantalla(apiErrorMessage(err, 'No se pudieron guardar los cambios.'), origen));
      setEnviando(false);
    }
  };

  const guardar = async () => {
    const { body, origen } = cuerpoDe(form, lineas, gruposTiendas, alcancePorTienda);
    setEnviando(true);
    try {
      const { data } = await tacticalsAPI.reemplazar(editar, body);
      // A money change sends an approved tactical back to pending (tacticals approval S4): the notice says so.
      const volvio = original?.estado === 'activo' && data?.estado === 'pendiente';
      const aviso = `Tactical actualizado: ${body.nombre} · ${lineas.length} ${plural(lineas.length, 'línea', 'líneas')}.${volvio ? ' Volvió a quedar pendiente de aprobación.' : ''}`;
      navigate(tipo.volver, { state: { aviso } });
    } catch (err) {
      setConfirmar(false);
      setError(conLineaDeLaPantalla(apiErrorMessage(err, 'No se pudieron guardar los cambios.'), origen));
      setEnviando(false);
    }
  };

  if (!puede('sell_in') && !puede('sell_out')) {
    return (
      <div className={styles.shell}>
        <header className={styles.pageHead}>
          <h1>Nuevo tactical</h1>
        </header>
        <div className={styles.error} role="alert">
          No tenés permiso para crear tacticals.
        </div>
      </div>
    );
  }

  const botonCrear = (
    <button type="button" className={styles.primary} onClick={crear} disabled={enviando || cargando}>
      {editar ? (enviando ? 'Guardando…' : 'Guardar cambios') : enviando ? 'Creando…' : 'Crear tactical'}
    </button>
  );

  return (
    <div className={styles.shell}>
      <header className={styles.pageHead}>
        <div>
          <h1>{editar ? 'Editar tactical' : 'Nuevo tactical'}</h1>
          <p>
            {editar
              ? 'Cambiá lo que necesites, también el tipo: al guardar se vuelve a cargar como si lo crearas de cero.'
              : tipo.subtitulo}
          </p>
        </div>
        <div className={styles.headActions}>
          <button type="button" className={styles.ghost} onClick={() => setDescartar(true)}>
            Cancelar
          </button>
          {botonCrear}
        </div>
      </header>

      {(!editar || original) && <AvisoAprobacion editando={Boolean(editar)} estado={original?.estado} cobrado={Boolean(original?.cobranza)} />}

      {error && (
        <div className={styles.error} role="alert">
          {error}
        </div>
      )}

      {cargando ? (
        <div className={styles.cargando} role="status">
          {editar ? 'Cargando el tactical a editar…' : 'Cargando el tactical a renovar…'}
        </div>
      ) : (
        <>
          <TacticalDatos
            form={form}
            onChange={(cambios) => setForm((f) => ({ ...f, ...cambios }))}
            onTipo={cambiarTipo}
            tiposNoDisponibles={Object.keys(TIPOS).filter((t) => !puede(t))}
            marcas={marcasDelSelect}
            gruposTiendas={gruposTiendas}
            tiendasActivas={tiendasOficialesActivas.length}
            ejemploTope={ejemploTope}
            topesLineas={topesDeLineas(lineas, form.moneda)}
            alcancePorTienda={alcancePorTienda}
            porFactura={porFactura(form, lineas)}
            faltantes={marcarFaltantes ? faltantesDeForm(form, lineas) : []}
          />

          <section className={styles.card} aria-labelledby="tactical-lineas">
            <div className={styles.cardHead}>
              <h2 id="tactical-lineas">Líneas</h2>
              <p className={styles.hint}>{tipo.hint}</p>
              {revisar && <p className={styles.hint}>{revisar}</p>}
            </div>
            <div className={styles.linesScroll}>
              <div className={`${styles.tbl} ${form.tipo === 'sell_in' ? styles.tblSellin : ''}`}>
                <div className={styles.tblHead} aria-hidden="true">
                  <div>#</div>
                  <div>Alcance</div>
                  <div>Qué incluye</div>
                  <div className={styles.num}>Monto</div>
                  <div className={styles.num}>Tope unidades</div>
                  <div className={styles.num}>{`Tope monto (${form.moneda})`}</div>
                  <div>Tope</div>
                  <div className={styles.num}>Máximo a cobrar</div>
                  <div />
                </div>
                {lineas.map((linea, index) => (
                  <TacticalLinea
                    key={linea.id}
                    linea={linea}
                    n={index + 1}
                    tipo={form.tipo}
                    moneda={form.moneda}
                    tcModo={form.tcModo}
                    marcas={marcasDelSelect}
                    categorias={categorias}
                    abierto={abierta === linea.id}
                    onAbrir={() => setAbierta(linea.id)}
                    onCerrar={() => setAbierta(null)}
                    onCambiar={cambiarLinea}
                    onGrillas={setGrillas}
                    onDuplicar={() => duplicar(index)}
                    onEliminar={() => eliminar(linea.id)}
                    contadores={contadores}
                    faltantes={marcarFaltantes ? faltantesDeLinea(form, linea) : []}
                  />
                ))}
                <div className={styles.tblFoot}>
                  <button type="button" className={styles.addLine} onClick={agregarLinea}>
                    + Agregar línea
                  </button>
                </div>
              </div>
            </div>
          </section>

          <div className={styles.stickybar} data-testid="tactical-stickybar">
            <div className={styles.stickybarIn}>
              <div className={styles.summary} aria-live="polite">
                <Resumen tipo={form.tipo} form={form} lineas={lineas} contadores={contadores} />
              </div>
              {botonCrear}
            </div>
          </div>
        </>
      )}

      {descartar && (
        <TacticalDescartar
          edicion={Boolean(editar)}
          onSeguir={() => setDescartar(false)}
          onDescartar={() => navigate(tipo.volver)}
        />
      )}
      {confirmar && !editar && (
        <TacticalConfirmarSinMonto
          codigos={sinMonto}
          enviando={enviando}
          onSeguir={() => setConfirmar(false)}
          onCrear={crearTactical}
        />
      )}
      {confirmar && original && (
        <TacticalConfirmarEdicion
          impacto={impactoDe(original, form)}
          sinMonto={sinMonto}
          enviando={enviando}
          onSeguir={() => setConfirmar(false)}
          onGuardar={guardar}
        />
      )}
    </div>
  );
}
