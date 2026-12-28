# Ventas por fuera: un envío corregido en 1 peso toma el costo real

Área: Reportes

**Resumen ejecutivo:** si alguien había corregido en Pricing el costo de una línea de envío y puso **1 peso**, esa línea ahora descuenta **lo que ese envío costó de verdad**. Antes ese peso frenaba el costo real.

## Qué cambió

- Una corrección de 1 peso o menos cuenta igual que un 0 o un 1 escrito en el comprobante: si se conoce el costo real del envío, lo reemplaza.
- Una corrección de **más de 1 peso** es un costo de verdad y se respeta, como hasta ahora.
- Cambian el Total Gauss y el markup de esa línea, del comprobante, de los totales y de **Métricas**. Lo que se le cobró al cliente sigue igual.

## Cómo se usa

1. Abrir **Reportes → Operaciones por Fuera** y tocar un comprobante con la marca **Envío real**.
2. En la línea del envío, mirar el costo y el número de envío que aparece debajo del nombre. Si ese costo no es el correcto, corregirlo con **Costo**.
