// A template's fields: anything between braces on one line. The RRHH sanctions' own pattern (hooks/usePlaceholders.js)
// takes only plain letters, so {año} or {nombre y apellido} would reach the customer as they are.
export const FIELD = /\{([^{}\n]*[^{}\s][^{}\n]*)\}/g;
export const nameOf = (inside) => inside.trim().normalize('NFC');

/** The names of the fields in a text, once each. */
export const extractFields = (text) => [...new Set([...text.matchAll(FIELD)].map(([, inside]) => nameOf(inside)))];

/** The text with each field that has a value replaced by it; the others stay as they are. */
export const fillFields = (text, values) =>
  text.replace(FIELD, (field, inside) => {
    const name = nameOf(inside);
    return Object.hasOwn(values, name) && values[name].trim() ? values[name] : field;
  });

/** Where each field is: [{index, length}]. */
export const fieldPositions = (text) => [...text.matchAll(FIELD)].map(({ index, 0: field }) => ({ index, length: field.length }));

// The fields Mail fills in by itself, as the RRHH sanctions do with the employee's; each one can still be changed.
export const KNOWN_FIELDS = {
  nombre: 'Nombre del destinatario, si lo elegiste de las sugerencias',
  empresa: 'Empresa del destinatario, si lo elegiste de las sugerencias',
  mail: 'Primera dirección de Para',
  mi_nombre: 'Tu nombre',
  mi_mail: 'Dirección desde la que escribís',
  fecha: 'Fecha de hoy',
};

export const isKnownField = (name) => Object.hasOwn(KNOWN_FIELDS, name);
export const fieldLabel = (name) => name.replaceAll('_', ' ');
export const asFields = (names) => names.map((name) => `{${name}}`).join(', ');

/** Values of the known fields. `person`: who the first Para address is, when it was picked from the suggestions. */
export const knownValues = ({ to, person, from, myName }) => ({
  nombre: person?.nombre || '',
  empresa: person?.empresa || '',
  mail: to || '',
  mi_nombre: myName || '',
  mi_mail: from || '',
  fecha: new Date().toLocaleDateString('es-AR', {
    timeZone: 'America/Argentina/Buenos_Aires',
    day: '2-digit',
    month: '2-digit',
    year: 'numeric',
  }),
});
