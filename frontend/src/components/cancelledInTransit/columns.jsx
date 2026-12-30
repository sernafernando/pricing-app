import { PackageX, RotateCcw } from 'lucide-react';
import styles from './CancelledInTransit.module.css';
import { Back, Days, Exit, Mark, Small, Took, Undo, When } from './Cells';
import { Button } from './Parts';

/** Each column: its title, what it shows of a parcel, and what can be done, which only who can mark sees. */
export const COLUMNS = {
  waiting: [
    ['Mensajería', (p) => <Took parcel={p} />],
    ['Se canceló', (p) => <When at={p.cancelled_at} />],
    ['Se espera hace', (p) => <Days days={p.days} />],
    ['Salida', (p) => <Exit parcel={p} />],
    ['', (p, act) => (
      <span className={styles.actions}>
        <Button primary disabled={act.busy} onClick={() => act.returned(p)}><RotateCcw size={14} /> Volvió</Button>
        <button type="button" className={`btn-tesla sm ${p.suggest_lost ? 'outline-subtle-warning' : 'ghost'}`} onClick={() => act.lost(p)}>
          <PackageX size={14} /> {p.suggest_lost ? '¿Extraviado?' : 'Extraviado'}
        </button>
      </span>
    )],
  ],
  back: [
    ['Mensajería', (p) => <Took parcel={p} />],
    ['Volvió', (p) => <><When at={p.back.at} /><Small>{p.back.by}</Small></>],
    ['Cómo se controló', (p) => <Back parcel={p} />],
    ['', (p, act) => (
      <span className={styles.actions}>
        {p.invoiced && <Button disabled={act.busy} onClick={() => act.settle(p, 'invoiced')}>Quitar Facturado</Button>}
        {p.covered && <Button disabled={act.busy} onClick={() => act.settle(p, 'covered')}>Quitar Cubierto</Button>}
        <Undo disabled={act.busy} onClick={() => act.undo(p, 'returned')} />
      </span>
    )],
  ],
  lost: [
    ['Mensajería', (p) => <Took parcel={p} />],
    ['Extraviado desde', (p) => <><When at={p.lost.at} /><Small>{p.lost.by}</Small>{p.lost.note && <Small>«{p.lost.note}»</Small>}</>],
    ['Facturado', (p) => <Mark mark={p.invoiced} yes="Facturado" no="Sin facturar" />],
    ['Cubierto', (p) => <Mark mark={p.covered} yes="Cubierto" no="Sin cubrir" tone="success" />],
    ['', (p, act) => (
      <span className={styles.actions}>
        <Button primary disabled={act.busy} onClick={() => act.returned(p)}><RotateCcw size={14} /> Volvió</Button>
        <Undo disabled={act.busy} onClick={() => act.undo(p, 'lost')} />
      </span>
    )],
  ],
  old: [
    ['Mensajería', (p) => <Took parcel={p} left={false} />],
    ['Salió', (p) => <>{p.left_at ? <When at={p.left_at} /> : 'Sin fecha'}{p.scanned_by ? <Small>{p.scanned_by}</Small> : <Small>Sin nuestro escaneo</Small>}</>],
    ['Se canceló', (p) => <When at={p.cancelled_at} />],
  ],
};
