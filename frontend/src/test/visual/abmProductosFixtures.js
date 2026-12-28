/**
 * The approved ABM de productos mock's own data (handoffs/diseno-abm-productos/mock-aprobado.html, real prod
 * products), shaped as the backend answers it, so the real screen can be put next to the mock section by section.
 */

const fila = (item_id, nombre, ean, stock, tipo = null, specs_completos = null, specs_total = null) => ({
  item_id,
  codigo: ean,
  ean,
  nombre,
  marca: null,
  stock,
  tipo,
  specs_completos,
  specs_total,
});

export const LISTA = [
  fila(4444, 'IMPRESORA XEROX B110 LASER B/N USB WIFI (2367)', '095205052367', 1433),
  fila(455, 'Adaptador Bluetooth 5.0 TP-Link UB500 Nano USB', '4897098683446', 964),
  fila(70, 'CAMARA IP WIFI TP LINK TAPO C200 SD DAY/NIGHT MOV REMOTO', '1210002615013', 944),
  fila(646, 'RESMA PUNAX A4 210X297MM 500H 75GRS', '7792540294805', 743),
  fila(22, 'EXTENSOR DE RANGO WIFI TP LINK RE200 AC750', '6935364080433', 708),
  fila(4486, 'LAMPARA SMART TP LINK TAPO L530E RGB E27 (3217)', '1210002613217', 694),
  { ...fila(4874, 'NB ASUS E1504FA 15.6" R5-40 8GB D5 512GB  FDOS (9921)', '4711636459921', 131, 'notebook', 9, 17), variantes: 4, variantes_sin_seguir: 3 },
  fila(4897, 'NB ASUS E1504FA 15.6" R5-40 8GB D5 512GB  W11H', '4711636459921-WH', 131, 'notebook', 17, 17),
  fila(4500, 'NB HP 255 G10 R3 7335U 8GB D5 512GB 15" W11H (2993)', '199642202993', 128, 'notebook', 12, 17),
  { ...fila(4900, 'NB HP 250R G10 I5-120U 16GB D5-5200 512GB 15.6" FDOS (2653)', '821844832653', 99, 'notebook', 11, 17), variantes: 2, variantes_sin_seguir: 0 },
  fila(4907, 'NB HP 250R G10 I5-120U 16GB D5-5200 512GB 15.6" W11H (2653)', '821844832653-WH', 99, 'notebook', 9, 17),
  fila(4908, 'NB HP 250R G10 I5-120U 16GB D5-5200 512GB 15.6" W11P (2653)', '821844832653-WP', 99, 'notebook', 10, 17),
  fila(4193, 'NB LENOVO V15 G5 IRL I3-1315U 8GB D5 512GB SSD 15.6" FHD FDOS (7449)', '199271947449', 98, 'notebook', 16, 17),
  fila(4237, 'NB ASUS ZENBOOK 14 R7-8840HS 16GB D5 1TB SSD W11H (1131)', '4711387961131', 94, 'notebook', 16, 17),
  fila(4626, 'PC ARMADA ATHLON 3000G AM4 8GB 128GB SSD KIT W11H', 'PC-3000G-A-8G-128', 15, 'pc', 16, 23),
  fila(466, 'PC ARMADA GAMER R4600G A320M 16GB 240GB', 'PC-R4600G-A-16G', 0, 'pc', 5, 23),
  fila(468, 'PC ARMADA GAMER R5600G A320M 16GB 240GB', 'PC-R5600G-A-16G', 0, 'pc', 5, 23),
];

export const TOTALES = { todos: 4561, notebook: 671, pc: 133 };

const campo = (valor, gbp = valor, extra = {}) => ({ valor, gbp, overrideado: valor !== gbp, ...extra });

const ML_TITULO_455 = 'Adaptador Bluetooth 5.0 Usb Nano Tp-link Ub500 Para Pc Notebook';
const ML_DESC_455 =
  'Adaptador Nano Tp. Link UB500 SB Bluetooth 5.0 Marca: Tp-link Color: Negro SKu: UB500 Requisitos del sistema: Los sistemas operativos compatibles incluyen Win 11 / 10 / 8.1 / 7 Estándares y Protocolos: Bluetooth 5.0 Interfaz: USB 2.0 Conectividad inalámbrica : proporciona una comunicación estable y conveniente entre los dispositivos Bluetooth y su PC o ordenador portátil Contenido del Paquete: Ada';
const GBP_DESC_455 =
  'ADAPTADOR BLUETOOTH USB NANO TP-LINK UB400 NOTEBOOK PC ESPECIFICACIONES TÉCNICAS - Marca: Tp-link - Modelo: Ub400 - Estándares y Protocolos Bluetooth 4.0 - Interfaz USB 2.0 - Dimensiones 14.8 × 6.8 × 18.9 mm (0.58 × 0.27 × 0.74 in) - Certificaciones FCC, CE, RoHS - Contenido del Paquete UB400 Adaptador nano USB Bluetooth 4.0. - Guía de Instalación Rápida - Requisitos del sistema Windows 10/8.1/8/7';
const TN_455 = 'Adaptador TP-Link Nano USB Bluetooth 5.0 UB500';

export const MAESTRO = {
  455: {
    item_id: 455,
    codigo: '4897098683446',
    tipo_specs: null,
    campos: {
      nombre: campo('Adaptador Bluetooth 5.0 TP-Link UB500 Nano USB', 'BLUETOOTH TPLINK NANO USB UB500 BT 5.0'),
      ean: campo('4897098683446'),
      codigo_fabricante: campo('UB500'),
      marca_id: campo(12, 12, { nombre: 'TP-LINK', gbp_nombre: 'TP-LINK' }),
      categoria_id: campo(61, 61, { nombre: 'CONECTIVIDAD', gbp_nombre: 'CONECTIVIDAD' }),
      subcategoria_id: campo(3855, 3855, { nombre: 'ANTENAS WIFI', gbp_nombre: 'ANTENAS WIFI' }),
      garantia_dias: campo(180),
      peso_g: campo(35),
      ancho_cm: campo(14),
      largo_cm: campo(9),
      alto_cm: campo(3),
    },
    unidades_caja: null,
    textos: {
      titulo_ml: { fuente: 'ml', elegida: false, valor: ML_TITULO_455, fuentes: { ml: ML_TITULO_455, tn: TN_455, gbp: 'Adaptador Bluetooth Usb Nano Tp-link Ub400 Para Notebook Pc' } },
      titulo_web: { fuente: 'tn', elegida: false, valor: TN_455, fuentes: { tn: TN_455, ml: ML_TITULO_455, nombre: 'Adaptador Bluetooth 5.0 TP-Link UB500 Nano USB' } },
      descripcion_ml: { fuente: 'ml', elegida: false, valor: ML_DESC_455, fuentes: { ml: ML_DESC_455, tn: null, gbp: GBP_DESC_455 } },
      descripcion_web: { fuente: 'tn', elegida: true, valor: null, fuentes: { tn: null, ml: ML_DESC_455, gbp: GBP_DESC_455 } },
    },
    mla_ganadora: 'MLA1824169308',
    lectura: {
      costo: 4.6606,
      moneda_costo: 'USD',
      iva: 10.5,
      stock: 964,
      precio_lista_ml: 11999,
      proveedor: 'PC-ARTS ARGENTINA S.A.',
      publicaciones_ml: 29,
      tn_producto_id: 266585719,
      tn_publicado: true,
    },
    can_edit: true,
    can_edit_unidades: true,
  },
  4874: {
    item_id: 4874,
    codigo: '4711636459921',
    tipo_specs: 'notebook',
    campos: {
      nombre: campo('NB ASUS E1504FA 15.6" R5-40 8GB D5 512GB  FDOS (9921)'),
      ean: campo('4711636459921'),
      codigo_fabricante: campo('E1504FA-BQ2783'),
      marca_id: campo(7, 7, { nombre: 'ASUS', gbp_nombre: 'ASUS' }),
      categoria_id: campo(46, 46, { nombre: 'NOTEBOOK', gbp_nombre: 'NOTEBOOK' }),
      subcategoria_id: campo(3901, 3901, { nombre: 'OFICINA', gbp_nombre: 'OFICINA' }),
      garantia_dias: campo(180),
      peso_g: campo(2700),
      ancho_cm: campo(49),
      largo_cm: campo(7),
      alto_cm: campo(29),
    },
    unidades_caja: null,
    textos: {
      titulo_ml: { fuente: 'ml', elegida: false, valor: 'Asus E1504fa 15.6 R5-40 8gb 512gb Fdos', fuentes: { ml: 'Asus E1504fa 15.6 R5-40 8gb 512gb Fdos', tn: null, gbp: 'NB ASUS ZENBOOK I5-1135G7 8GB 512GB W10 ESP (0109)' } },
      titulo_web: { fuente: 'ml', elegida: false, valor: 'Asus E1504fa 15.6 R5-40 8gb 512gb Fdos', fuentes: { tn: null, ml: 'Asus E1504fa 15.6 R5-40 8gb 512gb Fdos', nombre: 'NB ASUS E1504FA 15.6" R5-40 8GB D5 512GB  FDOS (9921)' } },
      descripcion_ml: { fuente: null, elegida: false, valor: null, fuentes: { ml: null, tn: null, gbp: null } },
      descripcion_web: { fuente: null, elegida: false, valor: null, fuentes: { tn: null, ml: null, gbp: null } },
    },
    mla_ganadora: 'MLA2255804121',
    lectura: { costo: 487.31, moneda_costo: 'USD', iva: 10.5, stock: 131, precio_lista_ml: null, proveedor: 'AIR S.R.L.', publicaciones_ml: 5, tn_producto_id: null, tn_publicado: null },
    can_edit: true,
    can_edit_unidades: true,
  },
};

export const VINCULOS = {
  455: {
    item_id: 455,
    origen: 'sku',
    tn: { tn_product_id: 266585719, nombre: TN_455, skus: ['4897098683446'], precio: 20633, published: true, item_id: 455 },
    can_edit: true,
  },
  4874: { item_id: 4874, origen: null, tn: null, can_edit: true },
};

const NOTEBOOK = [
  ['cpu_marca', 'Procesador', 'Marca', 'categorico', null],
  ['cpu_linea', 'Procesador', 'Línea', 'categorico', null],
  ['cpu_modelo', 'Procesador', 'Modelo', 'categorico', null],
  ['ram_gb', 'Memoria', 'Capacidad', 'numerico', 'GB'],
  ['ram_tipo', 'Memoria', 'Tipo', 'categorico', null],
  ['pantalla_pulgadas', 'Pantalla', 'Tamaño', 'numerico', 'pulgadas'],
  ['pantalla_resolucion', 'Pantalla', 'Resolución', 'categorico', null],
  ['pantalla_panel', 'Pantalla', 'Tipo de panel', 'categorico', null],
  ['pantalla_hz', 'Pantalla', 'Frecuencia', 'numerico', 'Hz'],
  ['disco_gb', 'Almacenamiento', 'Capacidad total', 'numerico', 'GB'],
  ['disco_tipo', 'Almacenamiento', 'Tipo', 'categorico', null],
  ['so_nombre', 'Sistema operativo', 'Sistema', 'categorico', null],
  ['so_edicion', 'Sistema operativo', 'Edición', 'categorico', null],
  ['gpu_tipo', 'Placa de video', 'Tipo', 'categorico', null],
  ['gpu_marca', 'Placa de video', 'Marca', 'categorico', null],
  ['gpu_modelo', 'Placa de video', 'Modelo', 'categorico', null],
  ['gpu_vram_gb', 'Placa de video', 'Memoria de video', 'numerico', 'GB'],
];

export const CAMPOS_SPECS = NOTEBOOK.map(([nombre, grupo, etiqueta, tipo, unidad]) => ({ nombre, grupo, etiqueta, tipo, unidad }));

const VALORES_4874 = {
  cpu_marca: ['AMD', 'erp_name'],
  cpu_linea: ['Ryzen 5', 'erp_name'],
  cpu_modelo: ['40', 'erp_name'],
  ram_gb: [8, 'erp_name'],
  ram_tipo: ['DDR5', 'erp_name'],
  pantalla_pulgadas: [15.6, 'erp_name'],
  pantalla_resolucion: ['1920x1080', 'manual'],
  disco_gb: [512, 'erp_name'],
  so_nombre: ['FreeDOS', 'erp_name'],
};

export const SPECS_4874 = {
  item_id: 4874,
  tipo: 'notebook',
  campos: NOTEBOOK.map(([c, grupo, etiqueta]) => ({ campo: c, grupo, etiqueta, valor: VALORES_4874[c]?.[0] ?? null, origen: VALORES_4874[c]?.[1] ?? null })),
  completos: 9,
  total: 17,
  can_edit: true,
};

const COD = '199271947425';
const conBase = (campos) =>
  campos.map((c) =>
    c.campo === 'ram_gb' ? { ...c, valor: 32, valor_base: c.valor, origen: 'codigo' } : { ...c, valor_base: c.valor, origen: 'base' },
  );
const variante = (item_id, sufijo, over = {}) => ({
  item_id, codigo: `${COD}-${sufijo}`, descripcion: null, sufijo, entendido: true, contradice: false, hereda: true, nombra: [], fijos: [],
  faltan: [], ram_gb: 8, disco_gb: 512, so_nombre: 'FreeDOS', so_edicion: null, ...over,
});
const WIN = { so_nombre: 'Windows', so_edicion: 'Home' };
const SO = ['so_nombre', 'so_edicion'];

/** A base with every kind of variant (invented): read, not understood, contradicted by its title. */
export const SPECS_BASE = {
  ...SPECS_4874,
  codigo: COD,
  avisos: [],
  variante_de: null,
  variantes: [
    variante(9001, '16', { ram_gb: 16, nombra: ['ram_gb'], fijos: ['ram_gb'] }),
    variante(9002, '32WH', { ram_gb: 32, ...WIN, nombra: ['ram_gb', ...SO], fijos: ['ram_gb', ...SO] }),
    variante(9003, '1TWP', { disco_gb: 1024, ...WIN, so_edicion: 'Pro', nombra: ['disco_gb', ...SO], fijos: ['disco_gb', ...SO] }),
    variante(9004, 'WH', { so_nombre: null, contradice: true, nombra: SO, fijos: SO, faltan: ['so_nombre'] }),
    variante(9005, 'OB', {
      entendido: false, ram_gb: null, disco_gb: null, so_nombre: null, fijos: ['ram_gb', 'disco_gb', ...SO], faltan: ['ram_gb', 'disco_gb', 'so_nombre'],
    }),
  ],
};

/** The same base with variants that do not follow it yet, one of them with a code nobody understands. */
export const SPECS_BASE_SUELTAS = {
  ...SPECS_BASE,
  variantes: SPECS_BASE.variantes.slice(0, 3).map((v) => ({ ...v, hereda: v.item_id === 9001 })).concat({
    ...SPECS_BASE.variantes[4], hereda: false, ram_gb: 16, disco_gb: 480, ...WIN, faltan: [],
  }),
};
const cambio = (campo, grupo, etiqueta, hoy, nuevo, origen, origen_hoy = 'ml') => ({ campo, grupo, etiqueta, hoy, nuevo, origen_hoy, origen });
export const PREVIA_HERENCIA = {
  codigo: 'abc',
  variantes: [
    {
      item_id: 9002, codigo: `${COD}-32WH`, pedida: true, bloqueo: null,
      cambios: [
        cambio('ram_tipo', 'Memoria', 'Tipo', 'DDR4', 'DDR5', 'base'),
        cambio('pantalla_resolucion', 'Pantalla', 'Resolución', '1366x768', '1920x1080', 'base', 'manual'),
        cambio('gpu_tipo', 'Placa de video', 'Tipo', 'Dedicada', 'Integrada', 'base'),
        cambio('gpu_vram_gb', 'Placa de video', 'Memoria', 4, null, null),
      ],
    },
    { item_id: 9003, codigo: `${COD}-1TWP`, pedida: true, bloqueo: null, cambios: [cambio('disco_gb', 'Almacenamiento', 'Capacidad', 512, 1024, 'codigo')] },
    {
      item_id: 9005, codigo: `${COD}-OB`, pedida: true, bloqueo: 'sin_entender',
      cambios: [
        cambio('ram_gb', 'Memoria', 'Capacidad', 16, null, null),
        cambio('disco_gb', 'Almacenamiento', 'Capacidad', 480, null, null),
        cambio('so_nombre', 'Sistema operativo', 'Sistema', 'Windows', null, null),
      ],
    },
  ],
};
export const HISTORIAL_HERENCIA = [
  { id: 2, fecha: '2026-12-28T19:50:00Z', usuario: 'Ana Pérez', siguen: [`${COD}-16`], dejan: [], deshace: false, se_puede_deshacer: true },
  { id: 1, fecha: '2026-12-28T19:40:00Z', usuario: 'Ana Pérez', siguen: [], dejan: [`${COD}-16`], deshace: false, se_puede_deshacer: false },
];

export const SPECS_VARIANTE = {
  ...SPECS_4874,
  codigo: `${COD}-32`,
  campos: conBase(SPECS_4874.campos),
  avisos: [],
  variantes: [],
  variante_de: { item_id: 4874, codigo: COD, sufijo: '32', entendido: true, contradice: false, hereda: true, editables: [] },
};

export const MARCAS = [
  { id: 7, nombre: 'ASUS', activa: true, productos: 300 },
  { id: 20, nombre: 'GAUSS', activa: true, productos: 80 },
  { id: 3, nombre: 'HP', activa: true, productos: 120 },
  { id: 5, nombre: 'LENOVO', activa: true, productos: 150 },
  { id: 12, nombre: 'TP-LINK', activa: true, productos: 520 },
  { id: 30, nombre: 'XEROX', activa: true, productos: 40 },
];

export const CATEGORIAS = [
  { id: 61, nombre: 'CONECTIVIDAD', activa: true, subcategorias: [{ id: 3855, nombre: 'ANTENAS WIFI', activa: true }] },
  { id: 46, nombre: 'NOTEBOOK', activa: true, subcategorias: [{ id: 3901, nombre: 'OFICINA', activa: true }] },
];

const imagenDe = (item_id, sufijo, ram_gb, disco_gb, so_edicion, over = {}) => ({
  item_id,
  codigo: sufijo ? `${COD}-${sufijo}` : COD,
  sufijo,
  ram_gb,
  disco_gb,
  so_nombre: so_edicion ? 'Windows' : 'FreeDOS',
  so_edicion,
  problema: null,
  cargar_en: null,
  version: `v${item_id}`,
  ...over,
});

export const IMAGENES = {
  item_id: 4874,
  codigo: COD,
  foto: { ancho: 1200, alto: 1000, esquinas: [[182, 70], [1018, 70], [1018, 596], [182, 596]], pantalla: 'negra', version: 'f1' },
  linea: 'Ryzen 5',
  procesador: 'AMD Ryzen 5',
  pantalla: '14" WUXGA',
  logo: 'manual',
  logo_fabrica: true,
  falta: null,
  listas: 5,
  imagenes: [
    imagenDe(9000, null, 16, 512, null),
    imagenDe(9005, 'OB', null, null, null, {
      so_nombre: null, version: null, cargar_en: 9005, problema: 'No se entiende «OB». Faltan RAM, disco y sistema',
    }),
    imagenDe(9002, '1T', 16, 1024, null),
    imagenDe(9003, '1TWH', 16, 1024, 'Home'),
    imagenDe(9007, '321TWP', 32, 1024, 'Pro'),
    imagenDe(9009, '32WH', 32, 512, 'Home'),
  ],
  can_edit: true,
};
