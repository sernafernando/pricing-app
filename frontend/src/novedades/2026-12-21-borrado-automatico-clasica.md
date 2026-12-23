# Borrado automático del precio Clásica

Área: Productos / Administración

**Resumen ejecutivo:** el precio Clásica se borra solo cuando el producto lleva N días sin stock o todas sus publicaciones de ML llevan N1 días pausadas (30 y 30 por defecto). Según la acción elegida, además se vuelve a poner el precio con el markup promedio de las últimas 10 ventas o con un markup de seguridad, y ese precio se marca con la etiqueta **Prom.** o **Seg.** al lado del precio Clásica.

## Cómo se usa

1. En **Administración → Borrado Clásica** se configuran los días sin stock (N), los días con todas las publicaciones pausadas (N1), la acción y el markup de seguridad.
2. Cada producto puede tener sus propios valores: en **Productos**, acción de la fila **Borrado automático Clásica**.
3. Las acciones son: solo borrar el precio; borrar y poner precio con el markup promedio de las últimas 10 operaciones; o borrar y poner precio con el markup de seguridad.

- Donde se muestra el precio Clásica (Productos, Tienda, Publicaciones ML, el detalle y la ficha del producto), un precio puesto por el borrado lleva la etiqueta **Prom.** (markup promedio) o **Seg.** (markup de seguridad). Al pasar el mouse se ve el markup, el precio, desde cuándo y qué condición lo disparó. Un precio normal no lleva etiqueta, y si alguien edita el precio a mano la etiqueta desaparece.
- En **Precios Clásica borrados** está cada borrado con su motivo. **Restaurar** vuelve a poner los precios anteriores, pero solo cuando el producto ya no cumple ninguna de las dos condiciones; si todavía cumple alguna, el botón aparece deshabilitado con el motivo.
