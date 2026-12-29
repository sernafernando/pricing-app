import { ArrowLeft } from 'lucide-react';
import useSaleUnits from '../../hooks/useSaleUnits';
import page from '../../pages/VentaFueraPedidos.module.css';
import SaleShipments from '../shipments/SaleShipments';
import LineUnits from './LineUnits';
import ScanPanel from './ScanPanel';
import styles from './SaleUnits.module.css';

const dayMonth = (iso) => iso.slice(5).split('-').reverse().join('/');

function subtitle({ customer, shipment }) {
  const leaves = shipment && `sale el ${dayMonth(shipment.day)}${shipment.carrier ? ` con ${shipment.carrier}` : ''}`;
  return [customer || 'Sin nombre', leaves].filter(Boolean).join(' · ');
}

/** A sale for the depot (capture 10): what to look for and scan, and its label. Without prices. */
export default function SaleToScan({ saleId, onBack }) {
  const sale = useSaleUnits(saleId);
  const { data } = sale;
  return (
    <div className={page.container}>
      <header className={page.header}>
        <div className={page.titulo}>
          <button type="button" className="btn-tesla ghost sm" onClick={onBack}>
            <ArrowLeft size={14} aria-hidden="true" /> Volver a la lista
          </button>
          <h1>Venta N° {saleId}</h1>
          {data?.enabled && <p>{subtitle(data)}</p>}
        </div>
      </header>
      <div className={page.columnas}>
        <section className={page.tarjeta}>
          <h2>Productos</h2>
          {!data && !sale.error && <p className={page.nota}>Cargando…</p>}
          {data && !data.enabled && <p className={page.nota}>El pistoleo de las ventas todavía no está encendido.</p>}
          {data?.enabled && !data.can_change && <p className={page.nota}>Esta venta ya está facturada o anulada: sus unidades no se cambian.</p>}
          <ScanPanel sale={sale} autoFocus />
          <ul className={styles.lines}>
            {data?.lines.map((line, index) => (
              <li key={index}>
                <div className={styles.line}>
                  <span><strong>{line.name}</strong><small>{line.code}</small></span>
                  <strong>× {line.quantity}</strong>
                </div>
                <LineUnits line={line} sale={sale} />
              </li>
            ))}
          </ul>
        </section>
        <div className={page.lateral}>
          <SaleShipments saleId={saleId} version={null} cancelled={false} unsaved={false} />
        </div>
      </div>
    </div>
  );
}
