import { useState } from 'react';
import { ScanLine } from 'lucide-react';
import Message from './Message';
import { arrival } from './reception';
import styles from './Serials.module.css';

/** "Contá lo que llegó": the EAN of a box takes to its line. A product can be in two, one for each depot: the first one
 * that still misses units. */
export default function ReceptionScan({ orderId, lines, counts }) {
  const [code, setCode] = useState('');
  const [message, setMessage] = useState(null);

  const find = (event) => {
    event.preventDefault();
    const read = code.trim();
    if (!read) return;
    setCode('');
    const same = lines.map((line) => arrival(line, counts)).filter((line) => String(line.code).toUpperCase() === read.toUpperCase());
    if (same.length === 0) {
      setMessage({ tone: 'danger', title: `${read} no está en esta compra`, text: 'Fijate si la caja es de otra compra, o si leíste otro código en vez del EAN.' });
      return;
    }
    const line = same.find((one) => one.missing > 0) || same.find((one) => one.left > 0);
    if (!line) {
      setMessage({ tone: 'success', title: `Es el que se pidió: ${same[0].name}`, text: 'Ya están contadas todas.' });
      return;
    }
    setMessage({ tone: 'success', title: `Es el que se pidió: ${line.name}`, text: 'Contá las unidades y poné cuántas llegaron.' });
    document.getElementById(`qty-${orderId}-${line.podId}`)?.focus();
  };

  return (
    <section className={styles.scan} aria-label="Contá lo que llegó">
      <div className={styles.scanHead}>
        <strong>Contá lo que llegó</strong>
        <span className={styles.muted}>El EAN te lleva a la línea</span>
      </div>
      <form className={styles.scanBox} onSubmit={find}>
        <ScanLine size={18} aria-hidden="true" />
        <input
          className={styles.field}
          aria-label="EAN de una caja"
          placeholder="Pistoleá el EAN de una caja"
          value={code}
          onChange={(event) => setCode(event.target.value)}
          maxLength={200}
          autoComplete="off"
        />
      </form>
      <div role="status" className={styles.messages}>{message && <Message {...message} />}</div>
    </section>
  );
}
