import { claveDia } from '../formato';

/** 15/01, the Buenos Aires day of an instant. */
export const day = (iso) => claveDia(iso).split('-').reverse().slice(0, 2).join('/');

const until = (iso, open) => (iso ? `hasta el ${day(iso)}` : open);

/** What a loan lets its person do. */
export const doing = (loan) => {
  if (!loan.responde) return 'Solo lee';
  return loan.responde_linea ? `Lee, y responde desde ${loan.responde_linea}` : 'Lee y responde';
};

export const span = (loan, open = 'hasta que lo quites') =>
  `${loan.estado === 'por_empezar' ? `desde el ${day(loan.desde)} ` : ''}${until(loan.hasta, open)}`;

const covering = (who, line, end) => [`Cubrís ${who ? `a ${who}` : `la línea ${line}`}`, end && `hasta el ${day(end)}`].filter(Boolean).join(' ');

/** On a chat of the list: whom I cover. */
export const lentChip = (chat) => covering(chat.prestado_de, chat.linea, chat.prestado_hasta);
export const coverTitle = (loan) => `${covering(loan.vendedor, loan.linea, loan.hasta)}.`;

/** Where the reply box would be, on a lent chat I cannot answer. */
export const lentNote = (loan) => {
  if (loan.problema)
    return `No podés responder: la línea ${loan.responde_linea} ahora no se puede usar. Avisale a ${loan.otorgado_por || 'quien te lo prestó'}.`;
  if (loan.responde) return 'No podés responder desde esta línea.';
  return `Te prestaron este chat ${until(loan.hasta, 'sin fecha de fin')}: podés leerlo, no responder.`;
};

export const leftByText = (line) => `Salió por ${line}. La respuesta del cliente entra ahí.`;
