# Pistoleado: avisa cuando la venta de Mercado Libre está cancelada

Área: Preparación

**Resumen ejecutivo:** al pistolear la salida de un paquete, la app avisa si la venta de Mercado Libre ya se canceló, y no lo da por despachado. Hasta ahora ese aviso salía solo con las ventas por fuera anuladas.

## Qué cambió

- En **Pistoleado**, si la venta o el envío están cancelados en Mercado Libre, aparece en rojo **Venta cancelada en Mercado Libre: el paquete no se despacha. Separalo**, con el número de envío. No se guarda nada.
- Esos paquetes ya no cuentan como pendientes de pistolear, así la mensajería puede llegar al 100 %.
- Si el paquete tiene varias ventas y se canceló una sola, se pistolea como siempre.
- Lo que ya estaba pistoleado no cambia.

## Cómo se usa

1. Entrá a **Preparación → Pistoleado** y pistoleá como siempre.
2. Si aparece el aviso, separá el paquete: no se lo des a la mensajería.
