# Third Cut

Sistema web de reservas para barbería. Repositorio Destiny 3, Desarrollo de Software VIII.

Equipo: Guillermo Cuevas, Jorge Jiménez, Jonathán Martínez, Luis González y Marlenis Quintero.

Python 3.12/3.13, Django 5.2, PostgreSQL 16 y Tailwind CSS Standalone.

## Funcionalidades

- Fase 1: autenticación, recuperación de contraseña, roles y servicios con duración y precio.
- Fase 2: perfiles de barberos, servicios asignados, turnos, descansos, ausencias y días bloqueados.
- Fase 3: disponibilidad calculada y prevención de solapamientos en servidor y PostgreSQL.
- Fase 4: selección, resumen, retención temporal, pago PayPal Sandbox, confirmación y transiciones de estado.
- Fase 5: historial del cliente, cancelación de reservas según la política de anticipación y comprobantes de reserva en PDF.
- Fase 6: agenda del barbero, gestión administrativa de reservas, cuentas y servicios, e indicadores del dashboard.

El cliente consulta sus propias reservas y descarga sus comprobantes. El barbero consulta su agenda y actualiza la atención de sus citas; el administrador gestiona reservas, cuentas, servicios, perfiles y horarios. El cliente puede cancelar una reserva pendiente antes de iniciar la captura del pago, o una cita confirmada con al menos 24 horas de anticipación. En citas pagadas, la cancelación y la liberación del horario se completan al confirmar la devolución por PayPal.

## Instalación

Ejecuta desde la carpeta que contiene `manage.py`:

```powershell
conda activate dsw8408
python -m pip install -r requirements.txt
python -m pip check
```

Si no existe el entorno, créalo con `conda create -n dsw8408 python=3.12 pip`. También puedes usar un entorno virtual con Python 3.12 o 3.13.

Para una instalación nueva:

```powershell
python scripts/preparar_entorno.py
```

El script genera claves aleatorias en `.env` y nunca reemplaza un archivo existente. Conserva tus credenciales locales. Usa `.env.example` como referencia y no subas `.env` a Git. Para desarrollo se utiliza `DJANGO_DEBUG=True`; el valor por defecto es False.

### PostgreSQL y migraciones

Abre Docker Desktop y espera a que el motor esté disponible:

```powershell
docker compose up -d --wait db
python manage.py migrate
python manage.py check --database default
```

Docker utiliza DB_NAME, DB_USER, DB_PASSWORD y DB_PORT de `.env`, publica PostgreSQL solo en localhost y conserva los datos en un volumen. Django se ejecuta fuera del contenedor, con DB_HOST=localhost. Si utilizas un servidor propio, ajusta estas variables.

La migración de intervalos utiliza `btree_gist`. En un servidor administrado, el administrador debe habilitar la extensión si tu usuario no tiene permisos. Las pruebas necesitan permiso CREATEDB y usan una base `test_<DB_NAME>`, separada de la principal.

Cambiar las credenciales de `.env` no modifica un volumen PostgreSQL ya inicializado. Conserva las credenciales existentes; no borres el volumen para resolver errores de conexión.

### PayPal Sandbox

Configura localmente PAYPAL_MODE=sandbox, PAYPAL_CLIENT_ID y PAYPAL_CLIENT_SECRET. PAYPAL_RETURN_BASE debe coincidir con la dirección del sitio; para desarrollo es `http://127.0.0.1:8000`. El ejemplo versionado solo contiene los nombres de estas variables. No hay endpoints Live.

Los precios del catálogo se cobran en USD, con equivalencia numérica B/. 1,00 = USD 1,00. El importe se guarda al confirmar el resumen y se comprueba de nuevo en la respuesta del servidor de PayPal. La cuenta compradora debe ser **Personal Sandbox**, distinta de la cuenta Business asociada a la aplicación. No se mueve dinero real.

### Datos demo y estilos

```powershell
python manage.py crear_datos_demo
python manage.py crear_agenda_demo
python manage.py tailwind build
```

Se crean cliente_demo, barbero_demo y admin_demo si no existen. Las cuentas nuevas usan DEMO_PASSWORD del archivo local o una contraseña introducida de forma oculta. Los comandos no reemplazan contraseñas ni agendas existentes. Si olvidaste una contraseña local, elige otra con `python manage.py changepassword <usuario>`.

Para crear otro administrador, utiliza `python manage.py createsuperuser`; las cuentas nuevas reciben el rol Administrador. El rol por sí solo no concede acceso a `/admin/`: también se requieren `is_staff` y los permisos de Django.

La agenda demo añade turnos de lunes a sábado con descanso, una ausencia parcial, un día completo bloqueado y un intervalo ocupado. El comando indica la fecha; puedes elegir otra con `--fecha AAAA-MM-DD`. Tailwind no requiere Node.js y puede descargar su ejecutable oficial en la primera compilación.

## Iniciar el proyecto

```powershell
conda activate dsw8408
python scripts/iniciar.py
```

El lanzador comprueba la configuración y las migraciones, y compila los estilos si faltan antes de abrir el servidor. Después ejecuta Django, Tailwind y los procesadores de retenciones y correo con el mismo entorno. Abre http://127.0.0.1:8000/. Ctrl+C detiene todos los procesos. Si alguno se detiene, el lanzador cierra la sesión para evitar reservas sin procesador.

Si prefieres iniciar por separado, ejecuta primero `python manage.py tailwind build`. Después puedes ejecutar cada comando en una terminal distinta:

```powershell
python manage.py runserver
python manage.py tailwind start
python manage.py procesar_retenciones
python manage.py procesar_correos
```

**El procesador debe permanecer activo.** Libera retenciones vencidas y consulta pagos cada pocos segundos, aunque nadie visite el sitio. Un latido controla su disponibilidad; no se aceptan reservas nuevas si lleva más de 90 segundos detenido. Para ejecutar un ciclo manual: `python manage.py procesar_retenciones --una-vez`.

## Reservas y pagos

1. Inicia sesión como Cliente y abre Disponibilidad.
2. Selecciona servicio, barbero compatible y fecha; elige un horario.
3. Revisa el resumen y confirma. El servidor vuelve a comprobar la disponibilidad y retiene el intervalo durante un máximo de diez minutos.
4. Abre PayPal Sandbox y aprueba con la cuenta compradora ficticia.
5. El procesador verifica la orden, captura el pago y confirma la cita. Al volver al sitio también puedes pulsar Verificar pago. En Mis reservas puedes consultar el resultado, la actividad de la cita y descargar el comprobante cuando corresponda.

La disponibilidad descuenta duración real, turnos, descansos, bloqueos y ocupaciones activas. Dos intervalos adyacentes son válidos; los intervalos superpuestos se rechazan mediante transacciones y una exclusión GiST de PostgreSQL.

Cancelar antes de la captura o dejar vencer la retención libera el horario. Para cancelar una cita pagada se requiere un motivo y un mínimo de 24 horas de anticipación; mientras el reembolso esté pendiente, el horario permanece protegido y la cita no admite cambios de atención. Si una captura queda incierta por una desconexión, el intervalo permanece protegido hasta conocer el resultado; no se cobra otra vez ni se libera un posible pago. Los reintentos utilizan los mismos identificadores de PayPal. Un pago tardío que no pueda confirmar su cita se devuelve en Sandbox, sin afectar una reserva nueva. Si PayPal está caído, la verificación o devolución queda pendiente y se reintenta.

El administrador o el barbero asignado pueden actualizar la atención cuando llegue la hora de una cita pagada: Confirmada → En atención → Completada, o Confirmada → No asistió. La recuperación de contraseña usa correo por consola en desarrollo.

## Pruebas y diagnóstico

Las pruebas se ejecutan en PostgreSQL y simulan las respuestas externas de PayPal. Una compra completa debe comprobarse aparte en Sandbox.

```powershell
python manage.py check
python manage.py makemigrations --check --dry-run
python manage.py test --noinput
python manage.py tailwind build
```

- Dependencias ausentes: activa el entorno correcto e instala con `python -m pip install -r requirements.txt`.
- Error dockerDesktopLinuxEngine: abre Docker Desktop y espera a que termine de iniciar.
- Error PostgreSQL: revisa `.env`, puerto, credenciales del volumen y `docker compose ps`.
- Página sin estilos: ejecuta `python manage.py tailwind build` y comprueba `/static/css/dist/styles.css`. El lanzador lo hace automáticamente si falta el archivo; la primera compilación necesita Internet. Para servir estáticos durante el desarrollo, conserva `DJANGO_DEBUG=True`.
- Barbero sin disponibilidad: revisa rol, usuario/perfil activos, servicios asignados, turnos y bloqueos.
- Reservas pausadas: inicia `procesar_retenciones`; comprueba su terminal y conectividad con PostgreSQL.

Referencias de integración: [Orders v2](https://developer.paypal.com/api/orders/v2/), [OAuth](https://developer.paypal.com/api/rest/authentication/) e [idempotencia](https://developer.paypal.com/api/rest/reference/idempotency/).

### Población local adicional

Con `DJANGO_DEBUG=True`, ejecuta `python manage.py crear_poblacion_local` para añadir clientes, barberos, administradores y servicios sin reemplazar las cuentas existentes. Los accesos nuevos se guardan en `credenciales_locales.txt`, excluido de Git. No se generan transacciones PayPal ni reservas históricas con este comando.

La identidad pública utiliza Third Cut. Los recursos de marca y el audio ambiental están en `theme/static/thirdcut/`. El reproductor conserva el volumen, la pausa y la posición; la reproducción con sonido depende del permiso del navegador.


## Gestión y atención

En el panel administrativo, **Operaciones** reúne estilos con fotografía y atribución, cupones, inventario, entradas, consumos, alertas y comisiones. Las existencias solo cambian mediante movimientos; un consumo no puede dejar cantidades negativas. La comisión se registra al completar una cita pagada, conservando el importe y porcentaje aplicados. Liquidar registra la operación interna; no envía dinero por PayPal.

El cliente puede guardar preferencias, anotarse en la lista de espera y reseñar una cita completada. Para reprogramar, tanto la cita original como la nueva requieren 24 horas de anticipación; se conserva el servicio y el pago. El código de llegada se muestra en el detalle de la reserva confirmada y solo puede validarlo el barbero asignado o un administrador, una vez y el día de la cita. Los filtros de agenda incluyen día, semana y rango de fechas. La exportación PDF del administrador utiliza esos mismos filtros.

### Datos locales

Después de las migraciones puedes ejecutar:

```powershell
python manage.py crear_poblacion_local
python manage.py preparar_operaciones_locales
python manage.py crear_historial_local
python manage.py cargar_estilos_abiertos
```

Estos comandos requieren `DJANGO_DEBUG=True` y conservan registros existentes. Los tres primeros preparan las cuentas, el inventario y hasta 180 reservas con actividad histórica. El historial utiliza referencias `LOCAL-`, no contacta PayPal ni envía correos. No se considera verificación externa, no habilita comprobantes PayPal y queda excluido del importe de pagos verificados del dashboard. Sus operaciones de atención y cancelación funcionan únicamente en desarrollo. Los accesos creados están en `credenciales_locales.txt`, excluido de Git.

La carga de fotografías necesita Internet y comprueba la licencia y atribución de cada recurso de Wikimedia Commons. Si una fuente no responde, conserva el resto del catálogo y permite registrar fotografías desde Operaciones. Los archivos subidos se guardan en `media/`, excluido de Git; Django los sirve durante el desarrollo. El MP3 y los recursos de marca del reproductor sí forman parte de los archivos estáticos del proyecto.

### Correo

El procesador de correos entrega las notificaciones pendientes y prepara recordatorios para las próximas 24 horas. Se ejecuta separado del procesador de pagos para que un servidor SMTP lento no retrase vencimientos ni verificaciones. Los fallos de correo no revierten reservas ni pagos. Por defecto se utiliza la consola; para entregar mensajes configura en tu `.env` local `EMAIL_BACKEND=django.core.mail.backends.smtp.EmailBackend`, `EMAIL_HOST`, `EMAIL_PORT`, `EMAIL_HOST_USER`, `EMAIL_HOST_PASSWORD`, `EMAIL_USE_TLS` y `DEFAULT_FROM_EMAIL`. No publiques esos valores. Los envíos fallidos se reintentan hasta cinco veces, con una separación mínima de cinco minutos. La recuperación de contraseña utiliza la misma configuración.

La navegación interna conserva el reproductor de música. Una salida a PayPal o una recarga completa recupera la posición y las preferencias guardadas, según los permisos de reproducción del navegador.
