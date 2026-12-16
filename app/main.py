import logging
import os
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from .auth import hash_password
from .database import Base, SessionLocal, engine, migrate_database
from .models import User
from .routes.auth_routes import router as auth_router
from .routes.issue_routes import router as issue_router


APP_DIR = Path(__file__).resolve().parent
UPLOAD_DIR = APP_DIR / "uploads"
STATIC_DIR = APP_DIR / "static"
templates = Jinja2Templates(directory=str(APP_DIR / "templates"))
logger = logging.getLogger("civictrack")


@asynccontextmanager
async def lifespan(_: FastAPI):
    Base.metadata.create_all(bind=engine)
    migrate_database()
    db = SessionLocal()
    try:
        admin_email = os.getenv("ADMIN_EMAIL", "admin@civictrack.com").strip().lower()
        admin_password = os.getenv("ADMIN_PASSWORD", "admin123")
        admin = db.query(User).filter(User.email == admin_email).first()
        if admin is None:
            db.add(
                User(
                    name="CivicTrack Admin",
                    email=admin_email,
                    password_hash=hash_password(admin_password),
                    role="admin",
                )
            )
            db.commit()
        logger.info("CivicTrack database is ready.")
    except Exception:
        db.rollback()
        logger.exception("Could not initialize CivicTrack database.")
        raise
    finally:
        db.close()
    yield


app = FastAPI(title="CivicTrack", description="A community-powered civic issue tracker", lifespan=lifespan)
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
app.mount("/uploads", StaticFiles(directory=str(UPLOAD_DIR)), name="uploads")
app.include_router(auth_router)
app.include_router(issue_router)


@app.exception_handler(404)
async def not_found(request: Request, _exception):
    return templates.TemplateResponse(
        request=request,
        name="error.html",
        context={"user": None, "title": "Page not found", "message": "We couldn't find that page."},
        status_code=404,
    )


@app.exception_handler(500)
async def server_error(request: Request, _exception):
    logger.error(
        "Unhandled server error for %s",
        request.url.path,
        exc_info=(type(_exception), _exception, _exception.__traceback__),
    )
    return templates.TemplateResponse(
        request=request,
        name="error.html",
        context={
            "user": None,
            "title": "Something went wrong",
            "message": "Please try again. If the problem continues, contact your administrator.",
        },
        status_code=500,
    )
