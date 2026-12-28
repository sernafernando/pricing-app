# Ventas por fuera: costo real en el envío escrito a mano

Área: Reportes

**Resumen ejecutivo:** cuando el envío está cobrado en una **línea escrita a mano** con costo 0 o 1 peso, ahora se descuenta **lo que ese envío costó de verdad**. Completa la novedad del costo del envío que no se cobró.

## Qué cambió

- En **Operaciones por Fuera**, esa línea muestra el **costo real** en lugar del 0 o del 1, con el número de envío y su fecha.
- Los ítems **Gastos de Envío** y **Envío tienda nube** que estaban **sin costo** hacen lo mismo: toman el costo real del envío que tiene el mismo número de pedido.
- Si un pedido tiene dos facturas que cobran el envío, el costo se cuenta **una sola vez**, repartido entre las dos.
- Lo que se le cobró al cliente sigue igual. Cambian el Total Gauss y el markup de la línea, del comprobante, de los totales y de **Métricas**.
- Las líneas que estaban en 0 no entraban en el Total Gauss por no tener costo. Con el costo real entran completas: lo cobrado menos lo que costó.
- Si no se encuentra el costo real, o la línea ya tiene su costo, no cambia nada. Las ventas de Tienda Nube que ya tenían el costo del envío quedan iguales.

## Cómo se usa

1. Abrir **Reportes → Operaciones por Fuera** y tocar un comprobante con la marca **Envío real**.
2. En la línea del envío, mirar el costo y el número de envío que aparece debajo del nombre.
