"""M52 gate: a malformed id in a path is a 422 client error, not a 500 (persona run found GET /marketing/trade-spend/[id] -> 500)."""
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.exc import DBAPIError

from app.core.exception_handlers import register_handlers


def test_invalid_uuid_from_the_database_is_a_422():
    app = FastAPI()
    register_handlers(app)

    @app.get("/thing/{tid}")
    async def thing(tid: str):
        raise DBAPIError("SELECT", {}, Exception(f"invalid input for query argument $1: '{tid}' (invalid UUID '{tid}': length must be between 32..36)"))

    r = TestClient(app, raise_server_exceptions=False).get("/thing/[id]")
    assert r.status_code == 422
    assert r.json()["code"] == "invalid_identifier"
