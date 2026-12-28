import { useState } from 'react';
import { Download } from 'lucide-react';
import api from '../../services/api';
import { openBlob } from '../../utils/openBlob';
import box from '../saleInvoices/SaleInvoices.module.css';
import styles from './Serials.module.css';

const ONE = [['MD24-7F3K9012'], ['MD24-7F3K9047'], ['MD24-7F3K9051']];
const MANY = [['7790000000017', '7790000000031'], ['MD24-7F3K9012', 'RAM-0091827'], ['MD24-7F3K9047', 'RAM-0091833'], ['MD24-7F3K9051', '']];
const TXT = ONE.join('\n');

/** "Cómo va el archivo", with an example to download. */
export default function FileGuide({ excel, multiple }) {
  const [failed, setFailed] = useState(false);
  const download = async () => {
    setFailed(false);
    if (!excel) {
      openBlob(new Blob([TXT], { type: 'text/plain' }), { filename: 'ejemplo-series.txt' });
      return;
    }
    try {
      const { data } = await api.get('/serial-units/file-example', { params: { multiple }, responseType: 'blob' });
      openBlob(data, { filename: multiple ? 'ejemplo-series-varios-productos.xlsx' : 'ejemplo-series.xlsx' });
    } catch {
      setFailed(true);
    }
  };
  return (
    <section className={box.box}>
      <h2>Cómo va el archivo</h2>
      {!excel && (
        <>
          <p className={box.note}>Una serie por renglón, todas del producto elegido.</p>
          <pre className={styles.pre}>{TXT}</pre>
        </>
      )}
      {excel && (
        <>
          <p className={box.note}>
            {multiple ? 'Una columna por producto. Arriba el EAN, abajo sus series.' : 'Las series en la primera columna, una por fila, todas del producto elegido.'}
          </p>
          <table className={styles.sheet}>
            <tbody>
              {(multiple ? MANY : ONE).map((cells, row) => (
                <tr key={cells[0]}>
                  {cells.map((cell, column) => (multiple && row === 0 ? <th key={column} scope="col">{cell}</th> : <td key={column}>{cell}</td>))}
                </tr>
              ))}
            </tbody>
          </table>
          <p className={box.note}>El ejemplo ya viene con las celdas como texto. Con el tuyo, ponelas como texto antes de pegar las series.</p>
        </>
      )}
      {failed && <p role="alert" className={styles.error}>No se pudo bajar el ejemplo. Probá de nuevo.</p>}
      <div className={box.buttons}>
        <button type="button" className="btn-tesla ghost sm" onClick={download}><Download size={14} aria-hidden="true" /> Bajar un ejemplo</button>
      </div>
    </section>
  );
}
