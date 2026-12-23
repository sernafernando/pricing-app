# Impuestos: padrón propio de ARCA

Área: Administración

**Resumen ejecutivo:** Pricing puede consultar en ARCA la condición de IVA de los clientes y proveedores con movimiento, sin depender de GBP, y muestra en una lista los que no coinciden con lo guardado. Viene **apagado** hasta que alguien con permiso lo encienda, y nunca cambia una condición de IVA.

## Qué cambió

1. **Administración → Impuestos** tiene una pestaña nueva: **Padrón ARCA**.
2. Con la consulta encendida, Pricing pregunta en ARCA de madrugada, solo por clientes con ventas y proveedores con compras en los últimos 90 días, y vuelve a preguntar por cada uno a los 30 días. Los dos plazos se pueden cambiar.
3. Al abrir la ficha de un cliente con el dato vencido, también lo consulta, sin demorar la ficha.
4. Permiso nuevo: **Gestionar el padrón de ARCA**, solo administradores.

## Cómo se usa

1. Entrá a **Administración → Impuestos → Padrón ARCA**.
2. Encendé **Consultar ARCA automáticamente**. A la mañana siguiente vas a ver cuántos CUIT se consultaron.
3. En **Diferencias con ARCA** aparece cada cliente o proveedor con la condición guardada y la de ARCA. Cuando lo hayas mirado, tocá **Marcar revisada**.

## Qué no cambia

- La condición de IVA guardada no se modifica desde esta pantalla ni por la consulta de la noche.
- La corrección de clientes al entrar un pedido de Tienda Nube sigue funcionando como hasta ahora, esté encendida o no esta consulta. Solo comparte el plazo para volver a consultar (30 días, como hoy): si lo cambiás, cambia también ahí.
- Si ARCA no responde, nada se frena: queda el último dato y se reintenta.
