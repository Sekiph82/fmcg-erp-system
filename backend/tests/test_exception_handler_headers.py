"""The global HTTPException handler keeps the exception's headers (WWW-Authenticate for step-up, Retry-After). No DB."""
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from app.core.exception_handlers import register_handlers


def test_http_exception_headers_reach_the_client():
    app = FastAPI()
    register_handlers(app)

    @app.get("/x")
    async def x():
        raise HTTPException(401, detail={"code": "step_up_required"},
                            headers={"WWW-Authenticate": 'Bearer error="insufficient_user_authentication", max_age=300'})

    r = TestClient(app).get("/x")
    assert r.status_code == 401 and r.json()["detail"]["code"] == "step_up_required"
    assert r.headers["www-authenticate"] == 'Bearer error="insufficient_user_authentication", max_age=300'
