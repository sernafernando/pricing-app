import { useEffect, useRef } from 'react';
import { useSearchParams } from 'react-router-dom';

/** Calls `open` with the sale of a notice in the bell (`?venta=42`), once `ready`: not while another one is being
 * saved. It leaves the address, so that the same notice opens it again later. */
export default function useVentaDelAviso(open, ready) {
  const [params, setParams] = useSearchParams();
  const sale = params.get('venta');
  const latest = useRef(open);

  useEffect(() => {
    latest.current = open;
  });

  useEffect(() => {
    if (sale === null || !ready) return;
    setParams(
      (previous) => {
        previous.delete('venta');
        return previous;
      },
      { replace: true },
    );
    if (/^\d+$/.test(sale)) latest.current(Number(sale));
  }, [sale, ready, setParams]);
}
