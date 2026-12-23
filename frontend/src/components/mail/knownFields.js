import { extractPlaceholders } from '../../hooks/usePlaceholders';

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

/** What is between braces but is not a field: accents, ñ, spaces or signs. */
export const wrongFields = (text) => [
  ...new Set((text.match(/\{[^{}\n]+\}/g) || []).filter((found) => extractPlaceholders(found).length === 0)),
];
