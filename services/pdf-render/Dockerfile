# M56.S01.T001 internal PDF render sidecar (pdfme MIT; Noto Sans OFL-1.1). Production dependencies only, pinned by package-lock.json.
# Internal network only: no published port; the ERP calls it through core/provider_http.internal_client() with X-Internal-Token.
FROM node:22-alpine
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci --omit=dev --no-audit --no-fund && npm cache clean --force
COPY render.mjs server.mjs ./
USER node
ENV HOST=0.0.0.0 PORT=3000
EXPOSE 3000
HEALTHCHECK --interval=30s --timeout=5s CMD wget -qO- http://127.0.0.1:3000/health || exit 1
CMD ["node", "server.mjs"]
