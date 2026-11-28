"""计票消缺复现夹具：法定人数页把错误通过当成已过会假绿（红测二号）。

失败测乙：法定人数页须拆穿「已 passed 但未达法定人数」的假绿，
标出记录状态与核验状态不一致，不得把它当成已过会。
"""
from __future__ import annotations

from tally_support import insert_wrong_passed_proposal, login


def test_quorum_preview_flags_fake_green(client):
    """低出席却被标 passed 的提案，法定页须显示核验失败而非假绿。"""
    h = login(client)
    pid, code = insert_wrong_passed_proposal(yes=500)

    r = client.get(f"/api/quorum/preview/{pid}", headers=h)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["quorum_reached"] is False
    assert body["would_pass"] is False
    assert body["recorded_status"] == "passed"
    assert body["verified_status"] == "failed"
    assert body["status_consistent"] is False


def test_quorum_matrix_flags_fake_green(client):
    """议事会法定矩阵同样不得把错误通过渲染成已过会。"""
    h = login(client)
    pid, code = insert_wrong_passed_proposal(yes=400)

    r = client.get("/api/quorum/council/1/matrix", headers=h)
    assert r.status_code == 200, r.text
    item = next(x for x in r.json()["items"] if x["proposal_id"] == pid)
    assert item["quorum_reached"] is False
    assert item["would_pass"] is False
    assert item["recorded_status"] == "passed"
    assert item["status_consistent"] is False


def test_proposal_detail_exposes_gate_consistency(client):
    """提案详情须带出门禁核验结论，供提案页与治理页联查。"""
    h = login(client)
    pid, code = insert_wrong_passed_proposal(yes=600)

    r = client.get(f"/api/proposals/{pid}", headers=h)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "passed"
    assert body["status_consistent"] is False
    assert body["verified_status"] == "failed"
