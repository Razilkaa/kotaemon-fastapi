# Kotaemon REST API Patch

Добавляет REST API к Kotaemon (RAG-платформа на базе Gradio) без изменения оригинального образа.

## Проблема

Kotaemon — это RAG-платформа с веб-интерфейсом (Gradio), но **без REST API**. Нельзя было просто отправить HTTP-запрос и получить ответ — только через браузер руками.

---

## Архитектура оригинального Kotaemon

```
Браузер → Gradio UI → App() → LLM + векторная БД → ответ в браузер
```

Gradio — это Python-библиотека для быстрого создания веб-интерфейсов. Внутри `App()` живут все компоненты: LLM, векторный store, индексы файлов.

---

## Что добавлено

FastAPI запускается **рядом с Gradio в одном процессе**:

```
HTTP-клиент → FastAPI (наш роутер) ─┐
                                     ├→ App() → LLM + векторная БД → ответ
Браузер      → Gradio UI ────────────┘
```

Оба шарят **один и тот же** `App()` — один LLM, одна БД, одни документы.

### Новые файлы

| Файл | Что делает |
|------|-----------|
| `combined_app.py` | Точка входа — создаёт `App()` один раз, монтирует FastAPI и Gradio |
| `ktem_api_router.py` | REST API эндпоинты + фикс Gradio-селектора |
| `docker-compose.yml` | Монтирует файлы в контейнер, пробрасывает порт, кэш NLTK |
| `.env` | Ключи к LLM (OpenAI-совместимый эндпоинт) |

---

## Эндпоинты

| Method | Path | Описание |
|--------|------|----------|
| `POST` | `/api/v1/chats` | Создать чат |
| `POST` | `/api/v1/chats/{id}/sessions` | Создать сессию |
| `POST` | `/api/v1/chats/{id}/completions` | Задать вопрос, получить RAG-ответ |
| `DELETE` | `/api/v1/chats` | Удалить чаты по списку id |

Swagger UI: `http://localhost:7860/api/docs`

Аутентификация: Bearer-токен через переменную окружения `KT_API_TOKEN`.

---

## Почему не работал RAG (главный баг)

В браузере есть переключатель "Search All / Search In Files" — это Gradio-компонент `_selector_ui`. Когда кликаешь в UI, он запоминает что выбрано.

Когда API делает запрос — **никакого браузера нет**, селектор пустой, возвращает `[]`. Поэтому RAG искал в нулевом количестве файлов и отвечал из головы.

### Фикс

Вместо того чтобы спрашивать у сломанного Gradio-компонента — идём **напрямую в SQLite** и читаем список файлов:

```python
# Было (сломано в API-контексте):
selected_components = ("all", None, user_id)
# → внутри дёргает _selector_ui.get_selected_ids() → возвращает []

# Стало (фикс):
file_ids = _get_all_file_ids_for_index(index_id)  # читаем SQLite напрямую
selected_components = ("select", file_ids, user_id)
# → передаём ID файлов явно, минуя Gradio-селектор
```

---

## Как работает запрос

```
POST /api/v1/chats/{id}/completions
         ↓
1. Читаем историю чата из SQLite
2. Читаем ID файлов из SQLite (фикс селектора)
3. Строим RAG-pipeline с этими файлами
4. pipeline.stream(вопрос) → ищет в ChromaDB → отдаёт в LLM
5. LLM генерирует ответ
6. Сохраняем историю обратно в SQLite
7. Возвращаем {"data": {"answer": "..."}}
```

---

## Запуск

### Требования
- Docker + Docker Compose
- OpenAI-совместимый LLM эндпоинт

### .env

```env
OPENAI_API_KEY=your-key
OPENAI_BASE_URL=https://your-llm-endpoint
OPENAI_API_BASE=https://your-llm-endpoint
OPENAI_CHAT_MODEL=gpt-4.1-mini
OPENAI_EMBEDDINGS_MODEL=text-embedding-3-small
```

### Запуск

```bash
docker compose up -d
```

### Первый запуск — кэш NLTK (чтобы не висело 5 минут при каждом рестарте)

```bash
docker exec kotaemon-kotaemon-1 python3 -c "
import nltk
nltk.download('punkt_tab', download_dir='/app/ktem_app_data/nltk_data')
nltk.download('averaged_perceptron_tagger_eng', download_dir='/app/ktem_app_data/nltk_data')
"
```

### Пример запроса

```bash
# Создать чат
CHAT=$(curl -s -X POST http://localhost:7860/api/v1/chats \
  -H "Authorization: Bearer kotaemon-api-secret" \
  -H "Content-Type: application/json" \
  -d '{"name":"test"}' | python3 -c "import sys,json; print(json.load(sys.stdin)['data']['id'])")

# Задать вопрос
curl -s -X POST "http://localhost:7860/api/v1/chats/$CHAT/completions" \
  -H "Authorization: Bearer kotaemon-api-secret" \
  -H "Content-Type: application/json" \
  -d "{\"question\":\"твой вопрос\",\"session_id\":\"$CHAT\",\"stream\":false}" \
  | python3 -c "import sys,json; d=json.load(sys.stdin); print(d['data']['answer'])"
```

---

## Совместимость

API зеркалирует интерфейс RagFlow — можно использовать один тест-скрипт для сравнения нескольких RAG-платформ.
