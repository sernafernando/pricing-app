# Pisar el costo SI desde el ABM de productos

Área: Productos, Costo SI

## Resumen ejecutivo

En la ficha del **ABM de productos** ahora se ve el **Costo** de GBP (solo lectura) y el **Costo SI**, y quien tiene el permiso puede **pisar el costo SI** desde un día, sin modificar GBP. Se elige si después se sigue actualizando solo o queda fijo, y qué sell in y sell out aplican a ese producto: por forma de carga o tipo, y también línea por línea o campaña por campaña. Cada override queda en un historial con quién, cuándo y por qué, y se puede quitar.

## Cómo se usa

1. Entrá a **Productos → ABM de productos** y abrí un producto.
2. En **Precio, stock y canales**, al lado del **Costo SI**, una etiqueta muestra el override que rige (por ejemplo «Override desde 01/11 · fijo · Gabe»).
3. Tocá **Pisar costo SI**, cargá el **Valor** y el día **Desde** (puede ser hacia atrás, pero no antes del arranque del costo SI del producto).
4. Dejá tildado **Se actualiza solo** para que los cambios manuales de GBP, las compras y los sell in sigan moviendo el costo; destildalo para dejarlo **fijo hasta la próxima modificación**.
5. En **Sell in que aplican** y **Sell out que aplican**, destildá lo que no tiene que aplicar a este producto. Escribí el **Motivo** y tocá **Guardar**.

## A tener en cuenta

- El costo de lista de GBP no se toca nunca.
- El costo SI se recalcula en unos minutos, y las ventas de Mercado Libre desde ese día se vuelven a congelar con el costo nuevo (con copia de respaldo).
- **Quitar** un override pide un motivo y es como si nunca hubiera existido: el costo SI se recalcula sin él.
- Hace falta el permiso **costo_si.override**, que de entrada tienen solo los administradores.
