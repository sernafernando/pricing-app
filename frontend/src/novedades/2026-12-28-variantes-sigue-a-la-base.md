# ABM de productos: elegir qué variantes siguen a su base

Área: Productos

**Resumen ejecutivo:** la pestaña **Variantes** de una notebook base tiene ahora una tilde **Sigue a la base** por variante, y una para toda la familia. Antes de confirmar se ve qué datos cambian y cuáles se pierden, y el último cambio se puede deshacer.

## Cómo se usa

1. En **ABM de productos**, abrir una notebook base y entrar en **Variantes**.
2. Tildar **Sigue a la base** en las que correspondan, o en el título de la columna para toda la familia.
3. Revisar **Qué va a cambiar** y tocar **Confirmar**.

## Para tener en cuenta

- Nada se guarda antes de confirmar, y se cambian todas las tildadas juntas o ninguna.
- Al destildar, la variante conserva los datos que tiene y se edita sola.
- Si el final del código no se entiende, la tilde queda bloqueada y dice qué datos perdería: primero hay que cargarlos a mano.
- El **Historial**, debajo de la tabla, dice quién cambió qué y cuándo, y permite **Deshacer** el último cambio.
- Requiere el permiso de editar specs. Reemplaza el texto «Todavía no sigue a la base».
