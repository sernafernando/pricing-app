import { useSearchParams } from 'react-router-dom';
import OperadorPinLock from '../components/OperadorPinLock';
import SegmentedControl from '../components/kit/SegmentedControl';
import box from '../components/saleInvoices/SaleInvoices.module.css';
import FileGuide from '../components/serials/FileGuide';
import FileLoad from '../components/serials/FileLoad';
import PurchasePicker from '../components/serials/PurchasePicker';
import PurchaseSerials from '../components/serials/PurchaseSerials';
import SaleToScan from '../components/saleUnits/SaleToScan';
import WaitingSales from '../components/saleUnits/WaitingSales';
import styles from '../components/serials/Serials.module.css';
import useOperador from '../hooks/useOperador';
import page from './VentaFueraPedidos.module.css';

const MODES = [
  { value: 'scan', label: 'Pistolear' },
  { value: 'txt', label: 'Subir un TXT' },
  { value: 'excel', label: 'Subir un Excel' },
  { value: 'ventas', label: 'Ventas' },
];

/** Operaciones → Seriar productos: the maker's serial of each unit that arrived, by scan or from a file. In the URL:
 * `compra`, the purchase it was opened from; `modo`, txt, excel or ventas; `multiple`, an Excel with a product per column; `venta`, the sale being
 * scanned: the depot ticks its units before the invoice. */
export default function SeriarProductos() {
  const operator = useOperador();
  const [params, setParams] = useSearchParams();
  const purchaseId = params.get('compra');
  const mode = MODES.some(({ value }) => value === params.get('modo')) ? params.get('modo') : 'scan';
  const saleId = mode === 'ventas' && /^\d+$/.test(params.get('venta')) ? Number(params.get('venta')) : null;
  const excel = mode === 'excel';
  const multiple = excel && params.get('multiple') === '1';
  const operatorId = operator.operadorActivo?.id ?? null;
  const go = (changes) => {
    const next = { compra: purchaseId, modo: mode === 'scan' ? null : mode, multiple: multiple ? '1' : null, ...changes };
    setParams(Object.fromEntries(Object.entries(next).filter(([, value]) => value)));
  };

  if (saleId) {
    return (
      <OperadorPinLock tabKey="scan" pagePath="/seriar-productos" operador={operator}>
        <SaleToScan key={saleId} saleId={saleId} onBack={() => go({})} />
      </OperadorPinLock>
    );
  }
  return (
    <OperadorPinLock tabKey="scan" pagePath="/seriar-productos" operador={operator}>
      <div className={page.container}>
        <header className={page.header}>
          <div className={page.titulo}>
            <h1>Seriar productos</h1>
            <p>La serie del fabricante de cada unidad, antes de venderla. Solo productos que llevan serie.</p>
          </div>
        </header>
        <div className={styles.tabs}>
          <SegmentedControl
            label="Cómo se cargan"
            options={MODES}
            value={mode}
            onChange={(value) => go({ modo: value === 'scan' ? null : value, multiple: null })}
          />
        </div>
        <div className={page.columnas}>
          {mode === 'ventas' && <WaitingSales onPick={(id) => go({ venta: String(id) })} />}
          {(mode === 'txt' || excel) && (
            <FileLoad
              key={`${mode} ${multiple}`}
              excel={excel}
              multiple={multiple}
              onMultiple={(on) => go({ multiple: on ? '1' : null })}
              purchaseId={purchaseId}
              operatorId={operatorId}
            />
          )}
          {mode === 'scan' && purchaseId && (
            <PurchaseSerials key={purchaseId} purchaseId={purchaseId} operatorId={operatorId} onBack={() => go({ compra: null })} />
          )}
          {mode === 'scan' && !purchaseId && <PurchasePicker onPick={(id) => go({ compra: String(id) })} />}
          <div className={page.lateral}>
            {mode === 'ventas' && <SalesGuide />}
            {mode === 'scan' && <ScanGuide />}
            {(mode === 'txt' || excel) && <FileGuide excel={excel} multiple={multiple} />}
          </div>
        </div>
      </div>
    </OperadorPinLock>
  );
}

function SalesGuide() {
  return (
    <section className={box.box}>
      <h2>Una venta se factura cuando está todo</h2>
      <p className={box.note}>Pistoleá la serie de cada unidad, o el EAN si no lleva serie. Las PC se pistolean parte por parte.</p>
      <p className={box.note}>Podés dejarla por la mitad y seguir después: lo pistoleado queda guardado.</p>
    </section>
  );
}

function ScanGuide() {
  return (
    <>
      <section className={box.box}>
        <h2>Stock y series, siempre iguales</h2>
        <p className={box.note}>Cada serie que cargás suma una unidad al stock. Las que llegaron y no tienen serie se ven acá, pero no se venden.</p>
        <p className={box.note}>Podés dejarla por la mitad y seguir después: lo cargado queda guardado.</p>
      </section>
      <section className={box.box}>
        <h2>¿No está el producto?</h2>
        <p className={box.note}>Acá salen solo los que llevan serie. Los demás se cuentan en Compras, Depósito, y se venden con su EAN.</p>
        <p className={box.note}>Tampoco se pueden seriar las compras sin orden en GBP ni las unidades sueltas: no se sabe cuántas llegaron de cada producto.</p>
        <p className={box.note}>Si uno está mal marcado, se corrige en la ficha del producto en GBP.</p>
      </section>
      <section className={box.box}>
        <h2>Si te equivocaste</h2>
        <p className={box.note}>Tocá la cruz de la serie para sacarla: esa unidad sale del stock y vuelve a faltar.</p>
      </section>
    </>
  );
}
