from contextlib import asynccontextmanager
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from pathlib import Path

from .database import init_db
from .env_loader import load_project_env
from .routers import annotations, assets, data, indicators, jobs, notes, segments, videos

load_project_env()


@asynccontextmanager
async def lifespan(app: FastAPI):
    await init_db()
    yield


app = FastAPI(title="Bar Plot API", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(data.router, prefix="/api")
app.include_router(indicators.router, prefix="/api")
app.include_router(annotations.router, prefix="/api")
app.include_router(assets.router, prefix="/api")
app.include_router(videos.router, prefix="/api")
app.include_router(segments.router, prefix="/api")
app.include_router(notes.router, prefix="/api")
app.include_router(jobs.router, prefix="/api")

# Serve built frontend in production
dist_dir = Path(__file__).parent.parent / "frontend" / "dist"
if dist_dir.exists():
    app.mount("/", StaticFiles(directory=str(dist_dir), html=True), name="frontend")
