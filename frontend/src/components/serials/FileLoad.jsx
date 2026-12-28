import { useRef, useState } from 'react';
import { Download, FileSpreadsheet, FileText, Upload } from 'lucide-react';
import useSerialFile from '../../hooks/useSerialFile';
import page from '../../pages/VentaFueraPedidos.module.css';
import FilePreview from './FilePreview';
import Message from './Message';
import ProductPicker from './ProductPicker';
import { units } from './format';
import { downloadLeftOut } from './leftOut';
import styles from './Serials.module.css';

const total = (columns, of) => columns.reduce((sum, column) => sum + of(column), 0);
const left = (column) => column.waiting - column.enters;
const out = (column) => column.left_out.length;

/** "47 de Monitor, 2 de Memoria y 15 de Disco". */
function byProduct(columns, count) {
  const parts = columns.filter((column) => count(column) > 0).map((column) => `${count(column)} de ${column.name}`);
  return parts.length > 1 ? `${parts.slice(0, -1).join(', ')} y ${parts.at(-1)}` : parts[0];
}

/** A product can be in two columns: what is left of it is what the last one says. */
const lastOfEach = (columns) => [
  ...new Map(columns.filter((column) => column.purchase).map((column) => [`${column.purchase} ${column.name}`, column])).values(),
];

function Result({ columns, onRestart }) {
  const [failed, setFailed] = useState(false);
  const entered = total(columns, (column) => column.enters);
  const waiting = lastOfEach(columns);
  const without = total(waiting, left);
  const outside = total(columns, out);
  const products = new Set(columns.filter((column) => column.enters > 0).map((column) => column.name)).size;
  return (
    <>
      <h2>Listo</h2>
      <div className={styles.messages}>
        {entered > 0 ? (
          <Message
            tone="success"
            title={`${entered === 1 ? 'Se cargó' : 'Se cargaron'} ${units(entered, 'serie', 'series')} en ${units(products, 'producto', 'productos')}`}
            text={`${entered === 1 ? 'Es 1 unidad más' : `Son ${entered} unidades más`} en stock: ${byProduct(columns, (column) => column.enters)}.`}
          />
        ) : (
          <Message tone="danger" title="No se cargó ninguna serie" text="Mirá el motivo de cada una." />
        )}
        {without > 0 && (
          <Message
            tone="warning"
            title={without === 1 ? 'Sigue sin serie 1 unidad' : `Siguen sin serie ${without} unidades`}
            text={`${byProduct(waiting, left)}. Llegaron, pero no se venden hasta que las cargues.`}
          />
        )}
        {outside > 0 && (
          <Message
            tone="warning"
            title={outside === 1 ? 'Quedó 1 serie afuera' : `Quedaron ${outside} series afuera`}
            text="Bajalas con el motivo de cada una, corregí el archivo y volvé a subirlo: las que ya entraron no se cargan dos veces."
          />
        )}
        {failed && <Message tone="danger" title="No se pudo bajar" text="Probá de nuevo." />}
      </div>
      <div className={styles.actions}>
        {outside > 0 && (
          <button
            type="button"
            className="btn-tesla outline-subtle-primary"
            onClick={() => {
              setFailed(false);
              downloadLeftOut(columns).catch(() => setFailed(true));
            }}
          >
            <Download size={16} aria-hidden="true" /> {outside === 1 ? 'Bajarla con el motivo' : `Bajar las ${outside} con el motivo`}
          </button>
        )}
        <button type="button" className="btn-tesla primary" onClick={onRestart}>Subir otro archivo</button>
      </div>
    </>
  );
}

/** "Subir un TXT" and "Subir un Excel". `multiple`: a product per column of the Excel. */
export default function FileLoad({ excel, multiple, onMultiple, purchaseId, operatorId }) {
  const load = useSerialFile({ multiple, purchaseId, operatorId });
  const { product, file, preview, result, busy, saving, error } = load;
  const input = useRef(null);
  const Icon = excel ? FileSpreadsheet : FileText;

  if (result) return <section className={page.tarjeta}><Result columns={result} onRestart={load.restart} /></section>;
  const enters = preview ? total(preview, (column) => column.enters) : 0;
  const outside = preview ? total(preview, out) : 0;
  return (
    <section className={page.tarjeta}>
      <fieldset disabled={saving} className={styles.whole}>
        <h2>{multiple ? 'Varios productos' : 'Un producto'}</h2>
        <div className={styles.side}>
          {excel && (
            <label className={styles.check}>
              <input type="checkbox" checked={multiple} onChange={(event) => onMultiple(event.target.checked)} />
              <span>
                <strong>Subida múltiple</strong>
                <small>Varios productos en un solo Excel: cada columna es un producto, con el EAN en la primera fila y sus series abajo.</small>
              </span>
            </label>
          )}
          {!multiple && !product && <ProductPicker onPick={load.setProduct} />}
          {!multiple && product && (
            <div className={styles.receipt}>
              <span><strong>{product.name}</strong> · EAN {product.code} · {units(product.missing, 'unidad', 'unidades')} sin serie</span>
              <button type="button" className="btn-tesla ghost sm" onClick={() => load.setProduct(null)}>Cambiar producto</button>
            </div>
          )}
          {(multiple || product) && (
            <div className={styles.file}>
              <Icon size={22} aria-hidden="true" />
              <span>
                <strong>{file?.name || (excel ? 'Elegí el Excel' : 'Elegí el TXT')}</strong>
                {preview && (
                  <small>{multiple && `${units(preview.length, 'columna', 'columnas')}, `}{units(total(preview, (column) => column.found), 'serie', 'series')}</small>
                )}
              </span>
              <input
                ref={input}
                type="file"
                hidden
                aria-label="Archivo con las series"
                accept={excel ? '.xlsx' : '.txt'}
                onChange={(event) => {
                  const [chosen] = event.target.files;
                  event.target.value = ''; // the same file, corrected, can be chosen again
                  if (chosen) load.setFile(chosen);
                }}
              />
              <button type="button" className={`btn-tesla ${file ? 'ghost' : 'outline-subtle-primary'} sm`} onClick={() => input.current.click()}>
                {file ? 'Cambiar archivo' : 'Elegir archivo'}
              </button>
            </div>
          )}
        </div>
        {error && <p role="alert" className={styles.error}>{error}</p>}
        {busy && !preview && <p className={page.nota}>Leyendo el archivo…</p>}
        {preview && (
          <>
            <FilePreview columns={preview} onAnswer={load.answer} />
            <div className={styles.actions}>
              <button type="button" className="btn-tesla ghost" disabled={busy} onClick={load.restart}>Cancelar</button>
              <button type="button" className="btn-tesla primary" disabled={busy || enters === 0} onClick={load.save}>
                <Upload size={16} aria-hidden="true" /> {busy ? 'Cargando…' : `Cargar ${units(enters, 'serie', 'series')}`}
              </button>
            </div>
            {outside > 0 && (
              <p className={`${page.nota} ${styles.right}`}>
                {outside === 1 ? 'Queda 1 afuera: después la podés bajar con el motivo.' : `Quedan ${outside} afuera: después las podés bajar con el motivo.`}
              </p>
            )}
          </>
        )}
      </fieldset>
    </section>
  );
}
