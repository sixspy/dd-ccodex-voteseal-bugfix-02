"""并发双请求夹具：两路同时抢「计票门禁互斥」（duel_tally_skip_q）。

本模块不匹配 pytest 的收集模式，仅供 tests/bug_tally_skip_race.py 挂载。
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor


def duel_tally_skip_q(client, proposal_id: int, headers: dict) -> list:
    """同一提案并发发起两路计票请求，返回两路响应（顺序不定）。"""

    def fire():
        return client.post(f"/api/proposals/{proposal_id}/tally", headers=headers)

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(fire), pool.submit(fire)]
        return [f.result() for f in futures]
