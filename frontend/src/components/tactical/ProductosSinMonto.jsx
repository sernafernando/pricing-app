/**
 * ProductosSinMonto — which products of a per-unit invoice line were left without an amount, told before saving (owner
 * 2026-12-29: "la pantalla te avisa cuáles son, por si te olvidaste de alguno"). Nothing when there are none.
 */
export default function ProductosSinMonto({ codigos }) {
  if (!codigos.length) return null;
  return (
    <p>
      {codigos.length === 1 ? 'Este producto quedó sin monto y no recibe' : `Estos ${codigos.length} productos quedaron sin monto y no reciben`}{' '}
      descuento: <b>{codigos.join(', ')}</b>.
    </p>
  );
}
