import { useEffect, useId, useState } from 'react';
import { RefreshCw } from 'lucide-react';
import {
  productoCategoriasAPI,
  productoMaestroAPI,
  productoMarcasAPI,
  productoSpecsAPI,
  productoTnVinculosAPI,
} from '../../services/api';
import { apiErrorMessage } from '../../utils/apiErrorMessage';
import { EDITS_VACIOS, bodySpecs, completos, contarCambios, patchMaestro } from './fichaEdits';
import FichaGeneral from './FichaGeneral';
import FichaSpecs from './FichaSpecs';
import FichaVariantes from './FichaVariantes';
import FichaImagenes from './FichaImagenes';
import { plural } from './variantes';
import MercadoProducto from '../mercado/MercadoProducto';
import { productoDelMaestro } from '../mercado/mercadoFormato';
import { flechasTabs } from './tabs';
import m from './maestro.module.css';
import f from './Ficha.module.css';
import v from './FichaVariantes.module.css';

function Leyenda({ items }) {
  return (
    <div className={f.leyenda}>
      {items.map(([tag, cls, texto]) => (
        <span key={tag} className={f.leyendaItem}>
          <span className={`${m.tag} ${cls}`}>{tag}</span>
          {texto}
        </span>
      ))}
    </div>
  );
}

const LEYENDA_GENERAL = [
  ['GBP', m.oGbp, 'viene de GBP'],
  ['Overrideado', m.oOv, 'distinto de GBP'],
];

const LEYENDA_SPECS = [
  ['ML', m.oMl, 'publicación ganadora'],
  ['ERP', m.oGbp, 'nombre'],
  ['Combo', m.oTn, 'componentes'],
  ['Manual', m.oManual, 'a mano'],
];

const LEYENDA_VARIANTE = [
  ['Base', v.oBase, 'igual a la base'],
  ['Código', m.oOv, 'lo que cambia'],
];

const ORIGEN_LEYENDA = { ml: 'ML', erp_name: 'ERP', manual: 'Manual' };

/** The legend of the specs: in a variant, its base and its code, plus any other origin it has. */
function leyendaSpecs(specs) {
  if (!specs?.variante_de?.hereda) return LEYENDA_SPECS;
  const otros = new Set(specs.campos.map((c) => ORIGEN_LEYENDA[c.origen]));
  return [...LEYENDA_VARIANTE, ...LEYENDA_SPECS.filter(([tag]) => otros.has(tag))];
}

const AVISO_LECTURA = 'No se pudo volver a leer el producto: recargá la página para ver el costo SI nuevo';

function meta(maestro, vinculo, specs) {
  const { campos, lectura } = maestro;
  const cat = campos.categoria_id?.nombre;
  const sub = campos.subcategoria_id?.nombre;
  const partes = [`item ${maestro.item_id}`];
  if (cat) partes.push(sub ? `${cat} / ${sub}` : cat);
  if (campos.marca_id?.nombre) partes.push(campos.marca_id.nombre);
  partes.push(`${lectura.publicaciones_ml ?? 0} MLA`);
  if (vinculo?.tn) partes.push('Tienda Nube');
  if (specs?.variante_de) partes.push('variante');
  if (specs?.variantes?.length) partes.push(`base de ${plural(specs.variantes.length)}`);
  return partes.join(' · ');
}

/**
 * One product of the master (abm-productos S9-S13, the approved mock's right card): the General tab (GBP data with
 * overrides, units per box, Tienda Nube link, texts, read-only data) and, for notebooks and PCs, "Specs técnicas".
 * One "Guardar" sends the general changes (`PATCH .../maestro`) and the specs changes (`PUT /producto-specs`), only
 * what changed. Used by the "ABM de productos" page and by the Publicaciones ML product panel. Mount with
 * `key={itemId}`.
 *
 * @param {object} props
 * @param {number} props.itemId
 * @param {() => void} [props.onSaved] Called after a save, so a list can show the new name or completeness.
 * @param {boolean} [props.verMercado] The user has nubimetrics.ver: adds the "Mercado" tab (Nubimetrics, plan PR4),
 *   the market for the same EAN or model, asked on demand.
 * @param {(itemId: number) => void} [props.onAbrir] Opens the specs of another product: a variant's base, or a variant.
 * @param {'general' | 'specs'} [props.vistaInicial] The tab it opens on.
 */
export default function FichaProducto({ itemId, onSaved, verMercado = false, onAbrir, vistaInicial = 'general' }) {
  const baseId = useId();
  const [maestro, setMaestro] = useState(null);
  const [specs, setSpecs] = useState(null);
  const [info, setInfo] = useState({});
  const [vinculo, setVinculo] = useState(null);
  const [maestros, setMaestros] = useState({ marcas: [], categorias: [] });
  const [error, setError] = useState(null);
  // What failed to load stays on screen: a save clears only its own error.
  const [avisos, setAvisos] = useState([]);
  const [cargaError, setCargaError] = useState(null);
  const [edits, setEdits] = useState(EDITS_VACIOS);
  const [vista, setVista] = useState(vistaInicial);
  const [enviando, setEnviando] = useState(false);

  useEffect(() => {
    let vigente = true;
    productoMaestroAPI
      .leer(itemId)
      .then(({ data }) => {
        if (!vigente) return;
        setMaestro(data);
        if (!data.tipo_specs) return;
        productoSpecsAPI
          .leer(itemId)
          .then((r) => vigente && setSpecs(r.data))
          .catch(() => vigente && setAvisos((prev) => [...prev, 'No se pudieron cargar las specs']));
        productoSpecsAPI
          .campos()
          .then((r) => vigente && setInfo(Object.fromEntries(r.data.map((c) => [c.nombre, c]))))
          .catch(() => vigente && setAvisos((prev) => [...prev, 'No se pudieron cargar los tipos de las specs']));
      })
      .catch((err) => vigente && setCargaError(err?.response?.status === 404 ? 'El producto no existe en el ERP' : 'No se pudo cargar el producto. Probá de nuevo.'));
    productoTnVinculosAPI
      .leer(itemId)
      .then(({ data }) => vigente && setVinculo(data))
      .catch(() => vigente && setVinculo({ item_id: itemId, origen: null, tn: null, can_edit: false, sinLectura: true }));
    Promise.all([productoMarcasAPI.listar(), productoCategoriasAPI.listar()])
      .then(([marcas, categorias]) => vigente && setMaestros({ marcas: marcas.data, categorias: categorias.data }))
      .catch(() => vigente && setAvisos((prev) => [...prev, 'No se pudieron cargar las marcas y categorías: solo se ve el valor actual']));
    return () => {
      vigente = false;
    };
  }, [itemId]);

  if (cargaError) {
    return (
      <p className={m.feedback} role="alert">
        {cargaError}
      </p>
    );
  }
  if (!maestro) return <p className={f.cargando}>Cargando el producto…</p>;

  const tabGeneralId = `${baseId}-general`;
  const tabSpecsId = `${baseId}-specs`;
  const tabVariantesId = `${baseId}-variantes`;
  const tabImagenesId = `${baseId}-imagenes`;
  const tabMercadoId = `${baseId}-mercado`;
  const panelId = `${baseId}-panel`;

  const enSpecs = vista === 'specs' && specs != null;
  const enMercado = vista === 'mercado' && verMercado;
  const enVariantes = vista === 'variantes' && specs?.variantes?.length > 0;
  // The images are made in the base, for it and its variants.
  const conImagenes = maestro.tipo_specs === 'notebook' && specs != null && !specs.variante_de;
  const enImagenes = vista === 'imagenes' && conImagenes;
  const enGeneral = !enSpecs && !enMercado && !enVariantes && !enImagenes;
  const cambios = contarCambios(maestro, specs, edits);
  const editable = maestro.can_edit || maestro.can_edit_unidades || specs?.can_edit;
  const nombre = edits.general.nombre?.trim() || maestro.campos.nombre?.valor || `Producto ${itemId}`;
  const sinSpecsEdits = !Object.keys(edits.specs).length && !Object.keys(edits.noAplica).length;
  // The server refuses a category without its subcategory; a category with no active one cannot be saved.
  const categoriaSinSub =
    edits.general.subcategoria_id === ''
      ? (maestros.categorias.find((c) => String(c.id) === edits.general.categoria_id)?.nombre ?? 'La categoría')
      : null;
  const specsListos = specs ? (sinSpecsEdits ? specs.completos : completos(specs.campos, edits)) : null;

  const setGeneral = (def, value) => {
    const general = { ...edits.general, [def.key]: value };
    // A subcategory belongs to one category: a new category starts on its first active subcategory.
    if (def.key === 'categoria_id') {
      const subs = maestros.categorias.find((c) => String(c.id) === value)?.subcategorias?.filter((s) => s.activa) ?? [];
      const subActual = general.subcategoria_id ?? String(maestro.campos.subcategoria_id?.valor ?? '');
      if (!subs.some((s) => String(s.id) === subActual)) general.subcategoria_id = subs[0] ? String(subs[0].id) : '';
    }
    setEdits({ ...edits, general });
  };

  const volver = async (def) => {
    const general = { ...edits.general };
    delete general[def.key];
    setEdits({ ...edits, general });
    if (!maestro.campos[def.key]?.overrideado || enviando) return;
    setEnviando(true);
    setError(null);
    try {
      const { data } = await productoMaestroAPI.guardar(itemId, { [def.key]: null });
      setMaestro(data);
      onSaved?.();
    } catch (err) {
      setError(apiErrorMessage(err, 'No se pudo volver al valor de GBP. Probá de nuevo.'));
    } finally {
      setEnviando(false);
    }
  };

  const guardar = async () => {
    if (enviando) return;
    setEnviando(true);
    setError(null);
    try {
      const patch = patchMaestro(maestro, edits);
      const body = specs ? bodySpecs(specs.campos, edits) : null;
      if (patch) setMaestro((await productoMaestroAPI.guardar(itemId, patch)).data);
      if (body) setSpecs((await productoSpecsAPI.guardar(itemId, body)).data);
      setEdits(EDITS_VACIOS);
      onSaved?.();
    } catch (err) {
      setError(apiErrorMessage(err, 'No se pudo guardar. Probá de nuevo.'));
    } finally {
      setEnviando(false);
    }
  };

  // After a costo SI override is saved or removed: the read-only data (costo SI) comes again; pending edits stay.
  const recargarLectura = () => {
    productoMaestroAPI
      .leer(itemId)
      .then(({ data }) => setMaestro(data))
      .catch(() => setAvisos((prev) => (prev.includes(AVISO_LECTURA) ? prev : [...prev, AVISO_LECTURA])));
  };

  // A change of the specs apart from "Guardar": the pending edits stay.
  const cambiarSpecs = async (pedir, siFalla) => {
    if (enviando) return;
    setEnviando(true);
    setError(null);
    try {
      setSpecs((await pedir()).data);
      onSaved?.();
    } catch (err) {
      setError(apiErrorMessage(err, siFalla));
    } finally {
      setEnviando(false);
    }
  };

  const precargar = () => cambiarSpecs(() => productoSpecsAPI.precargar(itemId), 'No se pudo precargar. Probá de nuevo.');
  // Fixing is saving by hand the value on screen.
  const fijar = ({ campo, valor }) =>
    cambiarSpecs(() => productoSpecsAPI.guardar(itemId, { valores: { [campo]: valor }, no_aplica: {} }), 'No se pudo fijar. Probá de nuevo.');
  const soltar = ({ campo }) => cambiarSpecs(() => productoSpecsAPI.soltar(itemId, campo), 'No se pudo soltar. Probá de nuevo.');

  return (
    <>
      <div className={f.cabecera}>
        <div className={f.cabeceraFila}>
          <div className={f.titulo}>
            <h2 className={f.nombre}>{nombre}</h2>
            <p className={`${m.mono} ${f.meta}`}>{meta(maestro, vinculo, specs)}</p>
          </div>
          <div className={f.acciones}>
            {enSpecs && specs.can_edit && !specs.variante_de?.hereda && (
              <button className={`${m.btn} ${m.btnSecondary}`} type="button" disabled={enviando} onClick={precargar}>
                <RefreshCw size={16} strokeWidth={1.5} aria-hidden="true" />
                Precargar de nuevo
              </button>
            )}
            {editable && (
              <button className={`${m.btn} ${m.btnPrimary}`} type="button" disabled={cambios === 0 || enviando || categoriaSinSub != null} onClick={guardar}>
                {cambios === 0 ? 'Guardar' : `Guardar ${cambios} ${cambios === 1 ? 'cambio' : 'cambios'}`}
              </button>
            )}
          </div>
        </div>
        <div className={f.cabeceraFila}>
          <div role="tablist" aria-label="Secciones de la ficha" className={m.tablist} onKeyDown={flechasTabs}>
            <button
              id={tabGeneralId}
              type="button"
              role="tab"
              aria-selected={enGeneral}
              aria-controls={panelId}
              tabIndex={enGeneral ? 0 : -1}
              className={enGeneral ? `${m.tab} ${m.tabOn}` : m.tab}
              onClick={() => setVista('general')}
            >
              General
            </button>
            <button
              id={tabSpecsId}
              type="button"
              role="tab"
              aria-selected={enSpecs}
              aria-controls={panelId}
              tabIndex={enSpecs ? 0 : -1}
              disabled={!maestro.tipo_specs || !specs}
              className={enSpecs ? `${m.tab} ${m.tabOn}` : m.tab}
              onClick={() => setVista('specs')}
            >
              Specs técnicas {specs && <span className={m.tabCount}>{`${specsListos} / ${specs.total}`}</span>}
            </button>
            {specs?.variantes?.length > 0 && (
              <button
                id={tabVariantesId}
                type="button"
                role="tab"
                aria-selected={enVariantes}
                aria-controls={panelId}
                tabIndex={enVariantes ? 0 : -1}
                className={enVariantes ? `${m.tab} ${m.tabOn}` : m.tab}
                onClick={() => setVista('variantes')}
              >
                Variantes <span className={m.tabCount}>{specs.variantes.length}</span>
              </button>
            )}
            {conImagenes && (
              <button
                id={tabImagenesId}
                type="button"
                role="tab"
                aria-selected={enImagenes}
                aria-controls={panelId}
                tabIndex={enImagenes ? 0 : -1}
                className={enImagenes ? `${m.tab} ${m.tabOn}` : m.tab}
                onClick={() => setVista('imagenes')}
              >
                Imágenes
              </button>
            )}
            {verMercado && (
              <button
                id={tabMercadoId}
                type="button"
                role="tab"
                aria-selected={enMercado}
                aria-controls={panelId}
                tabIndex={enMercado ? 0 : -1}
                className={enMercado ? `${m.tab} ${m.tabOn}` : m.tab}
                onClick={() => setVista('mercado')}
              >
                Mercado
              </button>
            )}
          </div>
          {(enGeneral || enSpecs) && <Leyenda items={enSpecs ? leyendaSpecs(specs) : LEYENDA_GENERAL} />}
        </div>
        {error && (
          <p className={m.feedback} role="alert">
            {error}
          </p>
        )}
        {avisos.map((aviso) => (
          <p key={aviso} className={m.feedback} role="alert">
            {aviso}
          </p>
        ))}
        {(enSpecs || enVariantes) &&
          specs.avisos?.map((aviso) => (
            <p key={aviso} className={v.revisar}>
              {aviso}
            </p>
          ))}
        {categoriaSinSub && (
          <p className={m.feedback} role="alert">
            {categoriaSinSub} no tiene subcategorías activas: elegí otra categoría
          </p>
        )}
      </div>

      <div role="tabpanel" id={panelId} aria-labelledby={enSpecs ? tabSpecsId : enVariantes ? tabVariantesId : enImagenes ? tabImagenesId : enMercado ? tabMercadoId : tabGeneralId}>
        {enMercado ? (
          <MercadoProducto {...productoDelMaestro(maestro)} />
        ) : enVariantes ? (
          <FichaVariantes
            specs={specs}
            info={info}
            onAbrir={onAbrir}
            onSpecs={(data) => {
              setSpecs(data);
              onSaved?.();
            }}
          />
        ) : enImagenes ? (
          <FichaImagenes itemId={itemId} specs={specs} onSpecs={() => setVista('specs')} onAbrir={onAbrir} />
        ) : enSpecs ? (
          <FichaSpecs
            specs={specs}
            info={info}
            edits={edits}
            onValor={(campo, value) => setEdits({ ...edits, specs: { ...edits.specs, [campo]: value } })}
            onNoAplica={(campo, value) => setEdits({ ...edits, noAplica: { ...edits.noAplica, [campo]: value } })}
            onFijar={fijar}
            onSoltar={soltar}
            enviando={enviando}
            onAbrir={onAbrir}
          />
        ) : (
          <FichaGeneral
            maestro={maestro}
            edits={edits}
            maestros={maestros}
            vinculo={vinculo}
            onCampo={setGeneral}
            onVolver={volver}
            onTexto={(clave, edit) => setEdits({ ...edits, textos: { ...edits.textos, [clave]: edit } })}
            onVinculo={setVinculo}
            onLectura={recargarLectura}
          />
        )}
      </div>
    </>
  );
}
