import StatusPill from '../kit/StatusPill';
import { isTest } from './invoiceState';

/** Beside every number that ARCA's homologation gave: it is not a real document. */
export default function TestMark({ environment }) {
  if (!isTest(environment)) return null;
  return (
    <StatusPill tone="warning" variant="soft">
      PRUEBA · ARCA homologación
    </StatusPill>
  );
}
