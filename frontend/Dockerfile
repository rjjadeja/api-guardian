FROM node:26-alpine AS build
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci
COPY . .
# Vite puts these values into the bundle, so they are public.
ARG VITE_API_URL=http://localhost:8083
ARG VITE_DEMO_EMAIL=
ARG VITE_DEMO_PASSWORD=
RUN npm run build \
  && node -p "new URL('$VITE_API_URL').origin" > /tmp/origin \
  && sed "s|__API_ORIGIN__|$(cat /tmp/origin)|" docker/default.conf.template > /tmp/default.conf

FROM nginxinc/nginx-unprivileged:1.29-alpine
COPY --from=build /tmp/default.conf /etc/nginx/conf.d/default.conf
COPY --from=build /app/dist /usr/share/nginx/html
EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=3s CMD wget -q --spider http://127.0.0.1:8080/ || exit 1
