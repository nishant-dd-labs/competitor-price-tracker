"""Fixtures: a private storefront and private output paths for every test."""

import socket
import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path

import httpx
import pytest
import uvicorn
from fastapi import Request

from mock_store.server import create_app
from price_tracker.config import Settings


@dataclass
class Storefront:
    """A running mock store and the paths it was asked for."""

    url: str
    requested_paths: list[str] = field(default_factory=list)

    def mutate(self, *changes: dict) -> None:
        httpx.post(f"{self.url}/admin/mutate", json=list(changes)).raise_for_status()


@pytest.fixture
def store() -> Iterator[Storefront]:
    listener = socket.create_server(("127.0.0.1", 0))
    storefront = Storefront(url=f"http://127.0.0.1:{listener.getsockname()[1]}")
    app = create_app()

    @app.middleware("http")
    async def remember_path(request: Request, call_next):
        storefront.requested_paths.append(request.url.path)
        return await call_next(request)

    server = uvicorn.Server(uvicorn.Config(app, log_level="error"))
    thread = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
    thread.start()
    deadline = time.monotonic() + 10
    while not server.started:
        if time.monotonic() > deadline:
            raise RuntimeError("The mock store did not start")
        time.sleep(0.01)
    yield storefront
    server.should_exit = True
    thread.join(timeout=10)


@pytest.fixture
def make_settings(store: Storefront, tmp_path: Path) -> Callable[..., Settings]:
    def build(path: str = "/") -> Settings:
        return Settings(
            _env_file=None,
            mode="mock",
            target_url=f"{store.url}{path}",
            drop_threshold_pct="5.0",
            min_delay_seconds=0,
            max_delay_seconds=0,
            retry_backoff_seconds=0,
            database_path=tmp_path / "history.db",
            output_dir=tmp_path / "output",
        )

    return build
