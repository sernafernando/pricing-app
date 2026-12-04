import { useState } from 'react';
import { Check, Copy, Download } from 'lucide-react';
import ModalTesla from '../ModalTesla';
import { VERSION_ANTERIOR } from './useExtensionMlSidePanel';
import imgPagina from '../../assets/extensionGuia/extensiones-pagina.png';
import imgModoDesarrollador from '../../assets/extensionGuia/extensiones-modo-desarrollador.png';
import imgCargada from '../../assets/extensionGuia/extensiones-cargada.png';
import styles from './ExtensionGuiaModal.module.css';

export const CHROME_EXTENSIONS_URL = 'chrome://extensions';

const TABS = [
  { id: 'instalar', label: 'Instalar por primera vez' },
  { id: 'actualizar', label: 'Actualizar' },
  { id: 'problemas', label: 'Si algo falla' },
];

/** "chrome://extensions" with a copy button: Chrome does not open that address from a link. */
function CopiarDireccion() {
  const [copiado, setCopiado] = useState(null);
  const copiar = () => {
    navigator.clipboard
      .writeText(CHROME_EXTENSIONS_URL)
      .then(() => setCopiado('ok'))
      .catch(() => setCopiado('error'));
  };
  return (
    <span className={styles.copiar}>
      <code className={styles.direccion}>{CHROME_EXTENSIONS_URL}</code>
      <button type="button" className="btn-tesla outline-subtle-primary sm" onClick={copiar}>
        {copiado === 'ok' ? <Check size={14} aria-hidden="true" /> : <Copy size={14} aria-hidden="true" />}
        {copiado === 'ok' ? 'Copiado' : 'Copiar'}
      </button>
      {copiado === 'error' && <span className={styles.error}>No se pudo copiar: escribila a mano.</span>}
    </span>
  );
}

function Paso({ children, img, alt }) {
  return (
    <li className={styles.paso}>
      <div className={styles.pasoTexto}>{children}</div>
      {img && <img className={styles.captura} src={img} alt={alt} loading="lazy" />}
    </li>
  );
}

function PasosInstalar({ ultima }) {
  const archivo = ultima ? `ml-sidepanel-${ultima}.zip` : 'ml-sidepanel-….zip';
  return (
    <ol className={styles.pasos}>
      <Paso>
        Descargá la extensión con el botón de arriba. Se baja el archivo <code>{archivo}</code>.
      </Paso>
      <Paso>
        Descomprimilo en una carpeta fija, por ejemplo <code>Documentos\ML Side Panel</code>: clic derecho en el
        archivo, <strong>Extraer todo…</strong>, elegí esa carpeta y aceptá. <strong>No borres ni muevas esa carpeta</strong>
        : Chrome la usa mientras la extensión esté instalada.
      </Paso>
      <Paso img={imgPagina} alt="La página Extensiones de Chrome">
        Abrí una pestaña nueva, pegá esta dirección en la barra y apretá Enter (Chrome no deja abrirla desde un
        enlace): <CopiarDireccion />
      </Paso>
      <Paso img={imgModoDesarrollador} alt="Modo de desarrollador prendido, con el botón Cargar extensión sin empaquetar">
        Prendé <strong>Modo de desarrollador</strong>, arriba a la derecha. Aparecen tres botones nuevos.
      </Paso>
      <Paso img={imgCargada} alt="La tarjeta de ML Side Panel con su versión, ya cargada">
        Hacé clic en <strong>Cargar extensión sin empaquetar</strong> y elegí la carpeta del paso 2 (la que tiene el
        archivo <code>manifest.json</code>). Aparece la tarjeta <strong>ML Side Panel</strong> con su versión.
      </Paso>
      <Paso>
        Fijala en la barra de Chrome: tocá el ícono de la pieza de rompecabezas, arriba a la derecha, y después el
        alfiler junto a <strong>ML Side Panel</strong>.
      </Paso>
      <Paso>
        Probá que funciona: volvé a Pricing y recargá la página. En <strong>Publicaciones ML</strong>, marcá una
        publicación de catálogo y apretá <kbd>Alt+K</kbd>: se abre el panel lateral con los vendedores.
      </Paso>
    </ol>
  );
}

function PasosActualizar({ ultima }) {
  return (
    <ol className={styles.pasos}>
      <Paso>Descargá la versión nueva con el botón de arriba.</Paso>
      <Paso>
        Descomprimila en <strong>la misma carpeta de siempre</strong> (por ejemplo <code>Documentos\ML Side Panel</code>
        ): clic derecho, <strong>Extraer todo…</strong>, elegí esa carpeta y aceptá reemplazar los archivos.
      </Paso>
      <Paso img={imgCargada} alt="La tarjeta de ML Side Panel con el botón de recargar">
        Abrí <CopiarDireccion /> y, en la tarjeta <strong>ML Side Panel</strong>, apretá el botón de recargar (la
        flecha en círculo) o <strong>Actualizar</strong>, arriba.
      </Paso>
      <Paso>
        Revisá que la versión de la tarjeta sea {ultima ? <strong>{ultima}</strong> : 'la última'} y recargá Pricing:
        arriba, en esta guía, la versión instalada tiene que coincidir con la última.
      </Paso>
    </ol>
  );
}

function SiAlgoFalla() {
  return (
    <dl className={styles.problemas}>
      <dt>No abre el panel</dt>
      <dd>
        En <CopiarDireccion /> la tarjeta <strong>ML Side Panel</strong> tiene que estar prendida. Después de instalar
        o actualizar, recargá la página de Pricing. <kbd>Alt+K</kbd> necesita una publicación de catálogo marcada.
      </dd>
      <dt>Dice versión vieja</dt>
      <dd>
        Los archivos nuevos quedaron en otra carpeta. En la tarjeta, <strong>Detalles</strong> muestra de qué carpeta
        se carga: descomprimí ahí la versión nueva, apretá recargar en la tarjeta y recargá Pricing.
      </dd>
      <dt>Chrome avisa por el modo de desarrollador</dt>
      <dd>
        Es normal: Chrome avisa por toda extensión instalada fuera de su tienda. Cerrá el aviso sin desactivarla.
      </dd>
    </dl>
  );
}

function textoInstalada(instalada) {
  if (!instalada) return 'no detectada en esta pestaña';
  return instalada === VERSION_ANTERIOR ? 'anterior a 0.8.4' : instalada;
}

/**
 * The whole install / update guide of the ML Side Panel extension (handoffs/extension-descarga-tarea.md S4, S7):
 * the download button with the latest version, installed vs latest, and the numbered steps with screenshots of the
 * real chrome://extensions page.
 */
export default function ExtensionGuiaModal({ onClose, extension }) {
  const { instalada, ultima, errorVersion, estado, descargar } = extension;
  const [tab, setTab] = useState(instalada ? 'actualizar' : 'instalar');
  const [descargando, setDescargando] = useState(false);
  const [errorDescarga, setErrorDescarga] = useState(null);

  const bajar = async () => {
    setDescargando(true);
    setErrorDescarga(null);
    try {
      await descargar();
    } catch (err) {
      setErrorDescarga(err.message);
    } finally {
      setDescargando(false);
    }
  };

  return (
    <ModalTesla
      isOpen
      onClose={onClose}
      title="Extensión ML Side Panel"
      subtitle="Abre Mercado Libre en un panel al costado de Pricing (Alt+clic, Mayús+clic, Alt+K)"
      size="lg"
      closeOnOverlay={false}
      tabs={TABS}
      activeTab={tab}
      onTabChange={setTab}
    >
      <div className={styles.cabecera}>
        <button type="button" className="btn-tesla outline-subtle-primary" onClick={bajar} disabled={descargando}>
          <Download size={16} aria-hidden="true" />
          {descargando ? 'Descargando…' : `Descargar extensión${ultima ? ` (v${ultima})` : ''}`}
        </button>
        <p className={styles.versiones} aria-live="polite">
          Instalada: <strong>{textoInstalada(instalada)}</strong> · Última: <strong>{ultima ?? (errorVersion ? 'no disponible' : '…')}</strong>
          {estado === 'al_dia' && <span className={styles.alDia}> · Al día</span>}
          {estado === 'desactualizada' && <span className={styles.vieja}> · Hay una versión nueva</span>}
        </p>
        {errorDescarga && (
          <p className={styles.error} role="alert">
            {errorDescarga}
          </p>
        )}
      </div>
      <div className={styles.contenido}>
        {tab === 'instalar' && <PasosInstalar ultima={ultima} />}
        {tab === 'actualizar' && <PasosActualizar ultima={ultima} />}
        {tab === 'problemas' && <SiAlgoFalla />}
      </div>
    </ModalTesla>
  );
}
