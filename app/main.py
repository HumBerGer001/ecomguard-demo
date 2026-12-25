from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app import db, faq, store
from app.api.routes import router
from app.config import STATIC_DIR


@asynccontextmanager
async def lifespan(_app: FastAPI):
    db.init_db()
    faq.load_faq()
    store.load_store()
    yield


app = FastAPI(
    title="EcomGuard Demo · 文玩拍卖电商合规智能审核平台",
    version="1.0.0",
    lifespan=lifespan,
)

app.include_router(router, prefix="/api")
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.get("/")
async def index():
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/health")
async def health():
    return {"status": "ok"}
