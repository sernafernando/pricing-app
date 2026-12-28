import Message from './Message';
import { arrival } from './reception';
import { joined, units } from './format';

/** What arrived and can't be sold yet, and why the purchase isn't controlled. */
export default function PendingSerials({ lines, counts }) {
  const pending = lines.map((line) => arrival(line, counts)).filter((line) => line.pending > 0);
  if (pending.length === 0) return null;
  const total = pending.reduce((sum, line) => sum + line.pending, 0);
  const one = total === 1;
  return (
    <Message
      tone="warning"
      title={`${one ? 'Llegó' : 'Llegaron'} ${units(total, 'unidad', 'unidades')} sin serie`}
      text={`${joined(pending.map((line) => `${line.pending} de ${line.name}`))}. ${one ? 'No se vende hasta que tenga' : 'No se venden hasta que tengan'} su serie, y la recepción no queda controlada. Podés guardar y seguir después.`}
    />
  );
}
