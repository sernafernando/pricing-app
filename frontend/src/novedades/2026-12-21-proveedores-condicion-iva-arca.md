# Proveedores: condición ante IVA desde ARCA

Área: Administración

**Resumen ejecutivo:** el botón **Consultar AFIP** de un proveedor ahora trae la condición ante IVA desde la Constancia de Inscripción de ARCA. La condición que ya estaba guardada no se reemplaza: si ARCA informa otra, la pantalla avisa la diferencia.

## Cómo se usa

1. Entrá a **Administración → Proveedores** y abrí un proveedor con CUIT.
2. En **Datos Fiscales (AFIP)** tocá **Consultar AFIP** (requiere el permiso Consultar AFIP).
3. Si el proveedor no tenía condición IVA, queda la que informa ARCA.

- Si ya tenía una y ARCA informa otra, aparece el aviso "ARCA informa …; se mantiene la condición guardada (…)".
- Si ARCA no permite saber la condición (la constancia tiene errores, la clave no está activa o el servicio no responde), se muestra el motivo. Si ARCA responde con la clave activa y sin ningún impuesto ni monotributo, la condición es "Consumidor Final (ARCA: sin impuestos activos)".
