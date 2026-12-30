# Mercado: cada búsqueda gasta un pedido, no tres

Área: Reportes

**Resumen ejecutivo:** cada búsqueda nueva en Nubimetrics gastaba 3 pedidos del cupo. Ahora gasta 1, así que el mismo cupo alcanza para el triple de búsquedas.

## Qué cambió

- Antes, cada búsqueda abría una sesión con Nubimetrics (2 pedidos) y después consultaba. Ahora consulta directamente.
- Vale en **Mercado**, en la ficha del producto y en el resto de las pantallas que muestran datos de Nubimetrics.

## Qué no cambia

- Los cupos por día, por hora y por usuario quedan en los mismos números.
- Repetir una búsqueda guardada sigue sin gastar nada.
- Si Nubimetrics limita las consultas o rechaza la clave, se apaga solo igual que antes.
