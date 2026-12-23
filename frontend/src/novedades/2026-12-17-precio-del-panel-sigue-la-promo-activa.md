# El precio del panel de una publicación sigue a la promo activa

Área: Publicaciones ML

**Resumen ejecutivo:** en el panel de una publicación con una promo aplicada, el **Precio** de arriba ahora es el de esa promo, el mismo sobre el que se calcula el markup. Antes podía mostrar un precio viejo (por ejemplo 47.999 cuando la campaña ya estaba en 57.000) mientras el markup se calculaba con el precio nuevo.

## Qué cambia

- El **Precio** del encabezado y el markup salen de la misma promo, la que Mercado Libre aplica hoy. En **Resumen**, el origen del precio dice **Promo activa**.
- Cuando cambia una promo en Mercado Libre, la app vuelve a leer el precio de venta de esa publicación, así el precio guardado no queda atrasado.
- Sin promo aplicada, todo sigue igual: el precio de venta o, si no hay, el precio de la publicación.
