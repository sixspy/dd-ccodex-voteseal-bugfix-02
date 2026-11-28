"""计票消缺复现夹具的公共设施（不匹配 pytest 收集模式）。

- 统一构造「已截止投票」的提案，稳定复现「低出席 tally 仍 passed」。
- 统一直接落一条「已 passed 但未达法定人数」的坏数据，用于法定页假绿复现。
"""
from __future__ import annotations

import time
import uuid

from fastapi.testclient import TestClient

import db as dbmod


def login(client: TestClient, username: str = "admin", password: str = "admin123") -> dict:
    r = client.post("/api/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


def unique_code(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:8]}"


def make_voting_proposal(
    client: TestClient,
    headers: dict,
    *,
    yes: float,
    no: float = 0.0,
    abstain: float = 0.0,
    council_id: int = 1,
    snapshot_id: int = 1,
    close: bool = True,
) -> tuple[int, str]:
    """建案并公示，再把票面聚合写到目标值；close=True 表示投票窗已截止。"""
    code = unique_code("PROP-T")
    r = client.post(
        "/api/proposals",
        headers=headers,
        json={
            "code": code,
            "council_id": council_id,
            "title": "计票夹具提案",
            "body": "夹具",
            "calldata_digest": "cd_fixture",
        },
    )
    assert r.status_code == 200, r.text
    pid = r.json()["id"]
    r = client.post(
        f"/api/proposals/{pid}/publish",
        headers=headers,
        json={"snapshot_id": snapshot_id, "voting_secs": 60},
    )
    assert r.status_code == 200, r.text
    ends_at = time.time() - 5 if close else time.time() + 60
    with dbmod.connect() as conn:
        conn.execute(
            "UPDATE proposals SET yes_power=?, no_power=?, abstain_power=?, voting_ends_at=? WHERE id=?",
            (yes, no, abstain, ends_at, pid),
        )
        conn.commit()
    return pid, code


def insert_wrong_passed_proposal(
    *,
    yes: float,
    no: float = 0.0,
    abstain: float = 0.0,
    council_id: int = 1,
    snapshot_id: int = 1,
) -> tuple[int, str]:
    """直接落一条「已 passed 但未达法定人数」的坏数据（模拟历史错误通过）。"""
    code = unique_code("PROP-FAKE")
    now = time.time()
    with dbmod.connect() as conn:
        cur = conn.execute(
            "INSERT INTO proposals(code,council_id,snapshot_id,title,body,calldata_digest,status,author,"
            "yes_power,no_power,abstain_power,published_at,voting_ends_at,created_at,note) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                code,
                council_id,
                snapshot_id,
                "错误通过坏数据",
                "假绿复现",
                "cd_fake",
                "passed",
                "admin",
                yes,
                no,
                abstain,
                now - 120,
                now - 60,
                now - 200,
                "",
            ),
        )
        pid = cur.lastrowid
        conn.commit()
    return pid, code
