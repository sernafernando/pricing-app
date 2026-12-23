# WhatsApp: crear el cliente desde el chat, con los datos ya puestos

Área: WhatsApp

**Resumen ejecutivo:** en un chat sin cliente, **Crear cliente** abre la ventana de alta con los datos del chat ya cargados. Al crearlo queda en Pricing, GBP y Odoo, y **el chat se vincula solo**. Reemplaza al botón **Nuevo cliente** de ese panel.

## Qué cambió

- La ventana trae el teléfono, el nombre de WhatsApp y el vendedor del chat (si podés elegir vendedor).
- Si el cliente escribió su CUIT, su DNI o su email en el chat, aparecen para usarlos con un clic. Nunca se cargan solos.
- Si ese teléfono ya es de un cliente, la ventana lo muestra para vincular el chat a ese cliente en lugar de crear otro.
- Con CUIT o CUIL también se buscan el nombre y la dirección en ARCA. El nombre de ARCA reemplaza al de WhatsApp, salvo que lo hayas cambiado a mano. La condición fiscal la elegís vos.
- Se crea un cliente por vez para cada número: si otra persona ya lo está creando, el panel muestra quién y en qué estado, y no deja crear otro.
- Si GBP tarda en confirmar el alta, el chat se vincula solo cuando se confirma, aunque hayas cerrado la página.

## Cómo se usa

1. Abrir **CRM → WhatsApp** y elegir un chat sin cliente.
2. En el panel del cliente, tocar **Crear cliente**.
3. Poner el documento, o tocar el que el cliente escribió en el chat, y tocar **Buscar**.
4. Revisar los datos y tocar **Crear cliente**. El panel ya muestra el cliente.

> Hacen falta el permiso para crear clientes y el permiso para vincular chats. Sin ellos, el botón no aparece.
