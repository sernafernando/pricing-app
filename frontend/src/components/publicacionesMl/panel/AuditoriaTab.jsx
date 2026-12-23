import ProductChangesTab from './ProductChangesTab';

/**
 * A publication's Auditoría tab (auditoria-pestana S1): its linked product's audit, the old Productos "Historial de
 * Cambios", with "Solo esta publicación" for the changes that name this publication. Shown only with a linked product.
 *
 * @param {object} props
 * @param {object} props.detail The publication's detail (`detail.product.item_id`).
 * @param {string} props.itemId The publication (MLA).
 */
export default function AuditoriaTab({ detail, itemId }) {
  const productItemId = detail.product.item_id;
  return <ProductChangesTab key={`${productItemId}-${itemId}`} productItemId={productItemId} mla={itemId} />;
}
