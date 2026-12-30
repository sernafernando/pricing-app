# Métricas ML: la tarjeta Cupones parte del total con sell out

Área: Métricas ML

**Resumen ejecutivo:** la tarjeta **Cupones** mostraba un número más bajo que el Total Gauss porque no sumaba el sell out, y parecía que los cupones se descontaban dos veces. Ahora parte del mismo total grande de la pantalla y le suma los aportes de cupón.

## Qué cambió

1. **Tarjeta Cupones**: muestra tres cifras: **Total con sell out y cupones**, su markup y **Aportes de cupón**. La diferencia con el **Total Gauss** grande son los aportes.
2. **Columnas**: **Ganancia con cupones** y **Markup con cupones** pasan a llamarse **Total c/ SO y cupones** y **Markup c/ SO y cupones**, y suman el sell out. También cambian el orden por esas columnas, las tarjetas del celular y el CSV.

## Qué no cambia

- El Total Gauss, el sell out y los aportes son los mismos. No se recalculó ninguna venta.
- El cupón que pagamos ya estaba descontado una sola vez en el Total Gauss, y sigue así.
- Las columnas guardadas en tus presets se mantienen.
