from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.sessions import SessionMiddleware

from app.api.auth import router as auth_router
from app.api.jobs import router as jobs_router
from app.api.library import router as library_router
from app.api.pdf import router as pdf_router
from app.api.sections import router as sections_router
from app.api.setlists import router as setlists_router
from app.models import setlist as _setlist_models  # noqa: F401
from app.api.routes import router
from app.core.config import settings
from app.core.database import engine, ensure_schema
from app.models import Track  # noqa: F401


@asynccontextmanager
async def lifespan(_: FastAPI):
    ensure_schema()
    yield


app = FastAPI(title="TabFlow MIR Pipeline", lifespan=lifespan)
app.add_middleware(
    SessionMiddleware,
    secret_key=settings.session_secret,
    https_only=settings.session_https_only,
)
app.include_router(router, prefix="/api")
app.include_router(jobs_router, prefix="/api", tags=["jobs"])
app.include_router(library_router, prefix="/api")
app.include_router(setlists_router, prefix="/api")
app.include_router(sections_router, prefix="/api")
app.include_router(pdf_router, prefix="/api")
app.include_router(auth_router, prefix="/api/auth", tags=["auth"])

STATIC_DIR = Path(__file__).parent / "static"


@app.get("/", include_in_schema=False)
def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
