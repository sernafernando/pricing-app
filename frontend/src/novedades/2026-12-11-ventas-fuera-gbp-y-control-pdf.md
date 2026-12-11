# Ventas por fuera: cada factura cuenta una sola vez

Área: Métricas

**Resumen ejecutivo:** cuando se activa la carga desde GBP, las ventas por fuera desde el 1 de octubre pasan a salir de GBP, de una sola vez, y cada factura cuenta una sola vez aunque el PDF la haya traído con otra empresa. Hasta ese momento las métricas se ven como hoy. El PDF queda como control: cada carga muestra qué falta, qué sobra y qué difiere contra GBP.

## Qué cambia

- Una factura se identifica por tipo, letra, punto de venta y número. La misma factura subida con dos empresas distintas ya no se suma dos veces.
- Al activarse la carga desde GBP, las métricas, la lista de operaciones, el sell in, el sell out y los offsets toman de GBP las ventas desde el 1/10/2026. Las anteriores siguen saliendo de los PDF. Si se vuelve atrás, las métricas vuelven a los PDF al instante.
- El vendedor se ve con su nombre de GBP: el mismo vendedor no aparece dos veces con nombres cortados distintos.
- Una factura de las series de Mercado Libre que Mercado Libre no cuenta ahora se cuenta como venta por fuera. Ningún comprobante cuenta en dos canales.
- Los costos cargados a mano en el PDF pasan a la línea de GBP del mismo producto.

## Cómo se usa

- Al subir un PDF, el resultado muestra el **Control GBP de la carga**: los comprobantes que faltan, los que sobran (con el motivo) y los que difieren.
- Si el PDF dice otra empresa que la que ya tienen sus facturas, aparece "Este PDF dice … pero sus facturas ya son de …" y elegís con qué empresa se guarda.
