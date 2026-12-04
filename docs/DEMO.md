# Demo de Tax con Fe

Guía corta para presentar la demo en Windows 11. Usa solo datos ficticios.

## Iniciar

1. Haz doble clic en `DEMO_INICIAR.bat` (en la raíz del proyecto).
2. Espera el mensaje **DEMO LISTA**. El script abre solo
   `http://localhost:3000/login` y muestra en pantalla los usuarios, la
   contraseña y la ruta completa de los dos archivos de demo.

Contraseña de todos los usuarios: `taxconfe-seed-123!`

| Rol | Usuario |
| --- | --- |
| Admin FF | `admin@example.test` |
| Especialista | `especialista@example.test` |
| Revisor | `revisor@example.test` |
| Cliente | `cliente@example.test` |

## Recorrido en 6 pasos

1. Entra como `revisor@example.test`. En **Mis empresas** abre
   **Empresa de Prueba 01**.
2. Pulsa **Subir archivos**. Sube `muestras\cruce\compras_rce.txt` con tipo
   **SIRE RCE (TXT)** y período **2026-11**. Espera a que la carga quede
   **procesada**.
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

## Cerrar

Haz doble clic en `DEMO_CERRAR.bat`. Detiene API, worker, frontend, PostgreSQL y
Redis. **No** cierra Docker Desktop ni borra los datos.
