import { useSearchParams } from 'react-router-dom';
import OperadorPinLock from '../components/OperadorPinLock';
import box from '../components/saleInvoices/SaleInvoices.module.css';
import PurchasePicker from '../components/serials/PurchasePicker';
import PurchaseSerials from '../components/serials/PurchaseSerials';
import useOperador from '../hooks/useOperador';
import page from './VentaFueraPedidos.module.css';

/** Operaciones → Seriar productos: the maker's serial of each unit that arrived. `?compra=` opens one purchase. */
export default function SeriarProductos() {
  const operator = useOperador();
  const [params, setParams] = useSearchParams();
  const purchaseId = params.get('compra');

  return (
    <OperadorPinLock tabKey="scan" pagePath="/seriar-productos" operador={operator}>
      <div className={page.container}>
        <header className={page.header}>
          <div className={page.titulo}>
            <h1>Seriar productos</h1>
            <p>La serie del fabricante de cada unidad, antes de venderla. Solo productos que llevan serie.</p>
          </div>
        </header>
        <div className={page.columnas}>
          {purchaseId ? (
            <PurchaseSerials
              key={purchaseId}
              purchaseId={purchaseId}
              operatorId={operator.operadorActivo?.id ?? null}
              onBack={() => setParams({})}
            />
          ) : (
            <PurchasePicker onPick={(id) => setParams({ compra: String(id) })} />
          )}
          <div className={page.lateral}>
            <section className={box.box}>
              <h2>Stock y series, siempre iguales</h2>
              <p className={box.note}>Cada serie que cargás suma una unidad al stock. Las que llegaron y no tienen serie se ven acá, pero no se venden.</p>
              <p className={box.note}>Podés dejarla por la mitad y seguir después: lo cargado queda guardado.</p>
            </section>
            <section className={box.box}>
              <h2>¿No está el producto?</h2>
              <p className={box.note}>Acá salen solo los que llevan serie. Los demás se cuentan en Compras, Depósito, y se venden con su EAN.</p>
              <p className={box.note}>Si uno está mal marcado, se corrige en la ficha del producto en GBP.</p>
            </section>
            <section className={box.box}>
              <h2>Si te equivocaste</h2>
              <p className={box.note}>Tocá la cruz de la serie para sacarla: esa unidad sale del stock y vuelve a faltar.</p>
            </section>
          </div>
        </div>
      </div>
    </OperadorPinLock>
  );
}
