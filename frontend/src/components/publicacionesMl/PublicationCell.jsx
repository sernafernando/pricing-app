import { Barcode, CircleDashed, Link2, Store, TriangleAlert, Unlink } from 'lucide-react';
import MlSellerLinks from './MlSellerLinks';
import PromoAplicadaBadge from './PromoAplicadaBadge';
import { SKU_DIVERGENCE_KINDS } from './skuDivergence';
import styles from './PublicationCell.module.css';

// The row's click shortcuts (the page handles them on the whole row, the MLA included).
// The panel ones need the ML Side Panel extension: its guide is the header's "Extensión ML Side Panel".
const MLA_SHORTCUTS =
  'Ctrl+clic: abrir en ML · Alt+clic: ver en el panel de ML · Mayús+clic: ver promociones en ML' +
  ' (el panel necesita la extensión ML Side Panel: ver «Extensión ML Side Panel» arriba)';

// The link to an ERP product, as a toned icon: the state's name is its accessible name.
const LINK_STATES = {
  auto: { label: 'Automático', tone: 'success', Icon: Link2 },
  manual: { label: 'Manual', tone: 'info', Icon: Link2 },
  sin_producto: { label: 'Sin producto', tone: 'warning', Icon: Unlink },
  conflicto: { label: 'Conflicto', tone: 'danger', Icon: TriangleAlert },
  no_evaluado: { label: 'Sin evaluar', tone: 'neutral', Icon: CircleDashed },
};

function storeName(item) {
  if (item.store_label) return item.store_label;
  return item.official_store_id != null ? `Tienda ${item.official_store_id}` : null;
}

/** The official store, compact: a store icon and its name; nothing when the publication has none. */
function StoreTag({ item }) {
  const name = storeName(item);
  if (!name) return null;
  return (
    <span className={styles.store} aria-label={`Tienda: ${name}`} title={`Tienda: ${name}`}>
      <Store size={11} aria-hidden="true" />
      {name}
    </span>
  );
}

/** The publication's SKU (the key of the automatic link), compact: nothing when ML carries none. */
function SkuTag({ sku }) {
  if (!sku) return null;
  const label = `SKU del vendedor: ${sku}`;
  return (
    <span className={styles.sku} aria-label={label} title={label}>
      <Barcode size={11} aria-hidden="true" />
      <span className={styles.code}>{sku}</span>
    </span>
  );
}

/** The link state, compact: a toned icon, plus the product code when linked (the description in the tooltip). */
function LinkTag({ link }) {
  const known = LINK_STATES[link?.state];
  if (!known) return null;
  const { label, tone, Icon } = known;
  const product = [link.codigo, link.descripcion].filter(Boolean).join(' ');
  return (
    <span
      className={styles.link}
      data-tone={tone}
      aria-label={`Vínculo: ${label}`}
      title={product ? `Vínculo: ${label} · ${product}` : `Vínculo: ${label}`}
    >
      <Icon size={12} aria-hidden="true" />
      {link.codigo && <span className={styles.code}>{link.codigo}</span>}
    </span>
  );
}

/** A warning when the publication's SKU disagrees with its linked product (the kind in the accessible name). */
function DivergenceTag({ divergence }) {
  const kind = SKU_DIVERGENCE_KINDS[divergence?.kind];
  if (!kind) return null;
  const label = `SKU distinto del producto vinculado: ${kind.label}`;
  return (
    <span className={styles.divergence} aria-label={label} title={label}>
      <TriangleAlert size={11} aria-hidden="true" />
    </span>
  );
}

/**
 * First (pinned) column: thumbnail, title and the facts that identify the
 * publication -- MLA, an applied promotion, Full, catalogue, how many variations -- plus links to
 * it in the ML seller panel, its official store and its link to an ERP
 * product (compact: they were columns of their own). The title is the only
 * thing that may be missing; it reads "Sin título", never an empty cell.
 */
export default function PublicationCell({ item }) {
  const tags = [
    item.is_full && 'Full',
    item.catalog_listing && 'Catálogo',
    item.variations_count > 0 && `${item.variations_count} variaciones`,
  ].filter(Boolean);
  // Everything the meta line says, for its tooltip: "Filas finas" cuts the line to one row.
  const link = LINK_STATES[item.link?.state];
  const divergence = SKU_DIVERGENCE_KINDS[item.sku_divergence?.kind];
  const store = storeName(item);
  const metaTitle = [
    item.item_id,
    item.promo_aplicada === true && 'Promo aplicada',
    item.seller_sku && `SKU ${item.seller_sku}`,
    divergence && `SKU distinto del producto vinculado: ${divergence.label}`,
    link && `Vínculo: ${link.label}`,
    link && item.link.codigo,
    store && `Tienda: ${store}`,
    ...tags,
  ]
    .filter(Boolean)
    .join(' · ');
  return (
    <div className={styles.cell}>
      <div className={styles.thumbnail} aria-hidden="true">
        {item.thumbnail && <img src={item.thumbnail} alt="" loading="lazy" className={styles.image} />}
      </div>
      <div className={styles.info}>
        {/* The title is the big target to hover: its tooltip repeats the meta line, whose own parts have tooltips. */}
        <span
          className={`${styles.title} ${item.title ? '' : styles.titleEmpty}`}
          title={[item.title ?? 'Sin título', metaTitle].filter(Boolean).join('\n')}
        >
          {item.title ?? 'Sin título'}
        </span>
        <span className={styles.meta} title={metaTitle || undefined}>
          {/* Mouse-only shortcuts on the row; the links beside it are the keyboard path. */}
          <span className={styles.mla} title={MLA_SHORTCUTS}>
            {item.item_id}
          </span>
          <PromoAplicadaBadge applied={item.promo_aplicada} />
          <MlSellerLinks itemId={item.item_id} />
          <SkuTag sku={item.seller_sku} />
          <DivergenceTag divergence={item.sku_divergence} />
          <LinkTag link={item.link} />
          <StoreTag item={item} />
          {tags.map((tag) => (
            <span key={tag} className={styles.tag}>
              {tag}
            </span>
          ))}
        </span>
      </div>
    </div>
  );
}
