"""The fixture-entered TestClient survives a redundant ``with client:``.

Many tests wrap the ``client`` fixture in ``with client:`` even though the
fixture already entered it. Stock Starlette TestClient overwrites its
``exit_stack`` on re-entry, so the inner exit tears down the inner portal and
lifespan while dropping the outer stack (portal + lifespan + checkpointer) to
be GC-closed later on a dead loop.
"""

from typing import cast

from fastapi import FastAPI
from fastapi.testclient import TestClient


def test_nested_with_client_keeps_the_fixture_lifespan(client: TestClient) -> None:
    app = cast(FastAPI, client.app)
    checkpointer = app.state.checkpointer

    with client:
        assert client.get("/api/v1/health").status_code == 200

    # The fixture still owns the one lifespan: its checkpointer was not
    # replaced/closed by the nested block, and the app is still serving.
    assert app.state.checkpointer is checkpointer
    assert client.get("/api/v1/health").status_code == 200
