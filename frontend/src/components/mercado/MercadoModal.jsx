import { useEffect, useState } from 'react';
import ModalTesla, { ModalLoading } from '../ModalTesla';
import MercadoProducto from './MercadoProducto';
import { productoDelMaestro } from './mercadoFormato';
import { productoMaestroAPI } from '../../services/api';

/**
 * The market of one product in a modal (handoffs/nubimetrics-plan.md PR4): the Publicaciones ML rows and Tienda open
 * it. `producto` is what the row knows (code, name, brand, stock, list price). With `leerMaestro` (access to the
 * product's ficha) it reads the master first for the EAN and the manufacturer model; if that fails, the row's data.
 * Nubimetrics is asked only on "Buscar en el mercado", as in the ficha's tab.
 */
export default function MercadoModal({ itemId, producto, leerMaestro = false, onClose }) {
  const [datos, setDatos] = useState(leerMaestro ? null : producto);

  useEffect(() => {
    if (!leerMaestro) return undefined;
    let vigente = true;
    productoMaestroAPI
      .leer(itemId)
      .then(({ data }) => vigente && setDatos(productoDelMaestro(data)))
      .catch(() => vigente && setDatos(producto));
    return () => {
      vigente = false;
    };
  }, [itemId, leerMaestro, producto]);

  const nombre = datos?.nombre || producto?.nombre;
  return (
    <ModalTesla isOpen onClose={onClose} title={nombre ? `Mercado · ${nombre}` : 'Mercado'} size="lg">
      {datos ? <MercadoProducto {...datos} /> : <ModalLoading message="Cargando el producto..." />}
    </ModalTesla>
  );
}
