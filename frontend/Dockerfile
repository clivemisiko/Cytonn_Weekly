# The web app (Vue 3 + Vite). Build context: frontend/.
# Node 22 is the version the app is developed on.
#
# The browser only ever talks to this container: it serves the built app and proxies /api to the review API, so the
# API needs no CORS entry.

# 1. Dependencies, exactly as the lockfile pins them.
FROM node:22-alpine AS deps
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci
# Vite writes its bundled config and its cache under node_modules, as the user it runs as.
RUN chown -R node:node /app

# Development server, used only by docker-compose.dev.yml (target: dev). It listens on 8080, the port the web service
# publishes, and proxies /api to VITE_API_TARGET, which the override sets.
FROM deps AS dev
COPY --chown=node:node . .
USER node
EXPOSE 8080
CMD ["npx", "vite", "--host", "0.0.0.0", "--port", "8080", "--strictPort"]

# 2. Build dist/ with Node, then serve only the built files from nginx (about 10 MB in memory, where `vite preview` took
# about 190 MB). nginx serves the static files, proxies /api to the review API (the compose service "api") with
# buffering off for the run events stream, and tells the browser to recheck index.html each time, so a deploy is never
# hidden behind an old copy of the page. It listens on 3000, the port the compose files and deploy/Caddyfile expect.
FROM deps AS build
COPY --chown=node:node . .
USER node
RUN npm run build

FROM nginxinc/nginx-unprivileged:stable-alpine AS runner
COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /app/dist /usr/share/nginx/html
EXPOSE 3000
HEALTHCHECK --interval=15s --timeout=5s --retries=5 --start-period=20s \
    CMD ["wget", "-q", "-O", "/dev/null", "http://127.0.0.1:3000/"]
