import { openBlob } from '../../utils/openBlob';

const SHOWN = 3;
/** What is said of each reason, for one and for several. The rest of the reasons say it by themselves. */
const WORDS = {
  repeated: ['está repetida en el archivo', 'están repetidas en el archivo'],
  ean: ['es el EAN de un producto, no una serie', 'son el EAN de un producto, no una serie'],
  title: ['es el título de la columna', 'son el título de la columna'],
  digits: [
    'perdió dígitos en Excel. Poné esa celda como texto y volvé a escribirla',
    'perdieron dígitos en Excel. Poné esas celdas como texto y volvé a escribirlas',
  ],
  cell: ['no es un texto ni un número entero', 'no son un texto ni un número entero'],
  invisible: ['tiene un carácter que no se ve', 'tienen un carácter que no se ve'],
  long: ['es demasiado larga', 'son demasiado largas'],
  taken: ['ya estaba cargada', 'ya estaban cargadas'],
  elsewhere: ['está en otro producto', 'están en otro producto'],
};

/** The lines under a product of the preview: "2 ya estaban cargadas: SN-1, SN-2". */
export function leftOutLines(leftOut) {
  const groups = new Map();
  leftOut.forEach((one) => {
    const kind = one.other_product ? 'elsewhere' : one.code;
    groups.set(kind, [...(groups.get(kind) || []), one]);
  });
  return [...groups].map(([kind, ones]) => {
    const which = ones.map((one) => (one.other_product ? `${one.serial}, ${one.other_product}` : one.serial));
    const text = `${ones.length} ${WORDS[kind][ones.length === 1 ? 0 : 1]}`;
    return ones.length > SHOWN ? text : `${text}: ${which.join(kind === 'elsewhere' ? '; ' : ', ')}`;
  });
}

/** Everything that stayed out, with its reason, in an Excel whose cells are text: it can be corrected and used again. */
export async function downloadLeftOut(columns) {
  const { utils, write } = await import('xlsx');
  const rows = columns.flatMap((column) => column.left_out.map((one) => [column.code, column.name || '', one.serial, one.reason]));
  const sheet = utils.aoa_to_sheet([['EAN', 'Producto', 'Serie', 'Motivo'], ...rows]);
  Object.keys(sheet).filter((key) => key[0] !== '!').forEach((key) => { sheet[key].z = '@'; });
  sheet['!cols'] = [{ wch: 18 }, { wch: 36 }, { wch: 26 }, { wch: 70 }];
  const book = utils.book_new();
  utils.book_append_sheet(book, sheet, 'Quedaron afuera');
  const type = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet';
  openBlob(new Blob([write(book, { type: 'array', bookType: 'xlsx' })], { type }), { filename: 'series-que-quedaron-afuera.xlsx' });
}
