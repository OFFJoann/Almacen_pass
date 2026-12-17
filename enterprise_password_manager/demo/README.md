# Demo TICO BOX (sin backend)

Esta carpeta contiene una **demo visual tipo copia del sistema real** (look & feel de Mi Bóveda / administración) para mostrar cómo se ve TICO BOX por dentro.

## Qué es

- Frontend estático (HTML + CSS + JS).
- Usa los estilos/assets reales del proyecto (`assets/css/epm.css`, `assets/img/logo.png`, íconos Bootstrap).
- **No usa base de datos.**
- **No tiene login.**
- **No guarda datos en servidor.**
- Todo lo que creas/edits/eliminas vive solo en memoria del navegador: **al refrescar la página se borra**.

## Qué puedes probar

- Mi Bóveda (vista similar al sistema real): buscar, filtrar por categoría/carpeta, marcar favoritas.
- Crear / ver / editar / eliminar contraseñas (modal).
- Carpetas: crear, renombrar, eliminar, filtrar.
- Copiar contraseña y mostrar/ocultar.
- Generador de contraseñas.
- Vistas de administración (demo): Panel, Usuarios, Grupos, Auditoría, Configuración.
- Cambio de tema claro/oscuro.

## Ejecutar con Docker (recomendado para servidor)

Desde la carpeta `demo/`:

```bash
docker compose up -d --build
```

Queda disponible en:

```text
http://IP_DEL_SERVIDOR:8080
```

Detener:

```bash
docker compose down
```

Si el puerto `8080` está ocupado, cambia el puerto host en `demo/docker-compose.yml`:

```yaml
ports:
  - "8085:80"
```

## Ejecutar local (sin Docker)

Opción simple: abre `demo/index.html` en el navegador.

Opción con servidor estático:

```bash
python -m http.server 8080
```

Luego abre `http://localhost:8080/demo/`.

## Notas

- Demo 100% visual: no conecta al backend real.
- No usa `localStorage` ni cookies para persistir datos.
- El iframe está deshabilitado en Nginx (`X-Frame-Options: DENY` y `Content-Security-Policy: frame-ancestors 'none'`).
- No uses contraseñas reales.
