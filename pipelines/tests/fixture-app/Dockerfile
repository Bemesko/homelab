# The fixture app of the shared pipelines (pipelines-test.yaml): not a template, only enough app to follow the contract.
FROM node:26.13.0-alpine@sha256:8996bb5821d62a8fd9bb27c1cb07462f3fdce6e47d640c6a881ead0b064ce216
ENV NODE_ENV=production
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci --omit=dev --ignore-scripts
COPY instrumentation.mjs server.mjs ./
USER node
EXPOSE 8080
CMD ["node", "--disable-warning=DEP0205", "--import", "./instrumentation.mjs", "server.mjs"]
