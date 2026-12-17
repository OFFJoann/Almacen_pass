FROM nginx:1.27-alpine

# Configuración básica para servir la demo estática
COPY nginx.conf /etc/nginx/conf.d/default.conf

# Copiar archivos de la demo (copia visual del sistema real)
COPY index.html /usr/share/nginx/html/index.html
COPY demo.css /usr/share/nginx/html/demo.css
COPY demo.js /usr/share/nginx/html/demo.js
COPY assets /usr/share/nginx/html/assets

EXPOSE 80

HEALTHCHECK --interval=30s --timeout=3s --start-period=5s --retries=3 \
  CMD wget -q -O /dev/null http://127.0.0.1/ || exit 1
