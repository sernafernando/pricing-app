# Proveedores: condición ante IVA desde ARCA

Área: Administración

**Resumen ejecutivo:** el botón **Consultar AFIP** de un proveedor ahora trae la condición ante IVA desde la Constancia de Inscripción de ARCA. La condición que ya estaba guardada no se reemplaza: si ARCA informa otra, la pantalla avisa la diferencia.

## Cómo se usa

1. Entrá a **Administración → Proveedores** y abrí un proveedor con CUIT.
2. En **Datos Fiscales (AFIP)** tocá **Consultar AFIP** (requiere el permiso Consultar AFIP).
3. Si el proveedor no tenía condición IVA, queda la que informa ARCA.

- Si ya tenía una y ARCA informa otra, aparece el aviso "ARCA informa …; se mantiene la condición guardada (…)".
- Si ARCA no permite saber la condición (la constancia no informa IVA ni monotributo, tiene errores, la clave está inactiva o el servicio no responde), se muestra el motivo. Nunca se asume Consumidor Final.
