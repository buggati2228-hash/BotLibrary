# LibraryBot (Telegram) — Render Web Service
Работает на Render как Web Service (free plan) с FastAPI-эндпоинтом для keep-alive.
Стартовая команда: `uvicorn bot:app --host 0.0.0.0 --port $PORT`
Переменные окружения: BOT_TOKEN, ALLOWED_USER_IDS, DB_PATH.
