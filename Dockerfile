FROM node:22-bookworm-slim AS ui
WORKDIR /ui
COPY ui/ .
RUN npm install --no-audit --no-fund && npx shadcn add @magicui/animated-beam @magicui/animated-theme-toggler --yes --overwrite && npm run build
FROM python:3.12-slim
WORKDIR /app
ARG GIT_COMMIT=unknown
ENV TAYORI_VERSION=${GIT_COMMIT}
LABEL org.opencontainers.image.revision=${GIT_COMMIT}
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && useradd -u 10001 bridge
RUN mkdir /data && chown bridge:bridge /data
COPY app.py .
COPY tayori/ ./tayori/
COPY --from=ui /ui/dist /app/ui-assets
USER bridge
EXPOSE 8000
CMD ["uvicorn", "app:app", "--host", "0.0.0.0", "--port", "8000"]
