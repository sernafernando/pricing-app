import { Undo2 } from 'lucide-react';
import { StatusPill } from '../kit';
import styles from './CancelledInTransit.module.css';
import { EXITS, checked, when } from './format';
import { Button, Carrier } from './Parts';

const RED_DAYS = 14;
const AMBER_DAYS = 7;
export function Days({ days }) {
  const tone = days >= RED_DAYS ? 'danger' : days >= AMBER_DAYS ? 'warning' : 'neutral';
  return <StatusPill tone={tone} variant="soft">{days === 1 ? '1 día' : `${days} días`}</StatusPill>;
}
export const Small = ({ children }) => <span className={styles.small}>{children}</span>;
export const When = ({ at }) => <span className={styles.when}>{when(at)}</span>;
export const Undo = (props) => <Button {...props}><Undo2 size={14} /> Deshacer</Button>;

export function Took({ parcel, left = true }) {
  return (
    <>
      <Carrier carrier={parcel.carrier} />
      {parcel.now_with && <Small>Ahora asignado a {parcel.now_with.name}</Small>}
      {left && parcel.left_at && <Small>Salió {when(parcel.left_at)}{parcel.scanned_by && ` · ${parcel.scanned_by}`}</Small>}
    </>
  );
}

export const Mark = ({ mark, yes, no, tone = 'info' }) =>
  mark ? <><StatusPill tone={tone} variant="soft">{yes}</StatusPill><Small>{when(mark.at)} · {mark.by}</Small></> : <Small>{no}</Small>;

const DELIVERED = { ml: 'Mercado Libre dice que se entregó', shipments: 'En Envíos figura como entregado' };
export const Delivered = ({ by }) =>
  by && <strong className={styles.settle}>{DELIVERED[by]}. Arreglalo con la mensajería y quitá la marca.</strong>;

/** Taking off what the messenger was charged: it turned up, or it was delivered. */
export function Settle({ parcel, act }) {
  return (
    <>
      {parcel.invoiced && <Button disabled={act.busy} onClick={() => act.settle(parcel, 'invoiced')}>Quitar Facturado</Button>}
      {parcel.covered && <Button disabled={act.busy} onClick={() => act.settle(parcel, 'covered')}>Quitar Cubierto</Button>}
    </>
  );
}

export function Exit({ parcel }) {
  if (parcel.exit !== 'scan') return EXITS[parcel.exit];
  return <><StatusPill tone="info" variant="soft">Sin confirmar</StatusPill><Small>Solo nuestro escaneo: puede estar en el depósito</Small></>;
}

export function Back({ parcel }) {
  const { text, tone, notes } = checked(parcel);
  const charged = [parcel.invoiced && 'facturado a la mensajería', parcel.covered && 'cubierto por ellos'].filter(Boolean);
  return (
    <>
      <StatusPill tone={tone} variant="soft">{text}</StatusPill>
      {notes.map((note) => <Small key={note}>{note}</Small>)}
      {charged.length > 0 && <strong className={styles.settle}>Ya estaba {charged.join(' y ')}: a arreglar</strong>}
      <Delivered by={parcel.delivered} />
    </>
  );
}
