/**
 * The new view's row panel ("desplegable", tienda-a-pubml S11): the kit's panel frame (`PanelShell`, back to
 * "Tienda" on a phone) and tab strip (`PanelTabs`), with Tienda's own tabs. Precios comes first (owner: the panel
 * is for the prices); Publicaciones ML is read only and never first (owner Q4), and only with the same permission
 * Productos' info modal asks for its ML tab. Acciones holds the buttons of today's Acciones column (owner Q5).
 */
import PanelShell from '../publicacionesMl/panel/PanelShell';
import PanelTabs from '../publicacionesMl/panel/PanelTabs';
import {
  AccionesTab, HistorialTab, PreciosTab, ProductoTab, PublicacionesTab, StockTab,
} from './TiendaPanelTabs';
import styles from './TiendaPanel.module.css';

const TABS = [
  { key: 'precios', label: 'Precios' },
  { key: 'producto', label: 'Producto' },
  { key: 'stock', label: 'Stock y compras' },
  // Key kept from when it was Historial: a saved link to the tab still opens it.
  { key: 'historial', label: 'Auditoría' },
  { key: 'acciones', label: 'Acciones' },
  { key: 'publicaciones', label: 'Publicaciones ML' },
];

/** The tabs this viewer has, in order. */
function tabsDelPanel({ puedeVerPublicaciones }) {
  return TABS.filter((tab) => tab.key !== 'publicaciones' || puedeVerPublicaciones);
}

/**
 * @param {object} props
 * @param {object} props.producto The row (from the listing, so an edit shows here at once).
 * @param {object} props.ctx The page's cell context (see `Tienda.jsx` `cellCtx`), never "Filas finas".
 * @param {string} props.tab The open tab's key; an unknown one opens Precios.
 * @param {(tab: string) => void} props.onTabChange
 * @param {() => void} props.onClose
 * @param {boolean} props.puedeVerWebTarjeta `tienda.ver_web_tarjeta`.
 * @param {boolean} props.puedeVerPublicaciones `productos.ver_info_mercadolibre`.
 * @param {Array<object>} props.subcategorias The page's subcategory options (`[{nombre, subcategorias}]`).
 */
export default function TiendaPanel({
  producto, ctx, tab, onTabChange, onClose, puedeVerWebTarjeta, puedeVerPublicaciones, subcategorias,
}) {
  const tabs = tabsDelPanel({ puedeVerPublicaciones });
  const activo = tabs.some((t) => t.key === tab) ? tab : 'precios';
  const p = producto;
  let cuerpo;
  if (activo === 'producto') cuerpo = <ProductoTab p={p} ctx={ctx} subcategorias={subcategorias} />;
  else if (activo === 'stock') cuerpo = <StockTab p={p} />;
  else if (activo === 'historial') cuerpo = <HistorialTab p={p} />;
  else if (activo === 'acciones') cuerpo = <AccionesTab p={p} ctx={ctx} />;
  else if (activo === 'publicaciones') cuerpo = <PublicacionesTab p={p} />;
  else cuerpo = <PreciosTab p={p} ctx={ctx} puedeVerWebTarjeta={puedeVerWebTarjeta} />;

  return (
    <PanelShell
      title={p.descripcion}
      meta={(
        <div className={styles.meta}>
          <span className={styles.codigo}>{p.codigo}</span>
          {p.marca && <span>{p.marca}</span>}
          <span>Stock {p.stock ?? '—'}</span>
        </div>
      )}
      onClose={onClose}
      backLabel="Tienda"
    >
      <PanelTabs tabs={tabs} activeKey={activo} onTabChange={onTabChange} label="Secciones del producto">
        {cuerpo}
      </PanelTabs>
    </PanelShell>
  );
}
