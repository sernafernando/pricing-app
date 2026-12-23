import { useCallback, useEffect, useState } from 'react';
import { RefreshCw, ShieldAlert } from 'lucide-react';
import { useSearchParams } from 'react-router-dom';
import { usePermisos } from '../contexts/PermisosContext';
import { vinculacionesTNAPI } from '../services/vinculacionesTNAPI';
import DudasTab from '../components/vinculacionesTN/DudasTab';
import FallanGbpTab from '../components/vinculacionesTN/FallanGbpTab';
import SinVincularTab from '../components/vinculacionesTN/SinVincularTab';
import VinculadosOkTab from '../components/vinculacionesTN/VinculadosOkTab';
import PedidosTab from '../components/vinculacionesTN/PedidosTab';
import { pedidosAPI } from '../components/vinculacionesTN/pedidosApi';
import { ESTADO, formatEntero, formatFecha, mensajeError } from '../components/vinculacionesTN/vinculacionesFormat';
import Toast from '../components/Toast';
import { useToast } from '../hooks/useToast';
import styles from './VinculacionesTN.module.css';

const VER = 'tn.vinculaciones.ver';
const CORREGIR = 'tn.vinculaciones.corregir';
const PUBLICAR = 'admin.gestionar_tn_publicacion';

/** The tabs in order: URL value, label and the state they list. Pedidos (the shadow of the GBP orders) counts the orders with differences. */
const TABS = [
  { id: 'dudas', etiqueta: 'Dudas', estado: 'duda' },
  { id: 'fallan-gbp', etiqueta: 'Fallan en GBP', estado: 'falla_gbp' },
  { id: 'sin-vincular', etiqueta: 'Sin vincular', estado: 'sin_vincular' },
  { id: 'ok', etiqueta: 'Vinculados OK', estado: 'ok' },
  { id: 'pedidos', etiqueta: 'Pedidos', titulo: 'Pedidos con diferencias' },
];
const TAB_INICIAL = TABS[0].id;
const ORDEN_ESTADOS = ['duda', 'falla_gbp', 'sin_vincular', 'ok', 'no_vincular'];

/** `GET /resumen`: rows per state, rows in the pilot and the last GBP read; `error` on a failure (counts show "—"). */
function useResumen(enabled, version) {
  const [resumen, setResumen] = useState({ data: null, error: false });
  useEffect(() => {
    if (!enabled) return undefined;
    let activo = true;
    vinculacionesTNAPI
      .resumen()
      .then(({ data }) => activo && setResumen({ data, error: false }))
      .catch(() => activo && setResumen({ data: null, error: true }));
    return () => {
      activo = false;
    };
  }, [enabled, version]);
  return resumen;
}

/** `GET /pedidos/resumen`: orders per filter and GBP's st_id per payment kind; `error` on a failure (counts show "—"). */
function usePedidosResumen(enabled, version) {
  const [resumen, setResumen] = useState({ data: null, error: false });
  useEffect(() => {
    if (!enabled) return undefined;
    let activo = true;
    pedidosAPI
      .resumen()
      .then(({ data }) => activo && setResumen({ data, error: false }))
      .catch(() => activo && setResumen({ data: null, error: true }));
    return () => {
      activo = false;
    };
  }, [enabled, version]);
  return resumen;
}

const textoReleido = ({ relaciones, por_estado: porEstado }) =>
  [
    `GBP releído: ${relaciones} vínculos`,
    ...ORDEN_ESTADOS.map((estado) => `${ESTADO[estado]} ${formatEntero(porEstado?.[estado] ?? 0)}`),
  ].join(' · ');

/**
 * "Vinculaciones TN" (tn-vinculaciones S3/S4): which Pricing item each Tienda Nube variant is linked to, against GBP's
 * link, one tab per state (Dudas, Fallan en GBP, Sin vincular, Vinculados OK) with its count. The tab lives in the URL
 * (`?tab=fallan-gbp`). `tn.vinculaciones.ver` reads; `tn.vinculaciones.corregir` corrects and rereads GBP;
 * `admin.gestionar_tn_publicacion` runs the pilot and "Empujar ahora". Every action reads the tab and the counts again.
 */
export default function VinculacionesTN() {
  const { tienePermiso } = usePermisos();
  const puedeVer = tienePermiso(VER);
  const puedeCorregir = tienePermiso(CORREGIR);
  const puedePublicar = tienePermiso(PUBLICAR);
  const [searchParams, setSearchParams] = useSearchParams();
  const [version, setVersion] = useState(0);
  const resumen = useResumen(puedeVer, version);
  const pedidosResumen = usePedidosResumen(puedeVer, version);
  const [releyendo, setReleyendo] = useState(false);
  const { toast, showToast, hideToast } = useToast(8000);

  const tabUrl = searchParams.get('tab');
  const tab = TABS.some((t) => t.id === tabUrl) ? tabUrl : TAB_INICIAL;

  const cambiarTab = (next) => {
    if (next === tab) return;
    setSearchParams(
      (prev) => {
        const params = new URLSearchParams(prev);
        if (next === TAB_INICIAL) params.delete('tab');
        else params.set('tab', next);
        return params;
      },
      { replace: true },
    );
  };
  // Arrow keys move between the tabs (WAI-ARIA tabs pattern, automatic activation).
  const onTabsKeyDown = (event) => {
    const actual = TABS.findIndex((t) => t.id === tab);
    const destino = {
      ArrowRight: (actual + 1) % TABS.length,
      ArrowLeft: (actual - 1 + TABS.length) % TABS.length,
      Home: 0,
      End: TABS.length - 1,
    }[event.key];
    if (destino === undefined) return;
    event.preventDefault();
    const next = TABS[destino].id;
    cambiarTab(next);
    document.getElementById(`${next}-tab`)?.focus();
  };

  const onHecho = useCallback(
    (mensaje) => {
      showToast(mensaje);
      setVersion((v) => v + 1);
    },
    [showToast],
  );

  const releer = async () => {
    setReleyendo(true);
    try {
      const { data } = await vinculacionesTNAPI.releerGbp();
      onHecho(textoReleido(data));
    } catch (err) {
      showToast(mensajeError(err, 'No se pudo releer GBP. Probá de nuevo en un rato.'), 'error');
    } finally {
      setReleyendo(false);
    }
  };

  if (!puedeVer) {
    return (
      <div className={styles.container}>
        <div className={styles.errorBar}>
          <ShieldAlert size={16} /> No tenés permiso para ver las vinculaciones de Tienda Nube.
        </div>
      </div>
    );
  }

  const cuenta = ({ id, estado }) => {
    const origen = id === 'pedidos' ? pedidosResumen : resumen;
    if (!origen.data) return origen.error ? '—' : '…';
    return formatEntero(id === 'pedidos' ? (origen.data.counts?.diff ?? 0) : (origen.data.por_estado?.[estado] ?? 0));
  };

  const props = { version, puedeCorregir, puedePublicar, onHecho };
  const panel = {
    dudas: <DudasTab {...props} />,
    'fallan-gbp': <FallanGbpTab {...props} />,
    'sin-vincular': <SinVincularTab {...props} />,
    ok: <VinculadosOkTab {...props} />,
    pedidos: <PedidosTab version={version} resumen={pedidosResumen} />,
  }[tab];

  return (
    <div className={styles.container}>
      <header className={styles.header}>
        <div className={styles.headerLeft}>
          <h1>Vinculaciones TN</h1>
          <p className={styles.description}>
            Qué ítem corresponde a cada variante de Tienda Nube, comparado con el vínculo que tiene GBP.
          </p>
          {resumen.data && (
            <p className={styles.meta}>
              <span>
                {resumen.data.gbp_leido_el
                  ? `GBP leído el ${formatFecha(resumen.data.gbp_leido_el)}`
                  : 'GBP todavía no se leyó'}
              </span>
              <span>En piloto: {formatEntero(resumen.data.en_piloto)}</span>
            </p>
          )}
        </div>
        <div className={styles.headerActions}>
          {puedeCorregir && (
            <button type="button" className="btn-tesla outline sm" onClick={releer} disabled={releyendo}>
              <RefreshCw size={14} aria-hidden="true" /> {releyendo ? 'Leyendo GBP…' : 'Releer GBP'}
            </button>
          )}
        </div>
      </header>

      <div className={styles.tabs} role="tablist" aria-label="Vinculaciones TN" onKeyDown={onTabsKeyDown}>
        {TABS.map((t) => (
          <button
            key={t.id}
            type="button"
            role="tab"
            id={`${t.id}-tab`}
            aria-selected={tab === t.id}
            aria-controls={tab === t.id ? `${t.id}-panel` : undefined}
            tabIndex={tab === t.id ? 0 : -1}
            className={`${styles.tab} ${tab === t.id ? styles.tabActive : ''}`}
            title={t.titulo}
            onClick={() => cambiarTab(t.id)}
          >
            <span>{t.etiqueta}</span> <span className={styles.srOnly}>·</span>{' '}
            <span className={styles.tabCount}>{cuenta(t)}</span>
          </button>
        ))}
      </div>

      <div role="tabpanel" id={`${tab}-panel`} aria-labelledby={`${tab}-tab`}>
        {panel}
      </div>
      <Toast toast={toast} onClose={hideToast} />
    </div>
  );
}
