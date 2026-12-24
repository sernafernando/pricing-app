# Venta por fuera: facturas que necesitan una revisión

Área: CRM

**Resumen ejecutivo:** una factura que quedó sin respuesta ahora se puede **resolver desde Pricing**, y si una **rechazada o cerrada** termina emitida, **se ve y se avisa**. Sigue **en prueba**, sin validez fiscal.

## Qué cambió

- Cuando una factura dice **La revisa un administrador**, quien administra Odoo tiene dos botones: **Preguntar de nuevo** y **Cerrar sin factura** (o **Cerrar sin nota de crédito**).
- **Cerrar sin factura** pide una nota y deja facturar la venta otra vez. Antes de cerrar, Pricing le pregunta a Odoo: si ya estaba emitida, la muestra como **Emitida**.
- Si una factura rechazada o cerrada aparece emitida, cambia sola a **Emitida**, queda en el historial y llega un **aviso a la campana**.
- Una venta que ya tiene su factura emitida no se puede corregir aunque figure como borrador.
- La marca **PRUEBA** sigue a cada comprobante: una factura de prueba la conserva siempre.

## Cómo se usa

1. Abrir **CRM → Venta por fuera** y elegir la venta.
2. En la caja **Factura**, si dice **La revisa un administrador**, tocar **Preguntar de nuevo**.
3. Si ya se comprobó en ARCA que no se emitió, tocar **Cerrar sin factura** y escribir qué se encontró.
