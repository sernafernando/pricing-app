# Clientes: teléfonos, emails y vendedor cargados en Pricing

Área: Métricas

## Resumen ejecutivo

En la ficha de un cliente (**Métricas**, canal **Por fuera**, vista **Clientes**) ahora se pueden agregar los datos de contacto que GBP no tiene y asignar el vendedor cuando en GBP figura uno genérico.

- **Teléfonos y emails**: se ven todos, primero los de GBP y después los de Pricing, cada uno con su origen (**GBP**, **Manual** o **WhatsApp**). Si son distintos se muestran los dos.
- **Agregar o quitar** un teléfono o email desde la ficha, con el permiso **Agregar teléfonos y emails de clientes**. Se guarda en Pricing, nunca en GBP.
- **Vendedor del cliente**: si en GBP figura **Vendedor ML**, **Vendedor Web**, **VENDEDOR TN** o ninguno, con el permiso **Asignar vendedor a clientes** se elige el vendedor en la ficha. El vendedor real de GBP no se pisa.
- Nueva columna **Vendedor del cliente** en **Columnas**. **Teléfono** y **Email** muestran el principal y cuántos más hay.
- Cada cambio queda auditado: quién, cuándo, valor anterior y nuevo.

## Cómo se usa

1. Abrir **Métricas**, canal **Por fuera**, vista **Clientes**, y tocar un cliente.
2. En la ficha, debajo de los datos, elegir **Teléfono** o **Email**, escribir el dato y tocar **Agregar**. La **X** quita uno cargado en Pricing.
3. Si el cliente tiene un vendedor genérico en GBP, elegir el vendedor en **Vendedor del cliente**.
