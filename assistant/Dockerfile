FROM node:22-slim AS build
ENV ONNXRUNTIME_NODE_INSTALL=skip
WORKDIR /app
COPY api/package*.json api/
COPY web/package*.json web/
RUN npm ci --prefix api && npm ci --prefix web
COPY . .
RUN npm run build --prefix web && npm run build --prefix api \
 && node api/dist/src/search/warm.js && npm prune --omit=dev --prefix api

FROM node:22-slim
ENV NODE_ENV=production ASSISTANT_HOST=0.0.0.0
WORKDIR /app
COPY --from=build --chown=node /app/api/node_modules api/node_modules
COPY --from=build --chown=node /app/api/package.json api/
COPY --from=build --chown=node /app/api/dist api/dist
COPY --from=build --chown=node /app/web/dist web/dist
COPY --from=build --chown=node /app/library library
COPY --from=build --chown=node /app/.model-cache .model-cache
USER node
EXPOSE 3100
CMD ["node", "api/dist/src/main.js"]
