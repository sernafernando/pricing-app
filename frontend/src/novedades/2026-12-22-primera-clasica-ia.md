# La IA puede cargar el primer precio Clásica, con aprobación en Pricing

Área: Gestión

## Resumen ejecutivo

Los productos que tienen costo pero todavía no tienen precio Clásica ahora se pueden cargar desde la IA. La IA calcula la Clásica desde el costo con el markup que le pidas y muestra también el Sugerido de Tienda que va a quedar. El plan no se aplica hasta que un administrador lo apruebe en **Acciones IA → Por aprobar**, y esta vía nunca pisa una Clásica que ya exista.

## Qué cambia

- Herramienta nueva de la IA: **Primera carga de Clásica**. Solo toma productos con costo y sin Clásica; los demás quedan afuera con el motivo.
- Por producto, el plan muestra el costo, la Clásica propuesta, el markup y el Sugerido que resulta.
- Sección nueva **Por aprobar** en **Gestión → Acciones IA**, visible solo para quien puede aprobar (permiso **mcp.aprobar_primera_clasica**, lo tienen los administradores). La aprobación es siempre un click en Pricing: la IA nunca aprueba.
- El plan vale 24 horas. Cada producto cargado queda en Acciones IA y en el historial de precios.

## Cómo se usa

1. Pedile a la IA la primera carga con su markup y límites, por ejemplo: *"cargá la Clásica de estos SKU al 30% de markup, máximo 20 productos, markup mínimo 15%"*.
2. Revisá el plan que te muestra la IA.
3. Un administrador (puede ser quien lo pidió) entra a **Gestión → Acciones IA → Por aprobar**, revisa cada producto y toca **Aprobar**.
4. Pedile a la IA que aplique el plan.

> El paso a paso está en **Ayuda → Acciones IA**.
