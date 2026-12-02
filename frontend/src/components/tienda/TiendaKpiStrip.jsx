import styles from './TiendaToolbar.module.css';

/**
 * The new view's indicators (tienda-a-pubml S10): the old StatCards as one compact strip, the way Publicaciones ML
 * shows its KPIs. Same numbers and the same click-to-filter (`kpisTienda`); each figure is a button.
 *
 * @param {object} props
 * @param {ReturnType<import('./tiendaKpis').kpisTienda>} props.kpis
 */
export default function TiendaKpiStrip({ kpis }) {
  return (
    <section className={styles.kpis} aria-label="Indicadores de Tienda">
      {kpis.map((kpi) => (
        <div key={kpi.id} className={styles.kpi}>
          <span className={styles.kpiTitulo}>{kpi.titulo}</span>
          {kpi.subItems ? (
            <div className={styles.kpiItems}>
              {kpi.subItems.map((item) => (
                <button
                  key={item.label}
                  type="button"
                  className={styles.kpiItem}
                  onClick={item.onClick}
                  aria-label={`${item.label} ${item.value}`}
                  title="Filtrar la lista"
                >
                  <span className={styles.kpiItemLabel}>{item.label.replace(/:$/, '')}</span>
                  <span className={styles.kpiValor} data-tone={item.color}>{item.value}</span>
                </button>
              ))}
            </div>
          ) : (
            <button
              type="button"
              className={`${styles.kpiItem} ${styles.kpiUnico}`}
              onClick={kpi.onClick}
              aria-label={`${kpi.titulo}: ${kpi.value}`}
              title={kpi.id === 'total' ? 'Limpiar todos los filtros' : 'Filtrar la lista'}
            >
              <span className={styles.kpiValor} data-tone={kpi.color}>{kpi.value}</span>
            </button>
          )}
        </div>
      ))}
    </section>
  );
}
