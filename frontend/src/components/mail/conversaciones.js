// The list grouped by conversation: a conversation is one of ONE mailbox, so its key carries both.
export const claveDe = (c) => `${c.buzon_id}|${c.clave}`;

/** The page with this mail read: the same one when it was read already. `conversaciones` hold their unread ids. */
export const conLeido = (pagina, mail) => {
  const c = pagina.conversaciones?.find((x) => x.ids_no_leidos.includes(mail.id));
  if (!c) return pagina;
  return {
    ...pagina,
    // Recibidos counts the unread mail of the INBOX.
    no_leidos: Math.max(0, (pagina.no_leidos || 0) - (mail.carpeta === 'INBOX' ? 1 : 0)),
    conversaciones: pagina.conversaciones.map((x) =>
      x === c ? { ...x, ids_no_leidos: x.ids_no_leidos.filter((id) => id !== mail.id) } : x,
    ),
  };
};
