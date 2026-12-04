# Demo de Tax con Fe

Guía corta para presentar la demo en Windows 11. Usa solo datos ficticios.

## Iniciar

1. Haz doble clic en `DEMO_INICIAR.bat` (en la raíz del proyecto).
2. Espera el mensaje **DEMO LISTA**. El script abre solo
   `http://localhost:3000/login` y muestra en pantalla los usuarios, la
   contraseña y la ruta completa de los dos archivos de demo.
3. En el login aparece el recuadro **Modo demo** con los cuatro usuarios. El
   botón **Usar este usuario** rellena el correo y la contraseña; después pulsa
   **Entrar**.

`DEMO_INICIAR.bat` arranca el frontend con `NEXT_PUBLIC_DEMO_MODE=true` para
mostrar el recuadro de demo. Esa variable vale `false` por defecto y **nunca**
debe activarse fuera de la demo ni en producción: expone usuarios y la
contraseña de seed.

Contraseña de todos los usuarios: `taxconfe-seed-123!`

| Rol | Usuario | Qué puede hacer en la demo |
| --- | --- | --- |
| Admin FF | `admin@example.test` | Ve y administra las 9 empresas de prueba. |
| Especialista | `especialista@example.test` | Sube archivos y prepara los cruces de la empresa 01. |
| Revisor | `revisor@example.test` | Revisa alertas y cambia su estado; puede resolverlas. |
| Cliente | `cliente@example.test` | Consulta el panel y las cargas, sin alertas internas. |

Al iniciar sesión, si el usuario tiene una sola empresa entra directo a su
panel; si tiene varias, ve la lista **Mis empresas**. El botón **Cerrar
sesión** está en el encabezado de todas las pantallas.

## Recorrido en 6 pasos

1. Entra como `revisor@example.test` (con el botón **Usar este usuario**).
   Como solo tiene una empresa, entra directo al panel de **Empresa de Prueba
   01**.
2. Pulsa **Subir archivos**. En modo demo verás el aviso con los dos archivos.
   Sube `muestras\cruce\compras_rce.txt` con tipo **SIRE RCE (TXT)** y período
   **2026-11**. Espera a que la carga quede **procesada**.
3. Sube `muestras\cruce\compras_contanet.xlsx` con tipo **Contanet (XLSX)** y
   el mismo período **2026-11**. Espera a que quede **procesada**.
4. Vuelve al panel de la empresa y pulsa **Ver alertas**. Si el cruce aún no
   aparece, pulsa **Ejecutar cruce** y espera el mensaje
   **Cruce terminado. Se actualizaron las alertas.**
5. Abre una alerta y cámbiala a **En revisión** con **Confirmar En revisión**.
6. Cierra sesión y entra como `cliente@example.test`. Comprueba que el panel
   solo muestra cargas y el botón de subir. Si abres directamente
   `http://localhost:3000/empresas/00000000-0000-4000-8000-000000000001/alertas`
   verás **No tienes permiso para ver las alertas internas**.

## Resultado esperado

Con los archivos de demo se generan **8 alertas** (rojas, ámbar y verdes) y el
último cruce queda **procesada**. Si cargas el padrón opcional
`muestras\padron_demo.txt`, aparece una novena alerta `RUC_NO_HABIDO`; el panel
avisa cuando el padrón no está cargado.

## Reiniciar los datos de demo

Haz doble clic en `DEMO_REINICIAR_DATOS.bat`. Pide escribir **REINICIAR** en
pantalla y después ejecuta `backend\scripts\demo_reset.py --si` para dejar
vacía la empresa 01 en el período **202611**. No toca otras empresas, ni el
padrón, ni la bitácora.

Si la base de datos no está encendida, el script lo indica y recuerda ejecutar
`DEMO_INICIAR.bat` primero. Después del reinicio, el panel de la empresa 01
muestra **Pendiente de subir** hasta que vuelvas a cargar los archivos.

## Cerrar

Haz doble clic en `DEMO_CERRAR.bat`. Detiene API, worker, frontend, PostgreSQL y
Redis. **No** cierra Docker Desktop ni borra los datos.
