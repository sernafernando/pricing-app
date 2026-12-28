# El borrado de Clásica cuenta los cambios de precio por promoción

Área: Productos / Administración

**Resumen ejecutivo:** el borrado automático por días sin variación ahora también cuenta los cambios de precio que hizo una promoción de Mercado Libre. Antes podía borrar un precio que una promo había movido hacía pocos días.

## Cómo funciona

- Se toma la fecha más reciente entre el historial de precios del producto y el último cambio de precio de su publicación Clásica activa más barata.
- Cuenta el precio que paga el comprador, lo haya movido una persona o una promoción: al entrar, al cambiar o al terminar.
- Estar en una promoción sin que el precio se mueva no renueva los días.
- Las otras dos condiciones (días sin stock y días con todo pausado) y la configuración no cambian.
- Los precios que ya se borraron no vuelven solos: se restauran desde **Administración → Borrado Clásica**.
