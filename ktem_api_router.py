"""
Kotaemon REST API Router
========================
Добавляет REST-эндпоинты к существующему FastAPI-приложению (sso_app.py).
Зеркалирует интерфейс RagFlow для совместимости с rag_test.py.

Подключение в sso_app.py:
    from ktem_api_router import router as api_router, set_kotaemon_app
    set_kotaemon_app(gradio_app)
    app.include_router(api_router, prefix="/api/v1")

Эндпоинты:
    POST   /api/v1/chats                          — создать чат (conversation)
    POST   /api/v1/chats/{chat_id}/sessions       — создать сессию
    POST   /api/v1/chats/{chat_id}/completions    — задать вопрос, получить ответ
    DELETE /api/v1/chats                          — удалить чаты по списку id
"""

import logging
import os
import sqlite3
import time
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Security
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field
from sqlmodel import Session, select

logger = logging.getLogger(__name__)

# ─────────────────────────────────────────────
# Глобальный экземпляр приложения Kotaemon
# Устанавливается из sso_app.py через set_kotaemon_app()
# ─────────────────────────────────────────────
_kotaemon_app = None


def set_kotaemon_app(app_instance) -> None:
    """Зарегистрировать инициализированный экземпляр App."""
    global _kotaemon_app
    _kotaemon_app = app_instance
    logger.info("Kotaemon API: App instance registered.")


def _get_app():
    if _kotaemon_app is None:
        raise RuntimeError("Kotaemon app is not initialised. Call set_kotaemon_app() first.")
    return _kotaemon_app


def _get_all_file_ids_for_index(index_id: int) -> list[str]:
    """
    Напрямую читает SQLite и возвращает все id файлов для данного индекса.
    Обходит _selector_ui.get_selected_ids(), который в API-контексте возвращает [].
    """
    from theflow.settings import settings as flowsettings

    db_url = getattr(flowsettings, "KH_DATABASE", "sqlite:///ktem_app_data/user_data/sql.db")
    db_path = db_url.replace("sqlite:///", "")
    try:
        conn = sqlite3.connect(db_path)
        cur = conn.cursor()
        table = f"index__{index_id}__source"
        cur.execute(f'SELECT id FROM "{table}"')
        ids = [str(row[0]) for row in cur.fetchall()]
        conn.close()
        logger.info("Kotaemon API: index %s → %d files from DB: %s", index_id, len(ids), ids[:5])
        return ids
    except Exception as exc:
        logger.warning("Kotaemon API: failed to read file IDs for index %s: %s", index_id, exc)
        return []


# ─────────────────────────────────────────────
# Аутентификация: простой Bearer-токен
# Задаётся переменной окружения KT_API_TOKEN
# ─────────────────────────────────────────────
_KT_TOKEN = os.environ.get("KT_API_TOKEN", "kotaemon-api-secret")

_bearer_scheme = HTTPBearer(auto_error=False)


def _verify_token(
    credentials: Optional[HTTPAuthorizationCredentials] = Security(_bearer_scheme),
):
    if credentials is None or credentials.credentials != _KT_TOKEN:
        raise HTTPException(status_code=401, detail="Invalid or missing API token.")


# ─────────────────────────────────────────────
# Pydantic-схемы запросов / ответов
# ─────────────────────────────────────────────

class CreateChatRequest(BaseModel):
    name: str = Field(default="")
    dataset_ids: list[str] = Field(default_factory=list)  # для совместимости с RagFlow, не используется


class DeleteChatsRequest(BaseModel):
    ids: list[str]


class CreateSessionRequest(BaseModel):
    name: str = Field(default="autotest")


class CompletionRequest(BaseModel):
    question: str
    session_id: str
    stream: bool = False


# ─────────────────────────────────────────────
# Роутер
# ─────────────────────────────────────────────

router = APIRouter(tags=["Kotaemon API"])


# ── Вспомогательная функция: получить Conversation из БД ──────────────────────

def _get_conversation(chat_id: str, session: Session):
    from ktem.db.models import Conversation

    conv = session.exec(
        select(Conversation).where(Conversation.id == chat_id)
    ).one_or_none()
    if conv is None:
        raise HTTPException(status_code=404, detail=f"Chat '{chat_id}' not found.")
    return conv


# ── POST /chats ────────────────────────────────────────────────────────────────

@router.post(
    "/chats",
    dependencies=[Depends(_verify_token)],
    summary="Создать новый чат (conversation)",
)
def create_chat(body: CreateChatRequest = CreateChatRequest()):
    """
    Создаёт запись Conversation в SQLite-базе Kotaemon.
    Возвращает id, который используется как chat_id в дальнейших запросах.
    """
    from ktem.db.engine import engine
    from ktem.db.models import Conversation

    name = body.name or f"api-chat-{int(time.time())}"

    with Session(engine) as session:
        conv = Conversation(name=name, user="api")
        session.add(conv)
        session.commit()
        session.refresh(conv)
        chat_id = conv.id
        chat_name = conv.name
        created = conv.date_created.isoformat()

    logger.info("Kotaemon API: created chat %s", chat_id)
    return {
        "code": 0,
        "data": {
            "id": chat_id,
            "name": chat_name,
            "create_time": created,
        },
    }


# ── POST /chats/{chat_id}/sessions ────────────────────────────────────────────

@router.post(
    "/chats/{chat_id}/sessions",
    dependencies=[Depends(_verify_token)],
    summary="Создать сессию внутри чата",
)
def create_session(chat_id: str, body: CreateSessionRequest = CreateSessionRequest()):
    """
    В Kotaemon conversation уже играет роль сессии.
    Эндпоинт возвращает session_id == chat_id для совместимости с RagFlow API.
    """
    from ktem.db.engine import engine

    with Session(engine) as session:
        _get_conversation(chat_id, session)  # проверяем существование

    return {
        "code": 0,
        "data": {
            "id": chat_id,
            "name": body.name,
        },
    }


# ── POST /chats/{chat_id}/completions ─────────────────────────────────────────

@router.post(
    "/chats/{chat_id}/completions",
    dependencies=[Depends(_verify_token)],
    summary="Задать вопрос — получить ответ через RAG",
)
def chat_completion(chat_id: str, body: CompletionRequest):
    """
    Основной RAG-эндпоинт.

    1. Загружает историю чата из БД.
    2. Строит FullQAPipeline с настройками приложения.
    3. Вызывает pipeline.stream() — собирает ответ.
    4. Сохраняет обновлённую историю в БД.
    5. Возвращает ответ.
    """
    from ktem.db.engine import engine
    from ktem.db.models import Conversation
    from ktem.reasoning.simple import FullQAPipeline

    app = _get_app()

    # ── 1. Загрузить conversation ──────────────────────────────────────────────
    with Session(engine) as session:
        conv = _get_conversation(chat_id, session)
        data_source: dict = conv.data_source or {}
        history: list = data_source.get("messages", [])

    # ── 2. Получить настройки (flatten → dict) ────────────────────────────────
    settings = app.default_settings.flatten()
    settings["reasoning.lang"] = "ru"  # принудительно русский язык ответа

    # ── 3. Получить retrievers из всех индексов ───────────────────────────────
    # user_id "admin" — дефолтный пользователь Kotaemon, под которым индексируются документы
    user_id = "admin"

    retrievers = []
    for index in app.index_manager.indices:
        try:
            index_id = getattr(index, "id", None)
            if index_id is not None:
                file_ids = _get_all_file_ids_for_index(index_id)
            else:
                file_ids = []

            if not file_ids:
                logger.info(
                    "Kotaemon API: index %s has no files, skipping.",
                    getattr(index, "name", index),
                )
                continue

            # "select" mode: get_selected_ids() returns selected directly (bypasses _selector_ui)
            selected_components = ("select", file_ids, user_id)

            index_retrievers = index.get_retriever_pipelines(
                settings, user_id, selected_components
            )
            retrievers.extend(index_retrievers)
        except Exception as exc:
            logger.warning(
                "Kotaemon API: failed to get retrievers from index %s: %s",
                getattr(index, "name", index),
                exc,
            )

    if not retrievers:
        logger.warning(
            "Kotaemon API: no retrievers available — will answer without context."
        )

    # ── 4. Построить pipeline ─────────────────────────────────────────────────
    try:
        pipeline = FullQAPipeline.get_pipeline(settings, {}, retrievers)
    except Exception as exc:
        logger.error("Kotaemon API: failed to build pipeline: %s", exc)
        raise HTTPException(status_code=500, detail=f"Pipeline init error: {exc}")

    # ── 5. Запустить stream, собрать ответ ────────────────────────────────────
    answer_parts: list[str] = []
    try:
        for doc in pipeline.stream(body.question, chat_id, history):
            if doc.channel == "chat":
                if doc.content is None:
                    # сигнал «очистить» — сбрасываем накопленное
                    answer_parts.clear()
                else:
                    answer_parts.append(str(doc.content))
    except Exception as exc:
        logger.error("Kotaemon API: pipeline.stream error: %s", exc)
        raise HTTPException(status_code=500, detail=f"Pipeline stream error: {exc}")

    answer_text = "".join(answer_parts).strip()

    # ── 6. Сохранить обновлённую историю ─────────────────────────────────────
    import datetime

    from tzlocal import get_localzone

    updated_messages = history + [[body.question, answer_text]]

    with Session(engine) as session:
        conv = _get_conversation(chat_id, session)
        src = dict(conv.data_source or {})
        src["messages"] = updated_messages
        conv.data_source = src
        conv.date_updated = datetime.datetime.now(get_localzone())
        session.add(conv)
        session.commit()

    return {
        "code": 0,
        "data": {
            "answer": answer_text,
            "session_id": chat_id,
        },
    }


# ── DELETE /chats ──────────────────────────────────────────────────────────────

@router.delete(
    "/chats",
    dependencies=[Depends(_verify_token)],
    summary="Удалить чаты по списку id",
)
def delete_chats(body: DeleteChatsRequest):
    """
    Удаляет одну или несколько записей Conversation из базы.
    Принимает {"ids": ["id1", "id2", ...]}.
    """
    from ktem.db.engine import engine
    from ktem.db.models import Conversation

    deleted = []
    not_found = []

    with Session(engine) as session:
        for cid in body.ids:
            conv = session.exec(
                select(Conversation).where(Conversation.id == cid)
            ).one_or_none()
            if conv is None:
                not_found.append(cid)
            else:
                session.delete(conv)
                deleted.append(cid)
        session.commit()

    if not_found:
        logger.warning("Kotaemon API: chats not found for deletion: %s", not_found)

    return {
        "code": 0,
        "data": {
            "deleted": deleted,
            "not_found": not_found,
        },
    }
