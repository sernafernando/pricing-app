# Sell out en las ventas por fuera

Área: Reportes

**Resumen ejecutivo:** el sell out de las ventas por fuera ahora se ve en **Métricas** (canal **Por fuera** y **Todo**) y en **Operaciones por Fuera**, en cada línea, en cada comprobante y en los totales, con **Total c/ SO** y **Markup c/ SO**. Además se corrigieron dos casos que lo calculaban mal: una nota de crédito por fuera ya no le saca sell out a ventas de Mercado Libre, y un comprobante con "combo + componente" cuenta la notebook una sola vez.

## Cómo se usa

- Entrá a **Métricas** y elegí el canal **Por fuera** o **Todo**: las columnas **Sell out**, **Total c/ SO** y **Markup c/ SO** y las tarjetas de arriba ahora incluyen las ventas por fuera.
- Entrá a **Reportes → Operaciones por Fuera**: arriba ves el sell out de lo filtrado; cada comprobante y cada línea (tocando el comprobante) muestran su **Sell out**, **Total c/ SO** y **Markup c/ SO**.
- El sell out está en pesos; si lo dio una campaña en dólares, debajo se ve la parte en dólares.
- Una línea que dice **pendiente** no tiene costo y la campaña lo necesita para calcular el sell out. Cargale el costo con **Costo** y se calcula solo.

> El tope de cada campaña es uno solo para Mercado Libre y por fuera: se descuenta en el orden de las ventas. Si las primeras ventas lo llenan, a las siguientes no les toca, sean del canal que sean.

Se necesita el permiso de ver la ganancia de ventas por fuera (ventas_fuera.ver_ganancia).
