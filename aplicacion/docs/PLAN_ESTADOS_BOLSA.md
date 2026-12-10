# Plan de estados visibles en /bolsa

**Estado del documento:** implementación local verificada. **Fecha:** 19 de noviembre de 2026.

## 1. Objetivo y alcance

Cada apartado debe mostrar qué observó BOLSA, a qué fecha corresponde y, cuando falta información, qué dato o evento permitirá avanzar. El cambio abarca el servicio, el escaneo, las predicciones, el aprendizaje, la calidad de datos, la validación y las experiencias reportadas.

**Ejemplo de lectura.** En el escaneo del 19 de noviembre, TEM figuró cuarta por volatilidad y su señal fue **ESPERAR**. La tarjeta debe permitir leer ambas cosas aunque el resultado futuro de la señal siga en observación.

## 2. Fuentes y reglas

| Apartado | Fuente que debe mandar | Regla de presentación |
|---|---|---|
| Servicio | Respuesta de la API y heartbeat del trabajador | Fechar el último intento y el último éxito por separado. Mostrar el estado del trabajador solo cuando exista evidencia propia. |
| Escaneo y señales | Fecha del escaneo, ranking y decisión del sistema | Mostrar la fecha del resultado guardado y la señal emitida. Si se pierde conexión, identificar el resultado como guardado. |
| Historial y aprendizaje | Estadísticas e historial de predicciones | Distinguir carga, error, cero confirmado, observación, resultado verificado e irrecuperable. Mostrar la fecha objetivo solo si se puede determinar con el calendario bursátil. |
| Calidad | Muestra observada, señales elegibles, frescura y calidad | Distinguir muestra vacía, ausencia de elegibles y observaciones usadas que incumplen calidad o frescura. Identificar el denominador de cada conteo. |
| Validación | Respuesta de madurez, requisitos y siguiente paso | Mostrar avance por requisito y motivo del bloqueo. La decisión de producción proviene del servidor. |
| Experiencias reportadas | Símbolo, fechas y precios aportados por el usuario | Indicar los campos concretos que faltan y mantener identificada la procedencia del reporte. |

Los umbrales actuales en `tools/NOTIFICADOR_BOT/maturity_status.py` son 90 % de calidad, 60 sesiones prospectivas, 300 señales elegibles y 75 señales ejecutables positivas. La interfaz debe leer los requisitos del servidor. Los controles de simulación y revisión final también forman parte de la aprobación.

## 3. Secuencia de implementación

1. **Inventariar y corregir los datos.** Seguir cada estado desde la API hasta su componente en `tools/NOTIFICADOR_BOT/app.js` e `index.html`. Identificar dónde un campo ausente se convierte en cero. Si una causa o fecha falta en la respuesta, exponerla desde el servidor cuando pueda determinarse.
2. **Actualizar el tablero.** Empezar por conexión, escaneo y señal. Después aplicar los estados al historial, las tarjetas de validación y las experiencias. Conservar el último resultado válido y su fecha al fallar una actualización.
3. **Validar el recorrido completo.** Preparar respuestas de prueba para los casos siguientes. Comparar los campos recibidos con lo visible en tarjetas, tablas y detalle. Repetir las comprobaciones de lectura contra el servidor local activo.

## 4. Matriz de aceptación

| ID | Condición de prueba | Resultado exigido |
|---|---|---|
| A01 | Primera carga sin respuesta | Cada panel que consulta datos indica carga. Cero contadores o aprobaciones inventados. |
| A02 | Consulta correcta con cero registros y luego respuesta sin contador | Solo la primera muestra «0 registradas». La segunda identifica el dato ausente. |
| A03 | Una consulta exitosa seguida de un fallo y una recuperación | Durante el fallo sigue visible el último resultado con su fecha original. Al recuperarse se actualiza el estado de conexión. |
| A04 | TEM en alta volatilidad con señal ESPERAR | Tarjeta, tabla y detalle coinciden con la señal del escaneo. El puesto del ranking se identifica como volatilidad. |
| A05 | Predicción abierta antes de un fin de semana o festivo | Se muestra el horizonte. Si hay fecha objetivo, coincide con la sesión bursátil correspondiente. |
| A06 | Horizonte cumplido y falta un precio necesario | Se identifica el precio faltante cuando la fuente lo especifica. El registro conserva su condición de no evaluado. |
| A07 | Resultado verificado o irrecuperable | Cada caso muestra su estado registrado. Los totales del tablero coinciden con la fuente para el mismo filtro. |
| A08 | Muestra vacía, muestra sin elegibles, dato vencido y muestra apta | Las cuatro entradas producen mensajes acordes con su causa y conteos reproducibles. |
| A09 | 59 de 60 sesiones y luego 60 de 60 con otro requisito abierto | Primero indica que falta una sesión. Después identifica el siguiente requisito según el servidor. |
| A10 | Simulación aprobada y revisión final abierta | Se identifica la revisión que falta. Producción solo figura aprobada si el servidor la aprueba. |
| A11 | Reporte personal con símbolo ambiguo o sin fechas y precios | Se identifican los campos faltantes. El reporte conserva su origen y no incrementa las verificaciones automáticas. |

## 5. Parámetros de éxito y evidencia de cierre

- **Cobertura funcional:** 11 de 11 escenarios aprobados, incluidas todas las variantes de cada fila.
- **Claridad:** cero apariciones de «Pendiente» como único diagnóstico en los apartados revisados, incluidos los estados de error.
- **Integridad:** cero discrepancias de señal, conteos, fechas o aprobación entre la fuente y la interfaz en los casos de prueba.
- **Comprobación operativa:** registrar la versión probada, fecha y hora, resultado por ID y evidencia de la respuesta de la API y de la vista correspondiente. Usar la CLI de diagnóstico descrita en `docs/DIAGNOSTICO_LLM.md` como apoyo y verificar también la página `/bolsa`.

La implementación se considera aceptada cuando se documenten los resultados de la matriz y una comprobación del tablero en el servidor activo. Las condiciones excepcionales pueden reproducirse con datos de prueba identificados como tales.

## 6. Registro de verificación

El 19 de noviembre de 2026, alrededor de las 13:05 (CDMX), se comprobó el visor 4.4.3 en el servidor local. La pantalla mostró la fecha del escaneo, la señal ESPERAR de TEM, los requisitos de validación, la información faltante en experiencias reportadas y los tiempos de consulta de estadísticas.

| Escenarios | Evidencia |
|---|---|
| A01–A03 | Comprobaciones locales del estado inicial, cero confirmado, contador ausente y conservación del escaneo e historial ante fallos simulados. |
| A04 | Escaneo guardado y tarjeta de TEM en el visor activo. Tarjeta, tabla y detalle comparten la misma función de señal. |
| A05–A07 | Veinte pruebas de fase 4 aprobadas. Prueba adicional con SQLite temporal confirmó la fecha objetivo y el estado de una predicción a la que le falta el precio de cierre. La presentación de los estados se comprobó con respuestas simuladas. |
| A08–A10 | Comprobaciones locales de las tarjetas con datos simulados y lectura de las tarjetas con datos reales en el servidor activo. |
| A11 | Verificación del texto de experiencias reportadas en el visor activo. |

La comprobación en el servidor activo cubrió los estados presentes durante la consulta. Los casos de fallo y los resultados excepcionales se probaron fuera del servicio activo.

### Revisión posterior del visor 4.4.4

En el servidor activo se comprobó el nuevo resumen en IA Adaptativa con 50 registros mostrados, 0 verificados y 0 irrecuperables. La tarjeta de TEM mostró ESPERAR en el escaneo de las 12:40 CDMX.

El 19 de noviembre se repitieron las 20 pruebas de fase 4 con resultado satisfactorio. La revisión detectó dos diferencias respecto de A02 y A07. Se corrigió el cálculo de madurez para preservar los conteos ausentes y se añadieron totales de los registros mostrados por el filtro de historial. Se probaron localmente conteos ausentes, cero, 59 y 60 sesiones, además de una respuesta filtrada de cuatro filas con dos verificadas y una irrecuperable. La comprobación en navegador registrada arriba corresponde al visor 4.4.3.
