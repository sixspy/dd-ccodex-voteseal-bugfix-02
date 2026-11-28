"""提案生命周期。"""
from __future__ import annotations

import sqlite3
import time
import uuid

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from auth import current_user, require_roles
from db import audit, connect, row_to_dict, rows_to_list
from locks import release
from policies import (
    assert_council_active,
    assert_proposal_status,
    assert_snapshot_status,
    gate_verdict,
    quorum_ok,
)

router = APIRouter(prefix="/api/proposals", tags=["proposals"])


class ProposalIn(BaseModel):
    code: str
    council_id: int
    title: str
    body: str
    calldata_digest: str
    note: str = ""


class PublishIn(BaseModel):
    snapshot_id: int
    voting_secs: int = Field(ge=60, default=3600)


@router.get("")
def list_proposals(user=Depends(current_user)):
    with connect() as conn:
        return rows_to_list(conn.execute("SELECT * FROM proposals ORDER BY id DESC").fetchall())


@router.get("/{proposal_id}")
def get_proposal(proposal_id: int, user=Depends(current_user)):
    with connect() as conn:
        row = conn.execute("SELECT * FROM proposals WHERE id=?", (proposal_id,)).fetchone()
        if not row:
            raise HTTPException(404, "提案不存在")
        data = row_to_dict(row)
        data["ballots"] = rows_to_list(
            conn.execute(
                "SELECT * FROM ballots WHERE proposal_id=? ORDER BY id", (proposal_id,)
            ).fetchall()
        )
        data.update(_gate_consistency(conn, row))
        return data


def _gate_consistency(conn: sqlite3.Connection, row) -> dict:
    """核验提案记录状态与法定门禁是否一致，供提案页/治理页联查。"""
    council = conn.execute("SELECT * FROM councils WHERE id=?", (row["council_id"],)).fetchone()
    total = 0.0
    if row["snapshot_id"]:
        snap = conn.execute(
            "SELECT total_power FROM power_snapshots WHERE id=?", (row["snapshot_id"],)
        ).fetchone()
        total = float(snap["total_power"]) if snap else 0.0
    if not council:
        return {"status_consistent": True, "verified_status": row["status"]}
    verdict = gate_verdict(row, total, council["quorum_bps"], council["pass_bps"])
    return {
        "status_consistent": verdict["status_consistent"],
        "verified_status": verdict["verified_status"],
        "quorum_reached": verdict["quorum_reached"],
        "would_pass": verdict["would_pass"],
    }


@router.post("")
def create_proposal(body: ProposalIn, user=Depends(require_roles("admin", "delegate"))):
    with connect() as conn:
        council = conn.execute("SELECT * FROM councils WHERE id=?", (body.council_id,)).fetchone()
        assert_council_active(council)
        if conn.execute("SELECT 1 FROM proposals WHERE code=?", (body.code,)).fetchone():
            raise HTTPException(409, "提案编号已存在")
        cur = conn.execute(
            "INSERT INTO proposals(code,council_id,snapshot_id,title,body,calldata_digest,status,author,created_at,note) "
            "VALUES(?,?,?,?,?,?,?,?,?,?)",
            (
                body.code,
                body.council_id,
                None,
                body.title,
                body.body,
                body.calldata_digest,
                "draft",
                user["username"],
                time.time(),
                body.note,
            ),
        )
        audit(conn, user["username"], "proposal.create", body.code, body.title)
        conn.commit()
        return get_proposal(cur.lastrowid, user)


@router.post("/{proposal_id}/publish")
def publish_proposal(proposal_id: int, body: PublishIn, user=Depends(require_roles("admin", "delegate"))):
    with connect() as conn:
        prop = conn.execute("SELECT * FROM proposals WHERE id=?", (proposal_id,)).fetchone()
        assert_proposal_status(prop, "draft")
        council = conn.execute("SELECT * FROM councils WHERE id=?", (prop["council_id"],)).fetchone()
        assert_council_active(council)
        snap = conn.execute("SELECT * FROM power_snapshots WHERE id=?", (body.snapshot_id,)).fetchone()
        assert_snapshot_status(snap, "frozen")
        if snap["council_id"] != prop["council_id"]:
            raise HTTPException(409, "快照与议事会不匹配")
        now = time.time()
        conn.execute(
            "UPDATE proposals SET status='voting', snapshot_id=?, published_at=?, voting_ends_at=? WHERE id=?",
            (body.snapshot_id, now, now + body.voting_secs, proposal_id),
        )
        audit(conn, user["username"], "proposal.publish", prop["code"], f"snap={body.snapshot_id}")
        conn.commit()
        return get_proposal(proposal_id, user)


@router.post("/{proposal_id}/tally")
def tally_proposal(proposal_id: int, user=Depends(require_roles("admin", "delegate"))):
    key = f"tally-gate:{proposal_id}"
    with connect() as conn:
        # 计票门禁互斥：原子占锁，不因同一持有人而重入；两路并发只允许一路推进，败方零正式改。
        try:
            conn.execute(
                "INSERT INTO resource_locks(resource_key,holder,reason,created_at) VALUES(?,?,?,?)",
                (key, user["username"], "tally-gate", time.time()),
            )
            conn.commit()
        except sqlite3.IntegrityError:
            conn.rollback()
            raise HTTPException(409, "计票门禁互斥：正有另一路计票进行中")
        try:
            prop = conn.execute("SELECT * FROM proposals WHERE id=?", (proposal_id,)).fetchone()
            assert_proposal_status(prop, "voting")
            if prop["voting_ends_at"] and time.time() < prop["voting_ends_at"]:
                raise HTTPException(409, "投票未结束")
            council = conn.execute("SELECT * FROM councils WHERE id=?", (prop["council_id"],)).fetchone()
            snap = conn.execute(
                "SELECT * FROM power_snapshots WHERE id=?", (prop["snapshot_id"],)
            ).fetchone()
            total = float(snap["total_power"]) if snap else 0.0
            reached, passed = quorum_ok(
                prop["yes_power"],
                prop["no_power"],
                prop["abstain_power"],
                total,
                council["quorum_bps"],
                council["pass_bps"],
            )
            # 计票跳法定修复：跳过法定人数不得标通过，未达则一律 failed。
            status = "passed" if (reached and passed) else "failed"
            # 法定门禁与状态写入同事务落表，供入队与审计联查对齐。
            conn.execute(
                "UPDATE proposals SET status=? WHERE id=?", (status, proposal_id)
            )
            conn.execute(
                "INSERT INTO tally_gates(code,proposal_id,council_id,actor,yes_power,no_power,abstain_power,"
                "cast_power,total_power,quorum_bps,pass_bps,reached,would_pass,status_written,verdict,created_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    f"GATE-{uuid.uuid4().hex[:12]}",
                    proposal_id,
                    council["id"],
                    user["username"],
                    prop["yes_power"],
                    prop["no_power"],
                    prop["abstain_power"],
                    prop["yes_power"] + prop["no_power"] + prop["abstain_power"],
                    total,
                    council["quorum_bps"],
                    council["pass_bps"],
                    1 if reached else 0,
                    1 if passed else 0,
                    status,
                    status,
                    time.time(),
                ),
            )
            detail = f"门禁 reached={int(reached)} pass={int(passed)} status={status}"
            audit(conn, user["username"], "proposal.tally", prop["code"], detail)
            conn.commit()
        except Exception:
            # 甲路径：门禁未过或中途异常，计票整笔回滚，不得留下任何正式 passed。
            conn.rollback()
            raise
        finally:
            release(conn, key, user["username"])
            conn.commit()
        return get_proposal(proposal_id, user)


@router.post("/{proposal_id}/cancel")
def cancel_proposal(proposal_id: int, user=Depends(require_roles("admin", "guardian"))):
    with connect() as conn:
        prop = conn.execute("SELECT * FROM proposals WHERE id=?", (proposal_id,)).fetchone()
        assert_proposal_status(prop, "draft", "published", "voting")
        conn.execute("UPDATE proposals SET status='cancelled' WHERE id=?", (proposal_id,))
        audit(conn, user["username"], "proposal.cancel", prop["code"], "取消")
        conn.commit()
        return get_proposal(proposal_id, user)
