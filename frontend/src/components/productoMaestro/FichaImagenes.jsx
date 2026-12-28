import { useEffect, useRef, useState } from 'react';
import { productoImagenesAPI } from '../../services/api';
import { apiErrorMessage } from '../../utils/apiErrorMessage';
import { filenameFromDisposition } from '../../utils/ventasMlExport';
import { CodigoVariante } from './FichaVariantes';
import MarcarPantalla from './MarcarPantalla';
import { esquinasIniciales } from './esquinas';
import { enTurno, errorDeBlob } from './imagenes';
import { gb, sistema } from './variantes';
import m from './maestro.module.css';
import f from './Ficha.module.css';
import s from './FichaImagenes.module.css';

const FORMATOS = 'image/jpeg,image/png,image/webp';
const LOGO = { fabrica: 'De fábrica', manual: 'Subido a mano' };
const FALTA = { foto: 'Falta la foto de la base', esquinas: 'Falta marcar la pantalla' };

/** An authenticated image as an object URL, asked again only when `clave` changes and freed when it is not needed. */
function useImagen(pedir, clave) {
  const [estado, setEstado] = useState({ clave: null, src: null, error: false });
  const pedirRef = useRef(pedir);
  useEffect(() => {
    pedirRef.current = pedir;
  }, [pedir]);
  useEffect(() => {
    if (!clave) return undefined;
    const pedido = new AbortController();
    let url = null;
    enTurno(() => pedirRef.current(pedido.signal), pedido.signal)
      .then(({ data }) => {
        if (pedido.signal.aborted) return;
        url = URL.createObjectURL(data);
        setEstado({ clave, src: url, error: false });
      })
      .catch(() => !pedido.signal.aborted && setEstado({ clave, src: null, error: true }));
    return () => {
      pedido.abort();
      if (url) URL.revokeObjectURL(url);
    };
  }, [clave]);
  return estado.clave === clave ? estado : { src: null, error: false };
}

/** A button that opens the file picker. */
function Subir({ etiqueta, className, disabled, onArchivo }) {
  const input = useRef(null);
  return (
    <>
      <button type="button" className={className} disabled={disabled} onClick={() => input.current.click()}>
        {etiqueta}
      </button>
      <input
        ref={input}
        type="file"
        accept={FORMATOS}
        hidden
        aria-label={`Archivo: ${etiqueta}`}
        onChange={(e) => {
          const archivo = e.target.files?.[0];
          e.target.value = ''; // the same file can be picked again
          if (archivo) onArchivo(archivo);
        }}
      />
    </>
  );
}

function Tarjeta({ baseId, imagen, falta, onCargar }) {
  const { src, error } = useImagen(
    (signal) => productoImagenesAPI.imagen(baseId, imagen.item_id, imagen.version, signal),
    imagen.version && `${imagen.item_id}-${imagen.version}`,
  );
  const datos = [imagen.ram_gb == null ? null : gb(imagen.ram_gb), imagen.disco_gb == null ? null : gb(imagen.disco_gb), sistema(imagen)];
  return (
    <li className={s.imagen}>
      {imagen.problema ? (
        <div className={`${s.cuadro} ${s.cuadroProblema}`}>
          <span>{imagen.problema}</span>
          {imagen.cargar_en != null && onCargar && (
            <button type="button" className={s.cargar} aria-label={`Cargar a mano ${imagen.codigo}`} onClick={() => onCargar(imagen.cargar_en)}>
              Cargar a mano
            </button>
          )}
        </div>
      ) : falta || error || !src ? (
        <div className={`${s.cuadro} ${s.cuadroEspera}`}>{falta ? FALTA[falta] : error ? 'No se pudo cargar la imagen' : 'Armando…'}</div>
      ) : (
        <div className={s.cuadro}>
          <img src={src} alt={`Imagen de ${imagen.codigo}`} />
        </div>
      )}
      <span className={`${m.mono} ${s.codigo}`}>
        <CodigoVariante variante={imagen} />
      </span>
      <span className={s.datos}>{imagen.problema ? 'No va en el zip' : datos.filter(Boolean).join(' · ')}</span>
    </li>
  );
}

/**
 * The ficha's "Imágenes" tab of a base notebook (abm-variantes-e-imagenes, the approved mock): its photo with the
 * screen marked once, and the image of the base and of every variant, built by the server and downloaded as a zip.
 * What cannot be built says why and stays out of the zip.
 *
 * @param {object} props
 * @param {number} props.itemId The base.
 * @param {object} props.specs Its specs: a new read of them asks for the images again.
 * @param {() => void} [props.onSpecs] Shows the specs of this base, where what it lacks is loaded.
 * @param {(itemId: number) => void} [props.onAbrir] Opens the specs of a variant.
 */
export default function FichaImagenes({ itemId, specs, onSpecs, onAbrir }) {
  const [datos, setDatos] = useState(null);
  const [cargaError, setCargaError] = useState(null);
  const [error, setError] = useState(null);
  const [ocupado, setOcupado] = useState(null);
  // What the person moved and did not save yet; it belongs to one photo.
  const [marca, setMarca] = useState(null);

  useEffect(() => {
    let vigente = true;
    productoImagenesAPI
      .leer(itemId)
      .then(({ data }) => {
        if (!vigente) return;
        setDatos(data);
        setCargaError(null);
      })
      .catch((err) => vigente && setCargaError(apiErrorMessage(err, 'No se pudieron cargar las imágenes. Probá de nuevo.')));
    return () => {
      vigente = false;
    };
  }, [itemId, specs]);

  const foto = datos?.foto;
  const { src: fotoSrc, error: fotoError } = useImagen(
    (signal) => productoImagenesAPI.foto(itemId, foto.version, signal),
    foto && `${itemId}-${foto.version}`,
  );

  if (cargaError) {
    return (
      <p className={`${m.feedback} ${s.suelto}`} role="alert">
        {cargaError}
      </p>
    );
  }
  if (!datos) return <p className={f.cargando}>Cargando las imágenes…</p>;

  const pendiente = foto && marca?.version === foto.version ? marca : null;
  const esquinas = pendiente?.esquinas ?? foto?.esquinas ?? (foto && esquinasIniciales(foto));
  const pantalla = pendiente?.pantalla ?? foto?.pantalla;
  const puedeGuardar = foto && (pendiente || !foto.esquinas);
  const marcar = (cambio) => setMarca({ version: foto.version, esquinas, pantalla, ...cambio });

  const hacer = async (que, pedido, siFalla) => {
    if (ocupado) return;
    setOcupado(que);
    setError(null);
    try {
      setDatos((await pedido()).data);
      if (que !== 'logo') setMarca(null);
    } catch (err) {
      setError(apiErrorMessage(err, siFalla));
    } finally {
      setOcupado(null);
    }
  };
  const subirFoto = (archivo) => hacer('foto', () => productoImagenesAPI.subirFoto(itemId, archivo), 'No se pudo subir la foto. Probá de nuevo.');
  const subirLogo = (archivo) =>
    hacer('logo', () => productoImagenesAPI.subirLogo(itemId, datos.linea, archivo), 'No se pudo subir el logo. Probá de nuevo.');
  const volverAlDeFabrica = () =>
    hacer('logo', () => productoImagenesAPI.volverAlLogoDeFabrica(itemId, datos.linea), 'No se pudo volver al logo de fábrica. Probá de nuevo.');
  const guardarPantalla = () =>
    hacer('pantalla', () => productoImagenesAPI.marcarPantalla(itemId, { esquinas, pantalla, version: foto.version }), 'No se pudo guardar la pantalla. Probá de nuevo.');

  const descargar = async () => {
    if (ocupado) return;
    setOcupado('zip');
    setError(null);
    try {
      const { data, headers } = await productoImagenesAPI.zip(itemId);
      const disposicion = headers?.['content-disposition'];
      const url = URL.createObjectURL(data);
      const a = document.createElement('a');
      a.href = url;
      a.download = disposicion ? filenameFromDisposition(disposicion) : `${datos.codigo}-imagenes.zip`;
      document.body.appendChild(a);
      a.click();
      a.remove();
      setTimeout(() => URL.revokeObjectURL(url), 1000); // some browsers start the download after click returns
    } catch (err) {
      setError(await errorDeBlob(err, 'No se pudo armar el zip. Probá de nuevo.'));
    } finally {
      setOcupado(null);
    }
  };

  const boton = `${m.btn} ${m.btnSecondary} ${m.btnSmall}`;
  return (
    <div className={f.cuerpo}>
      {error && (
        <p className={m.feedback} role="alert">
          {error}
        </p>
      )}
      <section className={f.seccion} aria-label="Foto de la base">
        <h3 className={s.titulo}>Foto de la base</h3>
        <div className={s.foto}>
          {!foto ? (
            <div className={s.sinFoto}>
              <p>{datos.can_edit ? 'Subí una foto de frente de la notebook, con el fondo blanco. Sirve para la base y todas sus variantes.' : 'Todavía no tiene foto.'}</p>
              {datos.can_edit && (
                <Subir etiqueta={ocupado === 'foto' ? 'Subiendo…' : 'Subir foto'} className={boton} disabled={ocupado != null} onArchivo={subirFoto} />
              )}
            </div>
          ) : fotoSrc ? (
            <MarcarPantalla
              src={fotoSrc}
              ancho={foto.ancho}
              alto={foto.alto}
              esquinas={esquinas}
              onEsquinas={datos.can_edit && !ocupado ? (nuevas) => marcar({ esquinas: nuevas }) : null}
            />
          ) : (
            <div className={s.sinFoto}>{fotoError ? 'No se pudo cargar la foto' : 'Cargando la foto…'}</div>
          )}
          <div className={s.lado}>
            {foto && datos.can_edit && <p>Arrastrá los 4 puntos a las esquinas de la pantalla. Se marca una sola vez.</p>}
            {foto && (
              <label className={f.campo}>
                <span className={f.campoHead}>En la foto, la pantalla está</span>
                <select className={m.inp} value={pantalla} disabled={!datos.can_edit || ocupado != null} onChange={(e) => marcar({ pantalla: e.target.value })}>
                  <option value="negra">En negro</option>
                  <option value="windows">Con Windows</option>
                </select>
              </label>
            )}
            <dl className={s.lista}>
              <div className={s.dato}>
                <dt>Procesador</dt>
                <dd>{datos.procesador ?? 'Sin dato'}</dd>
              </div>
              {datos.linea && (
                <div className={s.dato}>
                  <dt>Logo</dt>
                  <dd className={s.logo}>
                    <span className={datos.logo ? undefined : s.falta}>{LOGO[datos.logo] ?? 'Falta'}</span>
                    {datos.can_edit && (
                      <Subir
                        etiqueta={ocupado === 'logo' ? 'Subiendo…' : datos.logo ? 'Cambiar logo' : 'Subir logo'}
                        className={m.lnk}
                        disabled={ocupado != null}
                        onArchivo={subirLogo}
                      />
                    )}
                    {datos.can_edit && datos.logo === 'manual' && datos.logo_fabrica && (
                      <button type="button" className={m.lnk} disabled={ocupado != null} onClick={volverAlDeFabrica}>
                        Volver al de fábrica
                      </button>
                    )}
                  </dd>
                </div>
              )}
              <div className={s.dato}>
                <dt>Pantalla</dt>
                <dd>{datos.pantalla ?? 'Sin dato'}</dd>
              </div>
            </dl>
            {foto && datos.can_edit && (
              <div className={s.acciones}>
                {puedeGuardar && (
                  <button type="button" className={`${m.btn} ${m.btnPrimary} ${m.btnSmall}`} disabled={ocupado != null} onClick={guardarPantalla}>
                    {ocupado === 'pantalla' ? 'Guardando…' : 'Guardar pantalla'}
                  </button>
                )}
                <Subir etiqueta={ocupado === 'foto' ? 'Subiendo…' : 'Cambiar foto'} className={boton} disabled={ocupado != null} onArchivo={subirFoto} />
              </div>
            )}
          </div>
        </div>
      </section>

      <section className={f.seccion} aria-label="Imágenes">
        <div className={s.cabecera}>
          <h3 className={s.titulo}>
            Imágenes <span className={`${m.mono} ${s.cuenta}`}>{`${datos.listas} de ${datos.imagenes.length}`}</span>
          </h3>
          <button type="button" className={`${m.btn} ${m.btnPrimary}`} disabled={!datos.listas || ocupado != null} onClick={descargar}>
            {ocupado === 'zip' ? 'Armando el zip…' : `Descargar zip (${datos.listas})`}
          </button>
        </div>
        <ul className={s.grilla}>
          {datos.imagenes.map((imagen) => (
            <Tarjeta key={imagen.item_id} baseId={itemId} imagen={imagen} falta={datos.falta} onCargar={imagen.cargar_en === itemId ? onSpecs : onAbrir} />
          ))}
        </ul>
      </section>
    </div>
  );
}
