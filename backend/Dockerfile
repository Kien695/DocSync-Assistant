# syntax=docker/dockerfile:1
FROM node:22-bookworm-slim

ENV NODE_ENV=production
WORKDIR /app/backend

COPY backend/package.json backend/package-lock.json ./
RUN npm ci --omit=dev && npm cache clean --force
COPY backend/src ./src
COPY prompts/system_prompt.txt /app/prompts/system_prompt.txt

USER node
EXPOSE 3000
CMD ["node", "src/server.js"]
