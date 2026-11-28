"""pytest 公共夹具：每个测试模块使用独立 SQLite 库。"""
from __future__ import annotations

import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("PYTHONPATH", str(ROOT / "backend"))

import db as dbmod  # noqa: E402

from app import app  # noqa: E402


@pytest.fixture(scope="module")
def client(request):
    stem = request.node.path.stem
    dbmod.DB_PATH = ROOT / "data" / f"test_{stem}.db"
    if dbmod.DB_PATH.exists():
        dbmod.DB_PATH.unlink()
    dbmod.init_db()
    with TestClient(app) as c:
        yield c
