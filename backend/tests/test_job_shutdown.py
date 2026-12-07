"""Lifespan shutdown must never join job workers on the event loop.

A chat-turn worker blocks in ``ChatTurnEngine.run()`` waiting on a coroutine
it submitted to the app loop. Joining that worker from the loop thread stalls
shutdown for the full join timeout and then closes the checkpointer and loop
under the still-live turn (the aiosqlite worker posts to a closed loop). The
lifespan therefore waits for the runner off-loop.
"""

import asyncio
from pathlib import Path

from fastapi.testclient import TestClient

from app.core.config import Settings
from app.main import create_app


def test_lifespan_stops_job_runner_off_the_event_loop(tmp_path: Path) -> None:
    app = create_app(
        Settings(
            data_dir=tmp_path,
            config_dir=tmp_path / "config",
            spa_dist=tmp_path / "no-spa",
            log_level="WARNING",
            app_env="test",
        )
    )
    observed: dict[str, bool] = {}
    stop = app.state.jobs.stop

    def recording_stop(*args: object, **kwargs: object) -> None:
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            observed["off_loop"] = True
        else:
            observed["off_loop"] = False
        stop(*args, **kwargs)

    app.state.jobs.stop = recording_stop

    with TestClient(app):
        pass

    assert observed == {"off_loop": True}
