# Mi Portafolio · Plan de análisis y validación

**Objetivo.** Para cada posición abierta, estimar si mantenerla, reducirla o cerrarla mejora el resultado esperado de la cartera después de costos, dentro del riesgo elegido. Mostrar un motivo verificable cuando la evidencia sea insuficiente.

**Punto de partida.** El analizador solicita un año de histórico por símbolo y contempla cotizaciones obsoletas e histórico insuficiente. El módulo espectral existente trabaja con log-retornos, ventana Hann de 64 observaciones y hasta tres componentes. Reutilizarlo como candidato experimental. La potencia espectral por sí sola no indica dirección.

| Fase | Trabajo | Criterio de salida |
|---|---|---|
| 1. Reconstruir la cartera | Conciliar cantidades, operaciones, costo de adquisición, efectivo, dividendos, splits, comisiones y tipo de cambio a la fecha de valoración. Identificar qué campos faltan. | Para cada posición, reproducir el valor y el resultado del estado de cuenta dentro del redondeo de la moneda, o mostrar la diferencia y su causa. |
| 2. Medir exposición | Calcular peso por activo, concentración, correlaciones, volatilidad y caída máxima. Estimar la pérdida media en el peor 5 % de escenarios históricos con muestra suficiente. Separar los ETF apalancados en el reporte. | Los pesos, incluido efectivo, suman 100 % salvo redondeo. Cada cifra incluye moneda, periodo, fecha y tamaño de muestra. |
| 3. Comparar decisiones | Para cada posición, simular mantener, vender la mitad o cerrar. Usar los mismos precios iniciales, horizontes de 5 y 20 sesiones, regla de efectivo y costos en todas las alternativas. Mantener es la referencia. | Reportar diferencia neta en pesos frente a mantener, intervalo de incertidumbre y cambio en la pérdida de la cartera en escenarios adversos. |
| 4. Evaluar Fourier | Comparar el modelo base de tendencia y volatilidad con el mismo modelo más uno a tres pares seno/coseno. Elegir frecuencias únicamente en entrenamiento. Medir persistencia del periodo y fase en ventanas sucesivas. | Registrar cuántos ciclos completos se observaron. Descartar componentes con menos de tres ciclos en la ventana o cuya ventaja desaparezca fuera de muestra. |
| 5. Validar en el tiempo | Entrenar con el pasado, evaluar el bloque siguiente y avanzar. Separar ventanas para evitar que el resultado futuro de una señal de entrenamiento invada la prueba. Reservar un tramo final intacto; fijar versiones y costos antes de abrirlo. | Comparar contra mantener y contra el modelo sin Fourier bajo los mismos costos. Calcular intervalos del 95 % por bloques de fechas comunes a toda la cartera para conservar dependencia temporal y entre activos. |
| 6. Probar en simulación | Registrar la sugerencia al emitirla, la alternativa de referencia, el riesgo estimado y el resultado al vencimiento. Usar apertura de la siguiente sesión para simular ejecución de señales de cierre. | Activar Fourier en sugerencias solo si el límite inferior del intervalo de mejora neta supera cero, respeta el presupuesto de riesgo y conserva la mejora en simulación prospectiva. Si la evidencia es inconclusa, mostrarlo. |

## Matemáticas que debe poder auditar el usuario

Para posiciones en USD, el valor en MXN es cantidad por precio en USD por tipo de cambio MXN/USD. El peso es ese valor dividido entre el patrimonio total en MXN. Para riesgo diario usar rendimientos en la misma moneda y fechas alineadas. Con pesos actuales y matriz de covarianza diaria, la volatilidad estimada de la cartera es la raíz de la forma cuadrática de pesos y covarianza.

En cada escenario calcular el patrimonio final de cada alternativa, incluido el efectivo de ventas, y restar el patrimonio final de mantener. Descontar comisiones, diferencial y deslizamiento una sola vez. La decisión se evalúa sobre esa diferencia y el riesgo de la cartera completa. El porcentaje perdido desde la compra se muestra como contexto.

## Qué verá el usuario

Ejemplo ilustrativo: **ESPERAR · Evidencia insuficiente para cambiar la posición.** Debajo, mostrar peso en cartera, horizonte, diferencia estimada en MXN frente a mantener, intervalo, casos comparables y fecha del precio. Mostrar Fourier como «Patrón inestable», «En evaluación» o «Validado para este horizonte», según la evidencia registrada.

## Orden de entrega

### Controles de aceptación antes de emitir sugerencias

1. **Precio de ejecución en pesos.** Para una venta simulada a la apertura, usar un USD/MXN observable a esa hora, documentar el diferencial y mantener explícita la moneda del efectivo obtenido. La simulación aproxima la ejecución en MXN con el último cierre cambiario anterior, con antigüedad máxima de cuatro días calendario. Probar una sesión en la que el dólar cambie entre apertura y cierre. Cambiar el cierre posterior debe dejar intacto el efectivo obtenido a la apertura.
2. **Patrimonio y exposición.** Mientras falten efectivo y movimientos conciliados, presentar los pesos como porcentaje de las posiciones registradas. Reconstruir la trayectoria histórica de la cuenta con sus operaciones. Identificar por separado la simulación con pesos actuales y rebalanceo diario.
3. **Cantidad de evidencia.** Contar orígenes de pronóstico y ventanas de evaluación sin solapamiento para cada horizonte. Sesenta pronósticos diarios a veinte sesiones comparten gran parte de sus retornos. Fijar antes de evaluar la precisión mínima exigida para el intervalo y comprobar sensibilidad a la longitud de bloque. Documentar todos los activos, plazos y configuraciones comparados para controlar la selección del mejor resultado por azar.
4. **Prueba final reproducible.** Versionar parámetros, fechas, activos, referencia, costos y presupuesto de riesgo antes de abrir el tramo reservado. Luego registrar cada sugerencia prospectiva con fecha de emisión y resultado al vencimiento. La aprobación exige repetir la ventaja neta frente a mantener y frente al modelo base, con riesgo dentro del límite autorizado. Un resultado inconcluso mantiene Fourier en investigación.

Primera entrega: conciliación, pesos y riesgo con datos reales del portafolio. Segunda: simulación comparable de las tres alternativas. Tercera: prueba histórica y prospectiva de Fourier. Las ventanas, fracción de reducción y umbrales anteriores son propuestas iniciales que deben quedar fijadas antes de evaluar el tramo final. Registrar por separado el límite de riesgo por posición y el de toda la cartera.

## Estado de implementación

El apartado **Riesgo de cartera y escenarios** consulta `/api/portfolio/analyze`. El reporte valora las posiciones registradas en MXN, con el tipo de cambio disponible a la fecha de cada cotización USD. El cálculo de riesgo usa pesos actuales sobre el historial ajustado común, por lo que representa una simulación histórica y requiere datos de todos los activos. El costo de venta de referencia es de 25 puntos base por operación simulada.

La comparación de Fourier usa 64 rendimientos previos, como máximo tres armónicos y un periodo de evaluación cronológico posterior. Los resultados publicados son exploratorios. El cierre de las fases de conciliación y validación requiere el estado de cuenta, un tramo de evaluación previamente reservado y el registro prospectivo de emisión y vencimiento. El sistema conserva la validación de Fourier desactivada para sugerencias. El presupuesto de riesgo real de la cartera todavía carece de configuración.
