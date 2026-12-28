# Ventas por fuera: costo real en el envío escrito a mano

Área: Reportes

**Resumen ejecutivo:** cuando el envío está cobrado en una **línea escrita a mano** con costo 0 o 1 peso, ahora se descuenta **lo que ese envío costó de verdad**. Completa la novedad del costo del envío que no se cobró.

## Qué cambió

- En **Operaciones por Fuera**, esa línea muestra el **costo real** en lugar del 0 o del 1, con el número de envío y su fecha.
- Lo que se le cobró al cliente sigue igual. Cambian el Total Gauss y el markup de la línea, del comprobante, de los totales y de **Métricas**.
- Las líneas que estaban en 0 no entraban en el Total Gauss por no tener costo. Con el costo real entran completas: lo cobrado menos lo que costó.
- Si no se encuentra el costo real, o la línea ya tiene un costo de más de 1 peso, no cambia nada.

## Cómo se usa

1. Abrir **Reportes → Operaciones por Fuera** y tocar un comprobante con la marca **Envío real**.
2. En la línea del envío, mirar el costo y el número de envío que aparece debajo del nombre.
