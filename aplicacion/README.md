# Asistente Financiero y Bolsa

Aplicación Python con dashboard de gastos, portafolio conectado a Cloudflare D1,
escáner bursátil, investigación histórica y CLI de diagnóstico.

## Instalar en otra PC Windows

1. Descarga **Code → Download ZIP** desde la rama `main` de GitHub y extrae todo
   en una carpeta propia, por ejemplo `C:\Aplicaciones\AsistenteFinanciero`.
   También puedes clonar el repositorio con Git.
2. Copia tu archivo **`.env`** junto a `iniciar.cmd`. No copies `.venv` de otra PC.
   Si no tienes configuración, rellena `.env.example` y guárdalo como `.env`.
3. Ejecuta **`instalar.cmd`**. Busca Python compatible; si falta, intenta instalar
   Python 3.12 mediante winget. Descarga las dependencias y crea el entorno local.
   Si winget no está disponible, instala Python 3.12 con Tcl/Tk desde python.org.
4. Ejecuta **`iniciar.cmd`** y abre <http://127.0.0.1:5050/bolsa> o
   <http://127.0.0.1:5050/dashboard>.

La primera instalación necesita Internet. Las próximas veces usa `iniciar.cmd`.
El código utiliza las credenciales D1 del `.env` para recuperar el portafolio y
los gastos en la nube. Los escaneos, simulaciones e históricos locales empiezan
a generarse en la PC nueva; el ZIP no incluye datos privados ni entornos virtuales.
No ejecutes simultáneamente el mismo bot Telegram en dos PCs: el polling puede
entrar en conflicto. Para trasladar el servicio, cierra la instancia anterior.

Las credenciales permanecen en cada PC y no se publican. El inicio normal no
actualiza Git. Si clonaste el repo puedes usar `iniciar.cmd --update`; si usas
ZIP descarga y extrae la nueva versión en otra carpeta y copia tu `.env`.

## Diagnóstico

Desde la carpeta del proyecto:

```powershell
.\iniciar.cmd --check
.\.venv\Scripts\python.exe diagnostico.py nube --json
.\.venv\Scripts\python.exe diagnostico.py bolsa --ticker SOXS --json
.\.venv\Scripts\python.exe diagnostico.py historico --json
```

Para descargar y recalcular el histórico:

```powershell
.\.venv\Scripts\python.exe diagnostico.py historico --actualizar --json
```

Consulta [la guía del CLI](docs/DIAGNOSTICO_LLM.md). Las señales heurísticas y los
resultados de backtest son investigación; no acreditan rentabilidad futura ni
sustituyen la validación prospectiva. La simulación todavía tiene controles por
completar. La disponibilidad de datos depende de los proveedores externos.

## Arranque de Bolsa en Windows

Abre el iniciar.cmd que está fuera de aplicacion. Crea el acceso Bolsa en el escritorio con su icono. Para preparar otra PC usa iniciar.cmd --instalar y configura aplicacion/.env.

En Bolsa → Validación del sistema puedes guardar y consultar el avance en Cloudflare D1. Cada escaneo completado también respalda el porcentaje.
