/**
 * Screens switched off for everyone, whatever their permissions, with their code kept. Every place that lists or opens
 * a screen asks here: the menu (sidebar, its search, the landing), the screen catalog, App.jsx and the help manual.
 */
import { TURBO_ROUTING_VISIBLE } from './turboRoutingSwitch';

const OCULTAS = TURBO_ROUTING_VISIBLE ? [] : [{ path: '/turbo-routing', ayuda: 'turbo.md' }];

export const RUTAS_OCULTAS = OCULTAS.map((pantalla) => pantalla.path);

export const estaOculta = (path) => RUTAS_OCULTAS.includes(path);

/**
 * Help of the screens in trial. Ayuda and Novedades are read by everyone, and who can't open these screens must not see
 * anything of them. Opening a screen to its users takes it out of here and publishes its novedad.
 */
const AYUDA_EN_PRUEBAS = ['compras-nuevas.md'];

/** Whether a help file (`turbo.md`, or a path ending in it) is the section of a hidden screen, or of one in trial. */
export const ayudaOculta = (archivo) =>
  [...OCULTAS.map((pantalla) => pantalla.ayuda), ...AYUDA_EN_PRUEBAS].includes(archivo.split('/').pop());
