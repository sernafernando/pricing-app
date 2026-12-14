import styles from './MetricasTopBar.module.css';

/**
 * The top of a Métricas screen (metricas-auditoria S7: "la barra de busqueda, y de fecha que es la parte de arriba
 * del filtro de métricas, esa no se ocultaría"): the period and the search, always shown, never a panel. `search` is
 * the screen's search box; give it this module's `searchInput` class so it stands out ("hay que ponerle un color más llamativo
 * al buscador porque no lo ven").
 */
export default function MetricasTopBar({ dates, search, extra = null }) {
  return (
    <section className={styles.topBar} aria-label="Período y búsqueda">
      {dates}
      {search && <div className={styles.searchSlot}>{search}</div>}
      {extra}
    </section>
  );
}

