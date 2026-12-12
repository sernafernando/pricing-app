# Tareas

Área: Organización
Ruta: Organización → Tareas
Permiso: Pedile a un administrador acceso a Calendario y tareas de Odoo.

## Para qué sirve

Muestra las tareas de los proyectos de Odoo como un tablero: cada columna es una etapa del proyecto (por ejemplo "Por hacer", "En curso", "Hecho") y cada tarjeta es una tarea. Desde acá creás tareas, las editás y las pasás de una etapa a otra arrastrándolas, sin entrar a Odoo.

Todo se hace en Odoo con tu propio usuario: ves los proyectos y tareas que Odoo te deja ver, y lo que cambiás queda hecho por vos en Odoo.

## Cómo se usa

### Tablero

1. Entrá a **Organización → Tareas**. Se abre el primer proyecto; para ver otro, elegilo en **Proyecto**. Al lado del nombre aparece cuántas tareas abiertas tenés en ese proyecto.
2. Cada tarjeta muestra el nombre, la estrella si es **prioritaria**, el vencimiento (en rojo, "Venció", si ya pasó), los asignados, el estado y las etiquetas.
3. Para mover una tarea, **arrastrá la tarjeta** a otra columna, o arriba o abajo dentro de la misma columna para cambiar su orden. El cambio se ve enseguida y se guarda en Odoo; si Odoo no lo acepta, la tarjeta vuelve a su lugar y aparece el motivo.
4. Con el teclado: pasá a la tarjeta con Tab, apretá **Espacio** para tomarla, movela con las flechas y soltala con **Espacio**.
5. Las columnas plegadas en Odoo (por ejemplo "Hecho") aparecen cerradas: apretá **Ver tareas** para cargarlas.

### Crear y editar

1. **Nueva tarea** crea la tarea en el proyecto elegido, en la primera columna. El **+** de una columna la crea directamente en esa columna.
2. Completá el **Nombre** (obligatorio) y, si querés, los **Asignados**, **Vence**, **Prioritaria**, **Descripción**, el **Cliente (cust_id)** y una **Referencia** (por ejemplo, un número de pedido).
3. Para editar, hacé clic en la tarjeta. Se guarda solo lo que cambiaste. Si llegás desde un enlace a una tarea, se abre su proyecto con la tarea ya abierta.
4. En **Asignados** aparecen las personas de Pricing que tienen usuario en Odoo. Si la tarea tiene asignada a alguien de Odoo sin usuario en Pricing, se muestra aparte; si cambiás los asignados, esa persona deja de estar asignada.

### Mis tareas

Apretá **Mis tareas** para ver todas tus tareas abiertas de todos los proyectos, ordenadas por vencimiento. Las vencidas dicen **Vencida**. Hacé clic en el nombre para editarla.

## Si algo no anda

- **"Odoo no responde"**: Odoo está caído o lento; probá en un rato.
- **Un mensaje de permiso**: Odoo no te deja hacer eso en ese proyecto (por ejemplo, mover tareas de un proyecto donde solo podés ver). Pedíselo a quien administra Odoo.
- **"No hay proyectos activos en Odoo"**: no hay proyectos que puedas ver; pedí que te agreguen a uno.
