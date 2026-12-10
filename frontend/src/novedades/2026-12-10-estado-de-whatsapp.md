# Estado de WhatsApp

Área: Operaciones

## Resumen ejecutivo

Nueva pantalla **Operaciones → Estado de WhatsApp**, para quien configura WhatsApp. Muestra cada línea con:

- si está activa y de qué vendedor es;
- si WAHA la tiene conectada;
- si llegaron avisos del webhook en la última media hora y cada cuánto la revisa Pricing (cada 30 minutos con el webhook andando, cada 5 sin él);
- la última revisión y el último mensaje guardado.

Sirve para confirmar que el webhook de WAHA quedó bien configurado. Solo lee: no cambia nada en WhatsApp.

## Cómo se usa

1. Abrir **Operaciones → Estado de WhatsApp**.
2. Buscar la línea: **Webhook: lee cada 30 min** quiere decir que el webhook anda; **Sin webhook: lee cada 5 min**, que no llegó ningún aviso en la última media hora.
3. **Actualizar** vuelve a leer el estado.
