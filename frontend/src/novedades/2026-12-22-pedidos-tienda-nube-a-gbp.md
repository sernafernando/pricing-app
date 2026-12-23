# Vinculaciones TN: Pricing puede crear los pedidos de Tienda Nube en GBP

Área: Tienda Nube

**Resumen ejecutivo:** la pestaña **Pedidos** de **Vinculaciones TN** tiene un interruptor, **apagado** hasta que alguien con permiso lo encienda, para que Pricing cree en GBP los pedidos de Tienda Nube sin repetir ninguno. Trae además la comparación de todos los pedidos desde el 1 de octubre contra lo que hizo GBP.

## Qué cambió

1. **Envío a GBP**, arriba de la lista de pedidos: el interruptor, la opción de mandar solo algunos pedidos (por id) y desde qué fecha, el estado de cada envío y el historial de cambios con quién lo hizo.
2. Antes de mandar un pedido, Pricing busca en GBP si ya existe (lo haya creado el módulo de GBP o Pricing): nunca crea el mismo pedido dos veces.
3. Un comprador sin cliente se da de alta solo, con el vendedor del canal Tienda Nube: con DNI, como consumidor final; con CUIT, con la razón social, el domicilio fiscal y la condición de IVA que informa ARCA.
4. **Comparación del backlog**: todos los pedidos desde el 1/10, antes y desde el 30/11, con las diferencias explicadas y las sin explicar.
5. En **Admin → Usuarios GBP** se carga el usuario de GBP del **Canal Tienda Nube**.
6. Permiso nuevo: **Enviar pedidos de Tienda Nube a GBP**, solo administradores.

## Qué no cambia

- Con el interruptor apagado, Pricing no escribe nada en GBP: la lista sigue siendo la sombra de siempre.
- Pricing nunca cancela pedidos en GBP.
- Pricing solo cambia el estado de los pedidos que creó, y nunca lo hace retroceder: si alguien ya lo movió o lo borró en GBP, lo deja como está.
- Si ARCA no conoce el CUIT o no informa su condición de IVA, el pedido espera a que alguien cargue el cliente.
