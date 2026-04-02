"""
Kotaemon — Gradio UI + REST API в одном процессе
=================================================
Один App(), один vector store, один LLM — всё шарится.

Запуск:
    uvicorn combined_app:app --host 0.0.0.0 --port 7860
"""

import os

import gradio as gr
from fastapi import FastAPI
from theflow.settings import settings as flowsettings

# ── GRADIO_TEMP_DIR ────────────────────────────────────────────────────────────
KH_APP_DATA_DIR = getattr(flowsettings, "KH_APP_DATA_DIR", ".")
GRADIO_TEMP_DIR = os.getenv("GRADIO_TEMP_DIR", None)
if GRADIO_TEMP_DIR is None:
    GRADIO_TEMP_DIR = os.path.join(KH_APP_DATA_DIR, "gradio_tmp")
    os.environ["GRADIO_TEMP_DIR"] = GRADIO_TEMP_DIR

# ── Инициализация Kotaemon App (один раз для всего) ───────────────────────────
from ktem.main import App  # noqa: E402

print("Initialising Kotaemon App...")
kotaemon_app = App()
demo = kotaemon_app.make()
print("Kotaemon App ready.")

# ── FastAPI ────────────────────────────────────────────────────────────────────
app = FastAPI(
    title="Kotaemon REST API",
    description="RAG API поверх Kotaemon.",
    version="1.0.0",
    docs_url="/api/docs",
    redoc_url="/api/redoc",
    openapi_url="/api/openapi.json",
)

# ── Наш роутер (использует тот же kotaemon_app) ───────────────────────────────
from ktem_api_router import router as api_router  # noqa: E402
from ktem_api_router import set_kotaemon_app  # noqa: E402

set_kotaemon_app(kotaemon_app)
app.include_router(api_router, prefix="/api/v1")

# ── Монтируем Gradio UI на / ───────────────────────────────────────────────────
app = gr.mount_gradio_app(
    app,
    demo,
    path="/",
    allowed_paths=[
        "libs/ktem/ktem/assets",
        GRADIO_TEMP_DIR,
    ],
)
