/**
 * MlAds — the "ML Ads" page (ml-ads-cupones-display S8): Mercado Libre advertising in tabs. Aportes is the brand
 * contributions page; Display is the account-level Display campaigns; Cupones is the coupon spend report. The page
 * keeps the old `/ml-ads-aportes` URL, which opens Aportes; the active tab lives in `?tab=` so a link opens it
 * directly.
 *
 * Accessible tabs: a `role="tablist"` with arrow-key navigation; only the active tab's content is rendered, in the
 * one always-present tab panel.
 *
 * Header and tabs follow the approved Stitch screen 56a8ea4c: one card with the title, the active tab's controls on
 * the right (`headerSlot`, where Display and Cupones put their range and Actualizar) and the tab bar. The Display tab
 * shows how many campaigns are active once Display reported them; the number stays while another tab is open.
 */
import { useCallback, useRef, useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import AportesAdsML from './AportesAdsML';
import CuponesAdsML from './CuponesAdsML';
import DisplayAdsML from './DisplayAdsML';
import { registrarPagina } from '../registry/tabRegistry';
import { usePermisos } from '../contexts/PermisosContext';
import styles from './MlAds.module.css';

// Aportes and Display: ML Ads with the profit view (the backend's gates). Cupones: its own permission alone (owner
// 21/12: "tp-link no carga nada"), so the TP-Link role sees only that tab.
const ADS = ['ml_ads.ver', 'ml_metricas.ver_ganancia'];
const ALL_TABS = [
  { key: 'aportes', label: 'Aportes', Component: AportesAdsML, permisos: ADS },
  { key: 'display', label: 'Display', Component: DisplayAdsML, permisos: ADS },
  { key: 'cupones', label: 'Cupones', Component: CuponesAdsML, permisos: ['ml_ads.ver_cupones'] },
];
const PANEL_ID = 'ml-ads-panel';

// No tabs in the registry: registered tabs are offered for an operator PIN, which this page does not apply.
registrarPagina({ pagePath: '/ml-ads-aportes', pageLabel: 'ML Ads', tabs: [] });

export default function MlAds() {
  const [params, setParams] = useSearchParams();
  const { tienePermiso } = usePermisos();
  const TABS = ALL_TABS.filter((t) => t.permisos.every((codigo) => tienePermiso(codigo)));
  const active = TABS.find((t) => t.key === params.get('tab')) ?? TABS[0];
  const buttons = useRef({});
  const [headerSlot, setHeaderSlot] = useState(null);
  const [activeDisplay, setActiveDisplay] = useState(null);
  const onActiveCount = useCallback((n) => setActiveDisplay(n), []);

  const select = (key) => {
    setParams(
      (current) => {
        const next = new URLSearchParams(current);
        if (key === TABS[0].key) next.delete('tab');
        else next.set('tab', key);
        return next;
      },
      { replace: true },
    );
  };

  const onKeyDown = (event) => {
    const index = TABS.indexOf(active);
    const moves = { ArrowRight: index + 1, ArrowLeft: index - 1, Home: 0, End: TABS.length - 1 };
    if (!(event.key in moves)) return;
    event.preventDefault();
    const next = TABS[(moves[event.key] + TABS.length) % TABS.length];
    select(next.key);
    buttons.current[next.key]?.focus();
  };

  // The route asks for one of the tabs' permissions; with none of them there is nothing to show.
  if (!active) return null;
  const { Component } = active;
  const soloCupones = TABS.length === 1 && active.key === 'cupones';
  return (
    <div className={styles.page}>
      <header className={styles.header}>
        <div className={styles.headerTop}>
          <div>
            <h1 className={styles.title}>ML Ads</h1>
            <p className={styles.description}>
              {soloCupones
                ? 'Cupones de Mercado Libre: gasto y campañas.'
                : 'Publicidad de Mercado Libre: aportes de marcas, campañas de Display y gasto en cupones.'}
            </p>
          </div>
          <div ref={setHeaderSlot} className={styles.headerSlot} />
        </div>
        <div className={styles.tabs} role="tablist" aria-label="Secciones de ML Ads" onKeyDown={onKeyDown}>
          {TABS.map((tab) => {
            const selected = tab.key === active.key;
            return (
              <button
                key={tab.key}
                ref={(node) => {
                  buttons.current[tab.key] = node;
                }}
                type="button"
                role="tab"
                id={`ml-ads-tab-${tab.key}`}
                aria-selected={selected}
                aria-controls={PANEL_ID}
                tabIndex={selected ? 0 : -1}
                className={`${styles.tab} ${selected ? styles.active : ''}`}
                onClick={() => select(tab.key)}
              >
                {tab.label}
                {tab.key === 'display' && activeDisplay !== null && (
                  <span className={styles.badge} aria-hidden="true">{`${activeDisplay} Activas`}</span>
                )}
              </button>
            );
          })}
        </div>
      </header>
      <div role="tabpanel" id={PANEL_ID} aria-labelledby={`ml-ads-tab-${active.key}`}>
        <Component headerSlot={headerSlot} onActiveCount={onActiveCount} />
      </div>
    </div>
  );
}
