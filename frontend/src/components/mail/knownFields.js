// A template's fields: anything between braces on one line. The RRHH sanctions' own pattern (hooks/usePlaceholders.js)
// takes only plain letters, so {año} or {nombre y apellido} would reach the customer as they are.
export const FIELD = /\{([^{}\n]*[^{}\s][^{}\n]*)\}/g;
export const nameOf = (inside) => inside.trim().normalize('NFC');

/** The names of the fields in a text, once each. */
export const extractFields = (text) => [...new Set([...text.matchAll(FIELD)].map(([, inside]) => nameOf(inside)))];

// The fields Mail fills in by itself, as the RRHH sanctions do with the employee's; each one can still be changed. A
// user's variable never takes the place of one of these (`screen_names` in backend/app/services/mail/templates.py).
export const KNOWN_FIELDS = {
  nombre: 'Nombre del destinatario',
  empresa: 'Empresa del destinatario',
  mail: 'Primera dirección de Para',
  mi_nombre: 'Tu nombre',
  mi_mail: 'Dirección desde la que escribís',
  fecha: 'Fecha de hoy',
};

export const fieldLabel = (name) => name.replaceAll('_', ' ');
export const asFields = (names) => names.map((name) => `{${name}}`).join(', ');

/**
 * The known fields as data (`textVariables/variables.js`). `person`: who the first Para address (`to`) is, when it was
 * picked from the suggestions; `contact` and `company`: what the server knows of it. Only the names stay for the next mails.
 */
export const mailData = ({ to, person, contact, company, from, myName, today }) => {
  const firm = person?.empresa || company;
  const names = [{ from: 'Del contacto', value: person?.nombre || contact }, { from: 'De la empresa', value: firm }].filter((o) => o.value);
  const datum = (name, original, source, more = {}) => ({
    key: name, name, help: KNOWN_FIELDS[name], original: original || '', from: original ? source : '', saves: false, ...more,
  });
  return [
    datum('nombre', names[0]?.value, names[0]?.from, { saves: true, options: names, sample: 'Laura' }),
    datum('empresa', firm, 'Del destinatario', { sample: 'López SA' }),
    datum('mail', to, 'De Para', { sample: 'laura@ejemplo.com' }),
    datum('mi_nombre', myName, 'De tu usuario', { saves: true }),
    datum('mi_mail', from, 'De Desde'),
    datum('fecha', today, 'De hoy'),
  ];
};
