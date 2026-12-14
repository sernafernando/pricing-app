// Tabs of /pedidos-preparacion for the PIN catalog. Its own module because the page is lazy-loaded: Config
// Operaciones imports this file so "Tabs con PIN" lists them even if Preparación was never opened.
import { registrarPagina } from './tabRegistry';

registrarPagina({
  pagePath: '/pedidos-preparacion',
  pageLabel: 'Preparación',
  tabs: [
    { tabKey: 'preparacion', label: 'Preparación' },
    { tabKey: 'export', label: 'Pedidos Pendientes' },
    { tabKey: 'codigos-postales', label: 'Códigos Postales' },
    { tabKey: 'envios-flex', label: 'Envíos Flex' },
    { tabKey: 'checkeo-colecta', label: 'Checkeo Colecta' },
    { tabKey: 'pistoleado', label: 'Pistoleado' },
    { tabKey: 'etiquetas-ml', label: 'Etiquetas ML' },
  ],
});
