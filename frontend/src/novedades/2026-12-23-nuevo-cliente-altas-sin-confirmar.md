# Clientes: las altas que GBP no confirmó se resuelven desde la pantalla

Área: Clientes

**Resumen ejecutivo:** en **Nuevo cliente**, un alta que quedó a medias entre GBP y Pricing ahora se ve y se resuelve desde la misma ventana, sin crear el cliente dos veces. Además, la ventana avisa si un dato es demasiado largo antes de crear nada.

## Qué cambió

1. Al buscar un documento con un alta anterior sin confirmar, la ventana lo avisa en lugar de mostrar el formulario. También aparece apenas falla el alta.
2. **Revisar en GBP** consulta GBP en el momento. Si el cliente está, se elige con **Vincular**; si GBP responde que no existe, **Liberar documento** permite darlo de alta otra vez (desde los 30 minutos del alta). Queda registrado quién lo hizo.
3. **Código postal** (20 caracteres), **Teléfono** (100), **Localidad** (255) y **Calle y número** (500) tienen un máximo: si alguno se pasa, la ventana dice cuál.

## Qué no cambia

- El alta normal: mismos pasos y mismos datos.
- La mayoría de las altas sin confirmar se sigue completando sola en unos minutos.
