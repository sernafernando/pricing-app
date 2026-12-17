// Mail domains (handoffs/mail-dominios-servidor-tarea.md): a new mailbox is filled from its domain's servers. The
// security goes with the port: IMAP 993 is SSL/TLS; SMTP 465 is SSL/TLS and 587 is STARTTLS.

export const SEGURIDAD = { 993: 'SSL/TLS', 465: 'SSL/TLS', 587: 'STARTTLS' };

export const puertoConSeguridad = (puerto) => `${puerto} · ${SEGURIDAD[puerto] ?? 'sin cifrar'}`;

// What follows the last "@", lower-cased: "Ana@Example.com" → "example.com"; no "@" → "".
export const dominioDe = (direccion) => {
  const arroba = (direccion || '').lastIndexOf('@');
  return arroba < 0 ? '' : direccion.slice(arroba + 1).trim().toLowerCase();
};

export const buscarDominio = (dominios, direccion) => {
  const dominio = dominioDe(direccion);
  return (dominio && dominios.find((d) => d.dominio === dominio)) || null;
};

export const CAMPOS_SERVIDOR = ['imap_host', 'imap_puerto', 'smtp_host', 'smtp_puerto'];

// The domain's servers over the form values, except the ones typed by hand (`aMano`): those are the user's.
export const llenarDesdeDominio = (valores, dominio, aMano = []) => ({
  ...valores,
  ...Object.fromEntries(CAMPOS_SERVIDOR.filter((k) => !aMano.includes(k)).map((k) => [k, dominio[k]])),
});
