"""计票消缺复现夹具：两路抢「计票门禁互斥」无锁双成（红测三号）。

争用失败测：同一提案并发两路计票，必须被「计票门禁互斥」锁串行化：
恰一路成功、一路 409；败方零正式改，门禁证据与审计各仅一条。
"""
from __future__ import annotations

import db as dbmod
from duel_tally_skip_q import duel_tally_skip_q
from tally_support import login, make_voting_proposal


def test_concurrent_tally_mutex(client):
    h = login(client)
    pid, code = make_voting_proposal(client, h, yes=300, close=True)

    results = duel_tally_skip_q(client, pid, h)
    codes = sorted(r.status_code for r in results)
    assert codes == [200, 409], [r.text for r in results]

    detail = client.get(f"/api/proposals/{pid}", headers=h).json()
    assert detail["status"] == "failed"

    with dbmod.connect() as conn:
        gates = conn.execute(
            "SELECT COUNT(*) c FROM tally_gates WHERE proposal_id=?", (pid,)
        ).fetchone()["c"]
        audits = conn.execute(
            "SELECT COUNT(*) c FROM audit_logs WHERE action='proposal.tally' AND target=?",
            (code,),
        ).fetchone()["c"]
        locks = conn.execute(
            "SELECT COUNT(*) c FROM resource_locks WHERE resource_key=?",
            (f"tally-gate:{pid}",),
        ).fetchone()["c"]
    assert gates == 1, "门禁证据只允许落一条"
    assert audits == 1, "败方不得写正式计票审计"
    assert locks == 0, "计票完成后须释放门禁锁"
