# Build the UI with Node, serve it with nginx (which also proxies /api to the API).
FROM node:24-alpine AS build
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci
COPY . .
RUN npm run build

FROM nginx:1.29-alpine
COPY --from=build /app/dist /usr/share/nginx/html
COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY proxy-api.inc /etc/nginx/conf.d/proxy-api.inc
EXPOSE 80
