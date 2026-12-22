# FamilyTree — runtime-образ: FastAPI-бэкенд + собранный фронт (dist).
# Сборка: docker build -t familytree . (или docker compose up -d --build)

# ── Этап 1: сборка фронтенда (React + Vite → статический dist) ────────────────
FROM node:24-slim AS frontend
WORKDIR /build
COPY frontend-react/package.json frontend-react/package-lock.json ./
RUN npm ci
COPY frontend-react/ ./
RUN npm run build

# ── Этап 2: runtime ───────────────────────────────────────────────────────────
FROM python:3.14-slim
WORKDIR /app

# Непривилегированный пользователь: приложение не работает под root
RUN useradd --create-home --shell /usr/sbin/nologin appuser

# Зависимости бэкенда (отдельный слой — кэш при смене кода)
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

# Бэкенд и точка входа
COPY familytree/ ./familytree/
COPY run.py ./

# Собранный фронтенд: FastAPI раздаёт его из frontend-react/dist (config.py)
COPY --from=frontend /build/dist ./frontend-react/dist

# Каталог данных (монтируется из volume familytree-data)
RUN mkdir -p /data && chown -R appuser:appuser /data /app

ENV FAMILYTREE_HOST=0.0.0.0 \
    FAMILYTREE_PORT=8770 \
    FAMILYTREE_DATA_DIR=/data \
    PYTHONUNBUFFERED=1

USER appuser
EXPOSE 8770

CMD ["python", "run.py"]
