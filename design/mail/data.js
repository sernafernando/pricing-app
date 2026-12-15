// Invented demo data shared by every direction (no real mail).
window.MAILS = [
  { id: 1, in: true, unread: true, who: 'Laura Gómez', addr: 'compras@distribuidora-demo.com', subj: 'Pedido de cotización: 40 routers AX3000', ex: '¿Nos pueden pasar precio y plazo de entrega para 40 unidades del router AX3000? Necesitamos factura A.', when: '12:41', clip: true, tag: null },
  { id: 2, in: true, unread: true, who: 'Logística Demo', addr: 'facturacion@logistica-demo.com', subj: 'Factura B 0003-00012877 diciembre', ex: 'Adjuntamos la factura del servicio de retiro de diciembre.', when: '11:02', clip: true, tag: { k: 'prov', n: 'Logística Demo SRL' } },
  { id: 3, in: false, unread: false, who: 'martin.ruiz@cliente-demo.com', addr: 'martin.ruiz@cliente-demo.com', subj: 'Re: Garantía monitor 27"', ex: 'Martín, ya generamos el RMA. Podés acercarlo al depósito de lunes a viernes de 9 a 17.', when: '10:15', tag: { k: 'cli', n: 'Martín Ruiz' } },
  { id: 4, in: true, unread: true, who: 'Marketplace Demo', addr: 'noreply@marketplace-demo.com', subj: 'Tu reclamo #88213 tiene una novedad', ex: 'El comprador respondió a tu mensaje. Tenés 48 horas para contestar.', when: 'Ayer', tag: null },
  { id: 5, in: true, unread: false, who: 'Sofía Pereyra', addr: 'sofia@estudio-demo.com', subj: 'Consulta por notebooks para oficina', ex: 'Somos un estudio de 12 personas y queremos renovar equipos en enero. ¿Tienen cuenta corriente?', when: 'Ayer', tag: null },
  { id: 6, in: false, unread: false, who: 'compras@distribuidora-demo.com', addr: 'compras@distribuidora-demo.com', subj: 'Lista de precios diciembre', ex: 'Te paso la lista actualizada con los precios mayoristas de diciembre.', when: '13 dic', clip: true, tag: { k: 'cli', n: 'Distribuidora Demo SA' } },
  { id: 7, in: true, unread: false, who: 'Banco Demo', addr: 'pagos@banco-demo.com', subj: 'Transferencia recibida', ex: 'Recibiste una transferencia por $ 1.248.300,00 de Distribuidora Demo SA.', when: '12 dic', tag: null },
  { id: 8, in: true, unread: false, who: 'Gustavo Ferrari', addr: 'gferrari@tecno-demo.com', subj: 'Re: Stock de switches 24 bocas', ex: 'Perfecto, confirmamos las 6 unidades. Pasamos a retirar el jueves.', when: '11 dic', tag: { k: 'cli', n: 'Tecno Demo SRL' } },
  { id: 9, in: true, unread: false, who: 'Mayorista Demo', addr: 'ventas@mayorista-demo.com', subj: 'Nueva lista de precios enero', ex: 'Les compartimos la lista con vigencia desde el 2 de enero.', when: '10 dic', clip: true, tag: { k: 'prov', n: 'Mayorista Demo SA' } },
];
window.FOLDERS = [
  { k: 'in', label: 'Recibidos', icon: 'inbox', unread: 3, total: 96 },
  { k: 'out', label: 'Enviados', icon: 'send', total: 32 },
  { k: 'draft', label: 'Borradores', icon: 'file', total: 2 },
  { k: 'nolink', label: 'Sin vincular', icon: 'unlink', unread: 2, total: 18 },
];
window.BODY = 'Hola,\n\n¿Nos pueden pasar precio y plazo de entrega para 40 unidades del router AX3000? Necesitamos factura A y entrega en Rosario.\n\nGracias,\nLaura Gómez\nCompras · Distribuidora Demo';
