// The list grouped by conversation: a conversation is one of ONE mailbox, so its key carries both.
export const claveDe = (c) => `${c.buzon_id}|${c.clave}`;

/** The mail of a page of either list, as rows: what the unread circles need to know of each. */
export const filasDe = (pagina) =>
  pagina.conversaciones?.flatMap((c) =>
    c.ids.map((id, i) => ({
      id,
      buzon_id: c.buzon_id,
      carpeta: c.carpetas[i],
      entrante: !c.ids_enviados.includes(id),
      leido: !c.ids_no_leidos.includes(id),
    })),
  ) ?? pagina.mensajes;

/** The page with those mails (a Set of ids) read, and its own unread count (Recibidos shows it while the folder tree never loaded). */
export const conLeidos = (pagina, ids) => {
  const nuevos = filasDe(pagina).filter((m) => ids.has(m.id) && m.leido === false);
  if (nuevos.length === 0) return pagina;
  return {
    ...pagina,
    no_leidos: Math.max(0, (pagina.no_leidos || 0) - nuevos.filter((m) => m.entrante).length),
    ...(pagina.conversaciones
      ? { conversaciones: pagina.conversaciones.map((c) => ({ ...c, ids_no_leidos: c.ids_no_leidos.filter((id) => !ids.has(id)) })) }
      : { mensajes: pagina.mensajes.map((m) => (nuevos.includes(m) ? { ...m, leido: true } : m)) }),
  };
};
