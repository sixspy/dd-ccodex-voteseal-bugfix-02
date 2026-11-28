"""计票消缺复现夹具：低出席 tally 仍 passed（红测一号）。

失败测甲：未达法定人数时计票不得落正式 passed；须落 failed，
且不得为入队时锁打开通道。计票门禁须与状态写入同事务留证。
"""
from __future__ import annotations

import time

import pytest

import db as dbmod
from tally_support import login, make_voting_proposal, unique_code


def test_low_turnout_tally_must_fail_not_pass(client):
    """低出席（未达法定人数）不得 passed，须 failed。"""
    h = login(client)
    # 议会 1：quorum_bps=4000，快照 1 总算力 3200 → 法定门槛 1280。
    pid, code = make_voting_proposal(client, h, yes=500, no=0, abstain=0, close=True)

    r = client.post(f"/api/proposals/{pid}/tally", headers=h)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] != "passed", "未达法定人数不得落正式 passed"
    assert body["status"] == "failed", "未达法定人数须走 failed"


def test_low_turnout_tally_leaves_quorum_evidence(client):
    """法定门禁证据须与状态写入同事务落表，供入队与审计联查。"""
    h = login(client)
    pid, code = make_voting_proposal(client, h, yes=400, no=0, abstain=0, close=True)

    r = client.post(f"/api/proposals/{pid}/tally", headers=h)
    assert r.status_code == 200, r.text

    with dbmod.connect() as conn:
        prop = conn.execute("SELECT * FROM proposals WHERE id=?", (pid,)).fetchone()
        gate = conn.execute(
            "SELECT * FROM tally_gates WHERE proposal_id=? ORDER BY id DESC", (pid,)
        ).fetchone()
    assert gate is not None, "计票须留下法定人数门禁证据"
    assert gate["reached"] == 0
    assert gate["status_written"] == prop["status"] == "failed"
    assert gate["quorum_bps"] == 4000
    assert gate["total_power"] == 3200


def test_low_turnout_cannot_open_timelock(client):
    """错误通过不得打开时锁：低出席提案入队须 409。"""
    h = login(client)
    pid, code = make_voting_proposal(client, h, yes=300, no=0, abstain=0, close=True)

    r = client.post(f"/api/proposals/{pid}/tally", headers=h)
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "failed"

    qcode = unique_code("TL")
    r = client.post(
        "/api/timelock/enqueue",
        headers=h,
        json={"code": qcode, "proposal_id": pid, "note": "低出席"},
    )
    assert r.status_code == 409, "未达法定人数不得入队时锁"
    with dbmod.connect() as conn:
        queued = conn.execute(
            "SELECT 1 FROM timelock_queue WHERE proposal_id=?", (pid,)
        ).fetchone()
    assert queued is None
