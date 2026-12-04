FROM node:22-alpine
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci --omit=dev && npm cache clean --force
COPY lib.js index.js ./
# Named volumes inherit this ownership on first creation.
RUN mkdir -p /data/auth /data/files && chown node:node /data/auth /data/files
USER node
EXPOSE 3000
CMD ["node", "index.js"]
