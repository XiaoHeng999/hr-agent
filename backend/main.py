from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy.exc import SQLAlchemyError

from backend.api import applications, jobs, directory, operations, reports, review
from backend.config import Settings
from backend.database import create_database, initialize_database
from backend.workflows.prepare import recover
from backend.workflows.scheduler import setup


def create_app(settings: Settings | None = None) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        config = settings or Settings()
        app.state.config = config
        if config.email_send_mode == "gmail" and config.mail_source != "gmail":
            raise RuntimeError(
                "External adapters require Gmail intake for live sending"
            )
        scheduler = None
        engine = create_database(config.database_url)
        app.state.engine = engine
        try:
            try:
                initialize_database(engine)
            except SQLAlchemyError:
                # Keep the health endpoint available for database diagnostics.
                app.state.database_ready = False
            else:
                app.state.database_ready = True
                app.state.intake, scheduler = setup(engine, config)
                recover(engine)
                scheduler.start()
            yield
        finally:
            if scheduler and scheduler.running:
                scheduler.shutdown(wait=True)
                if config.ai_provider in {"openai", "deepseek"}:
                    app.state.intake.model.client.close()
            engine.dispose()

    app = FastAPI(title="VAUX Talent OS", lifespan=lifespan)
    app.include_router(operations.router)
    app.include_router(applications.router)
    app.include_router(reports.router)
    app.include_router(directory.router)
    app.include_router(review.router)
    app.include_router(jobs.router)
    app.mount(
        "/static",
        StaticFiles(directory=Path(__file__).parent / "static"),
        name="static",
    )

    @app.middleware("http")
    async def protect(request, call_next):
        origin = request.headers.get("origin")
        if request.url.hostname not in {
            "127.0.0.1",
            "localhost",
            "testserver",
            "::1",
        } or (
            request.method not in ("GET", "HEAD")
            and (
                (origin and origin != str(request.base_url).rstrip("/"))
                or request.headers.get("sec-fetch-site")
                not in (None, "same-origin", "none")
            )
        ):
            return JSONResponse({"detail": "invalid_origin"}, 403)
        if not request.app.state.database_ready and request.url.path != "/health":
            return JSONResponse({"detail": "database_unavailable"}, 503)
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        if request.url.path.startswith(
            ("/jobs", "/applications", "/reports", "/candidates", "/usage", "/intake")
        ):
            response.headers["Content-Security-Policy"] = (
                "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
            )
        return response

    return app


app = create_app()
