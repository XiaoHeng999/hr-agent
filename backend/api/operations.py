from fastapi import APIRouter, Request, Response, status
from sqlalchemy.exc import SQLAlchemyError

from backend.database import check_database

router = APIRouter()


@router.get("/health", responses={503: {"description": "Database unavailable"}})
def health(request: Request, response: Response) -> dict[str, str]:
    try:
        if not request.app.state.database_ready:
            raise SQLAlchemyError("Database initialization failed")
        check_database(request.app.state.engine)
    except SQLAlchemyError:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
        return {"status": "error", "database": "unavailable"}
    return {"status": "ok", "database": "ok"}


@router.post("/sync")
def sync(request: Request, response: Response):
    result = request.app.state.intake.sync()
    if "error" in result:
        response.status_code = 503
        if result["error"] == "label_missing":
            result["detail"] = "找不到 Gmail 招聘标签，请核对 GMAIL_LABEL 并给测试邮件添加该标签。"
        else:
            result["detail"] = "暂时无法读取邮箱，请检查网络和授权后重新同步。"
    elif result.get("busy"):
        response.status_code = 409
    return result
