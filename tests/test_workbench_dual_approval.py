"""Phase 7B Task 3: 2 人承認回付ワークフロー（Maker-Checker 職務分掌・回付中ロック・不変承認版）のテスト。"""

from __future__ import annotations

import base64
import hashlib
import hmac
import io
import json
import os
import re
import sqlite3
import zipfile
from datetime import timedelta
from urllib.parse import parse_qs, urlsplit

import pytest
from docx import Document as DocxDocument
from docx.oxml import parse_xml
from docx.oxml.ns import nsdecls
from fastapi.testclient import TestClient

from src import workbench_approval_flow, workbench_store
from src.domain_packs import reset_domain_pack_cache
from src.main import app
from src.workbench import ReviewCase, clear_workbench_store, verify_approval_chain
from src.workbench_store import reset_store_backend_cache

_DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
_TENANT = "11111111-2222-3333-4444-555555555555"
_CREATOR_OID = "aaaaaaaa-0000-0000-0000-000000000001"
_REVIEWER_OID = "bbbbbbbb-0000-0000-0000-000000000002"
_DOC = "# 顧客提案書\nAzure AI Foundry を導入します。\n推論費を必ず40%削減します。\n運用は担当チームが実施します。"


@pytest.fixture(autouse=True)
def _reset_state(tmp_path, monkeypatch):
    monkeypatch.setenv("WORKBENCH_DISABLE_COSMOS", "1")
    monkeypatch.setenv("WORKBENCH_DB_PATH", str(tmp_path / "workbench_dual.db"))
    for name in (
        "WORKBENCH_BLOB_STORAGE_ACCOUNT_URL",
        "WORKBENCH_AUDIT_HMAC_KEY",
        "WORKBENCH_REQUIRE_DUAL_APPROVAL",
        "WORKBENCH_APPROVAL_TRIGGER_URL",
        "WORKBENCH_PUBLIC_BASE_URL",
        "PUBLIC_APP_BASE_URL",
        "TRUST_AUTH_HEADER_CLAIMS",
        "REQUIRE_AUTHENTICATED_OWNER",
        # 開発端末の .env の Entra テナントでテスト用トークン（固定 tid）を tenant 不一致として拒否しない
        "ENTRA_TENANT_ID",
        "AZURE_TENANT_ID",
    ):
        monkeypatch.delenv(name, raising=False)
    reset_store_backend_cache()
    clear_workbench_store()
    reset_domain_pack_cache()
    limiter = app.state.limiter
    was_enabled = limiter.enabled
    limiter.enabled = False
    yield
    limiter.enabled = was_enabled
    clear_workbench_store()
    reset_domain_pack_cache()
    reset_store_backend_cache()


def _bearer(oid: str, *, tid: str = _TENANT, upn: str = "") -> dict[str, str]:
    def _segment(data: dict[str, object]) -> str:
        return base64.urlsafe_b64encode(json.dumps(data).encode()).decode().rstrip("=")

    claims = {"oid": oid, "tid": tid, "preferred_username": upn or f"{oid[:8]}@contoso.example"}
    return {"Authorization": f"Bearer {_segment({'alg': 'none'})}.{_segment(claims)}.signature"}


def _token_from(url: str) -> tuple[str, str]:
    parts = urlsplit(url)
    case_id = parse_qs(parts.query)["review_case_id"][0]
    assert parts.fragment.startswith("reviewer_token=")
    return case_id, parts.fragment.removeprefix("reviewer_token=")


def _applied_case(client: TestClient, *, headers: dict[str, str] | None = None, document: str = _DOC) -> dict:
    """PROP-001 だけを採用・局所適用した案件（PROP-003 等の High は未対応のまま残る場合がある）。"""
    case = client.post(
        "/api/workbench/cases",
        json={"domain_id": "proposal_review", "title": "回付テスト", "document": document, "enable_llm_review": False},
        headers=headers or {},
    ).json()["case"]
    prop = [f["finding_id"] for f in case["findings"] if f["rule_id"] == "PROP-001"]
    decided = client.post(
        f"/api/workbench/cases/{case['case_id']}/findings/bulk-decision",
        json={"finding_ids": prop, "decision": "accepted", "expected_revision": case["revision"]},
        headers=headers or {},
    ).json()["case"]
    applied = client.post(
        f"/api/workbench/cases/{case['case_id']}/apply",
        json={"expected_revision": decided["revision"]},
        headers=headers or {},
    )
    assert applied.status_code == 200, applied.text
    return applied.json()["case"]


def _request(client: TestClient, case: dict, *, headers: dict[str, str] | None = None, **body) -> dict:
    resp = client.post(
        f"/api/workbench/cases/{case['case_id']}/request-approval",
        json={"expected_revision": case["revision"], "requester_name": "作成者 山田", **body},
        headers=headers or {},
    )
    assert resp.status_code == 200, resp.text
    return resp.json()


def _portal(client: TestClient, case_id: str, token: str | None, headers: dict[str, str] | None = None):
    merged = {**(headers or {})}
    if token is not None:
        merged["X-Reviewer-Token"] = token
    return client.get(f"/api/workbench/cases/{case_id}/review-portal", headers=merged)


def _decide(client: TestClient, case_id: str, token: str, headers: dict[str, str] | None = None, **body):
    return client.post(
        f"/api/workbench/cases/{case_id}/review-portal/decision",
        json=body,
        headers={"X-Reviewer-Token": token, **(headers or {})},
    )


def _owner_of(tmp_path, case_id: str) -> str:
    with sqlite3.connect(tmp_path / "workbench_dual.db") as conn:
        return conn.execute("SELECT owner_id FROM workbench_cases WHERE case_id = ?", (case_id,)).fetchone()[0]


def _approved_artifact_slots(tmp_path, case_id: str) -> list[str]:
    with sqlite3.connect(tmp_path / "workbench_dual.db") as conn:
        rows = conn.execute(
            "SELECT slot FROM workbench_slot_binaries WHERE case_id = ? AND slot LIKE 'approved_artifact%'", (case_id,)
        ).fetchall()
    return sorted(row[0] for row in rows)


def _rev_slot_re(generation: int, raw: bytes) -> str:
    return rf"rev-{generation}-{hashlib.sha256(raw).hexdigest()[:8]}:[0-9a-f]{{12}}"


def _docx(paragraphs: list[str], *, tracked_insert: str | None = None) -> bytes:
    doc = DocxDocument()
    for text in paragraphs:
        doc.add_paragraph(text)
    if tracked_insert:
        doc.paragraphs[-1]._p.append(
            parse_xml(f'<w:ins {nsdecls("w")} w:id="7" w:author="editor"><w:r><w:t>{tracked_insert}</w:t></w:r></w:ins>')
        )
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


class TestLocalDemoMakerChecker:
    def test_request_locks_case_portal_requires_header_and_demo_reviewer_must_differ(self, tmp_path) -> None:
        client = TestClient(app)
        case = _applied_case(client)
        missing_ack = client.post(
            f"/api/workbench/cases/{case['case_id']}/request-approval",
            json={"expected_revision": case["revision"]},
        )
        assert missing_ack.status_code == 400 and "重大指摘" in missing_ack.json()["error"]

        body = _request(client, case, acknowledge_open_high=True, request_comment="PROP-003 は顧客合意済み")
        assert body["delivery_mode"] == "manual"
        case_id, token = _token_from(body["review_portal_url"])
        assert body["review_portal_url"].startswith("http://testserver/?review_case_id=")
        assert case_id == case["case_id"] and len(token) >= 43
        pending = body["case"]
        assert pending["status"] == "pending_review"
        request_public = pending["review_request"]
        assert "reviewer_token_sha256" not in request_public and "requested_by_id" not in request_public
        assert request_public["expired"] is False and request_public["round_trip_count"] == 1
        assert request_public["created_by_auth_mode"] == "local_demo" and request_public["requested_by_name"] == "作成者 山田"
        assert request_public["submitted_revision"] == pending["revision"]

        token_sha = hashlib.sha256(token.encode()).hexdigest()
        with sqlite3.connect(tmp_path / "workbench_dual.db") as conn:
            stored = conn.execute("SELECT token_sha256, case_id FROM workbench_review_tokens").fetchall()
            payload_json = conn.execute("SELECT payload_json FROM workbench_cases WHERE case_id = ?", (case_id,)).fetchone()[0]
        assert stored == [(token_sha, case_id)]
        assert token not in payload_json and token_sha in payload_json

        assert _portal(client, case_id, None).status_code == 401
        query_only = client.get(f"/api/workbench/cases/{case_id}/review-portal?reviewer_token={token}")
        assert query_only.status_code == 401 and query_only.json()["code"] == "REVIEWER_TOKEN_REQUIRED"
        wrong = _portal(client, case_id, "x" * 43)
        assert wrong.status_code == 404 and wrong.json()["code"] == "REVIEW_LINK_NOT_FOUND"
        other_case = _portal(client, "0" * 16, token)
        assert other_case.status_code == 404
        portal = _portal(client, case_id, token)
        assert portal.status_code == 200
        assert portal.headers["Cache-Control"] == "no-store"
        portal_body = portal.json()
        assert portal_body["requires_entra_auth"] is False and portal_body["open_high_count"] >= 1
        assert portal_body["office_exception_count"] == 0
        assert portal_body["case"]["status"] == "pending_review" and "owner_id" not in portal_body["case"]

        same_name = _decide(client, case_id, token, decision="approve", reviewer_name="作成者　山田", acknowledge_open_high=True, comment="ok")
        assert same_name.status_code == 403 and same_name.json()["code"] == "SELF_APPROVAL_FORBIDDEN"
        anonymous = _decide(client, case_id, token, decision="approve", acknowledge_open_high=True, comment="ok")
        assert anonymous.status_code == 400 and anonymous.json()["code"] == "REVIEWER_NAME_REQUIRED"

    def test_pending_review_locks_every_mutation_until_withdrawn(self) -> None:
        client = TestClient(app)
        case = _applied_case(client)
        pending = _request(client, case, acknowledge_open_high=True, request_comment="確認済み")["case"]
        cid, rev = pending["case_id"], pending["revision"]
        finding_id = pending["findings"][0]["finding_id"]
        attempts = {
            "patch": client.patch(f"/api/workbench/cases/{cid}/findings/{finding_id}", json={"decision": "rejected", "expected_revision": rev}),
            "bulk": client.post(f"/api/workbench/cases/{cid}/findings/bulk-decision", json={"finding_ids": [finding_id], "decision": "rejected", "expected_revision": rev}),
            "apply": client.post(f"/api/workbench/cases/{cid}/apply", json={"expected_revision": rev}),
            "review": client.post(f"/api/workbench/cases/{cid}/review", json={"expected_revision": rev}),
            "recheck": client.post(f"/api/workbench/cases/{cid}/review", json={"expected_revision": rev, "target_source": "revised"}),
            "master": client.post(
                f"/api/workbench/cases/{cid}/master-data",
                files={"master_file": ("m.csv", "商品名,単価\n顧客提案書テスト,100\n".encode(), "text/csv")},
            ),
            "revision": client.post(
                f"/api/workbench/cases/{cid}/upload-revision",
                files={"file": ("v2.txt", "Microsoft Foundry を導入します。".encode(), "text/plain")},
            ),
            "approve": client.post(
                f"/api/workbench/cases/{cid}/approve",
                json={"approver_name": "部長", "approval_comment": "x", "acknowledge_open_high": True, "expected_revision": rev},
            ),
            "request_again": client.post(f"/api/workbench/cases/{cid}/request-approval", json={"expected_revision": rev}),
            "delete": client.delete(f"/api/workbench/cases/{cid}"),
        }
        for name, resp in attempts.items():
            assert resp.status_code == 409, (name, resp.status_code, resp.text)
            assert resp.json()["code"] == "CASE_LOCKED_PENDING_REVIEW", name
            assert "CASE_LOCKED_PENDING_REVIEW" in resp.json()["error"], name
        assert client.get(f"/api/workbench/cases/{cid}").json()["case"]["revision"] == rev

    def test_withdraw_revokes_link_and_unlocks_editing(self) -> None:
        client = TestClient(app)
        case = _applied_case(client)
        body = _request(client, case, acknowledge_open_high=True, request_comment="確認済み")
        case_id, token = _token_from(body["review_portal_url"])
        not_pending = client.post(f"/api/workbench/cases/{case_id}/withdraw-approval", json={"expected_revision": body["case"]["revision"] - 1})
        assert not_pending.status_code == 409
        withdrawn = client.post(f"/api/workbench/cases/{case_id}/withdraw-approval", json={"expected_revision": body["case"]["revision"]})
        assert withdrawn.status_code == 200
        restored = withdrawn.json()["case"]
        assert restored["status"] == "applied" and restored["review_request"] is None
        assert restored["revision"] == body["case"]["revision"] + 1
        assert _portal(client, case_id, token).status_code == 404
        assert client.post(f"/api/workbench/cases/{case_id}/withdraw-approval").status_code == 400
        edited = client.patch(
            f"/api/workbench/cases/{case_id}/findings/{restored['findings'][0]['finding_id']}",
            json={"decision": "rejected", "expected_revision": restored["revision"]},
        )
        assert edited.status_code == 200

    def test_expired_link_returns_410(self, monkeypatch) -> None:
        monkeypatch.setattr(workbench_approval_flow, "REVIEW_TOKEN_TTL", timedelta(seconds=-1))
        client = TestClient(app)
        case = _applied_case(client)
        body = _request(client, case, acknowledge_open_high=True, request_comment="確認済み")
        assert body["case"]["review_request"]["expired"] is True
        case_id, token = _token_from(body["review_portal_url"])
        expired = _portal(client, case_id, token)
        assert expired.status_code == 410 and expired.json()["code"] == "REVIEW_TOKEN_EXPIRED"
        decision = _decide(client, case_id, token, decision="return", reviewer_name="承認者", comment="x")
        assert decision.status_code == 410

    def test_reviewer_must_reacknowledge_open_high_then_immutable_artifact_is_exported_and_verified(self) -> None:
        client = TestClient(app)
        case = _applied_case(client)
        body = _request(client, case, acknowledge_open_high=True, request_comment="PROP-003 は顧客合意済み")
        case_id, token = _token_from(body["review_portal_url"])

        no_ack = _decide(client, case_id, token, decision="approve", reviewer_name="審査部 佐藤")
        assert no_ack.status_code == 400 and "重大指摘" in no_ack.json()["error"]
        no_comment = _decide(client, case_id, token, decision="approve", reviewer_name="審査部 佐藤", acknowledge_open_high=True)
        assert no_comment.status_code == 400 and "承認者の確認理由コメント" in no_comment.json()["error"]
        approved = _decide(
            client, case_id, token, decision="approve", reviewer_name="審査部 佐藤", acknowledge_open_high=True,
            comment="PROP-003 は顧客合意書で確認",
        )
        assert approved.status_code == 200, approved.text
        result = approved.json()["case"]
        assert result["status"] == "approved" and result["review_request"] is None
        record = result["approval_history"][-1]
        assert record["approver_auth_mode"] == "reviewer_link_demo" and record["approver_name"] == "審査部 佐藤"
        assert record["hash_version"] == 4 and record["approved_artifact_sha256"] == result["approved_artifact_sha256"]
        assert result["approval_chain_valid"] is True
        assert [d["decision"] for d in result["review_decisions"]] == ["approved"]
        assert result["approved_artifact_filename"] == "approved-review-" + case_id + ".txt"
        assert _portal(client, case_id, token).status_code == 404
        assert _decide(client, case_id, token, decision="approve", reviewer_name="別人").status_code == 404

        first = client.get(f"/api/workbench/cases/{case_id}/export?format=original")
        second = client.get(f"/api/workbench/cases/{case_id}/export?format=original")
        assert first.status_code == 200 and first.content == second.content
        assert first.headers["X-Workbench-Artifact-Source"] == "approved_immutable"
        assert hashlib.sha256(first.content).hexdigest() == result["approved_artifact_sha256"]
        assert first.content.decode("utf-8") == result["revised_document"]

        verified = client.post(f"/api/workbench/cases/{case_id}/verify-artifact", files={"file": ("提出.txt", first.content, "text/plain")})
        assert verified.status_code == 200
        assert verified.json()["matched"] is True and verified.json()["approved_artifact_sha256"] == result["approved_artifact_sha256"]
        assert verified.json()["status"] == "matched"
        tampered = client.post(
            f"/api/workbench/cases/{case_id}/verify-artifact",
            files={"file": ("提出.txt", first.content + b" ", "text/plain")},
        ).json()
        assert tampered["matched"] is False and tampered["uploaded_sha256"] != result["approved_artifact_sha256"]
        assert tampered["status"] == "mismatch"
        assert set(tampered) == {
            "case_id", "status", "matched", "uploaded_sha256", "approved_artifact_sha256", "approved_artifact_filename", "message"
        }

    def test_verify_artifact_on_unapproved_case_never_matches(self) -> None:
        client = TestClient(app)
        case = _applied_case(client)
        resp = client.post(f"/api/workbench/cases/{case['case_id']}/verify-artifact", files={"file": ("a.txt", b"x", "text/plain")})
        assert resp.status_code == 200 and resp.json()["matched"] is False
        assert resp.json()["status"] == "not_approved"

    def test_artifact_is_staged_before_approval_commit_compensated_on_conflict_and_restored_only_when_sha_matches(
        self, tmp_path, monkeypatch
    ) -> None:
        import src.workbench as wb
        from src.workbench_binary_store import (
            delete_case_slot_binary_sync,
            load_case_slot_binary_sync,
        )

        client = TestClient(app)
        case = _applied_case(client)
        owner = _owner_of(tmp_path, case["case_id"])
        original_save = wb._save_case_atomic

        def _conflict(*_args, **_kwargs):
            raise wb.RevisionConflictError("concurrent update")

        monkeypatch.setattr(wb, "_save_case_atomic", _conflict)
        lost = client.post(
            f"/api/workbench/cases/{case['case_id']}/approve",
            json={"approver_name": "部長", "approval_comment": "ok", "acknowledge_open_high": True, "expected_revision": case["revision"]},
        )
        assert lost.status_code == 409
        # CAS に敗れた承認が段階保存した承認版は補償削除され、旧形式のスロットにも書き込まない
        assert _approved_artifact_slots(tmp_path, case["case_id"]) == []
        monkeypatch.setattr(wb, "_save_case_atomic", original_save)

        approved = client.post(
            f"/api/workbench/cases/{case['case_id']}/approve",
            json={"approver_name": "部長", "approval_comment": "ok", "acknowledge_open_high": True, "expected_revision": case["revision"]},
        ).json()["case"]
        (slot,) = _approved_artifact_slots(tmp_path, case["case_id"])
        assert re.fullmatch(rf"approved_artifact:{approved['approved_artifact_sha256'][:16]}:[0-9a-f]{{12}}", slot)
        assert "approved_artifact_slot" not in approved
        assert load_case_slot_binary_sync(case["case_id"], owner, "approved_artifact") is None
        assert delete_case_slot_binary_sync(case["case_id"], owner, slot) is True
        restored = client.get(f"/api/workbench/cases/{case['case_id']}/export?format=original")
        assert restored.status_code == 200
        assert hashlib.sha256(restored.content).hexdigest() == approved["approved_artifact_sha256"]
        assert load_case_slot_binary_sync(case["case_id"], owner, slot) is not None

        assert delete_case_slot_binary_sync(case["case_id"], owner, slot) is True

        async def _different(*_args, **_kwargs):
            return b"different bytes", ".txt", "approved-x.txt"

        monkeypatch.setattr(workbench_approval_flow, "generate_approved_artifact", _different)
        mismatch = client.get(f"/api/workbench/cases/{case['case_id']}/export?format=original")
        assert mismatch.status_code == 409 and "再承認" in mismatch.json()["error"]

    @pytest.mark.parametrize("path", ["legacy", "reviewer_link"])
    def test_artifact_store_failure_never_commits_approval_or_revokes_reviewer_token(self, tmp_path, monkeypatch, path) -> None:
        import src.workbench as wb

        def _store_down(*_args, **_kwargs):
            raise workbench_store.StorageUnavailableError("binary store down")

        client = TestClient(app)
        case = _applied_case(client)
        if path == "legacy":
            monkeypatch.setattr(wb, "save_case_slot_binary_sync", _store_down)
            resp = client.post(
                f"/api/workbench/cases/{case['case_id']}/approve",
                json={"approver_name": "部長", "approval_comment": "ok", "acknowledge_open_high": True, "expected_revision": case["revision"]},
            )
            assert resp.status_code == 503 and "承認を確定していません" in resp.json()["error"]
            after = client.get(f"/api/workbench/cases/{case['case_id']}").json()["case"]
            assert (after["status"], after["revision"], after["approval_history"]) == ("applied", case["revision"], [])
            assert after["approved_artifact_sha256"] == ""
            return

        body = _request(client, case, acknowledge_open_high=True, request_comment="確認済み")
        case_id, token = _token_from(body["review_portal_url"])
        original_store = wb.save_case_slot_binary_sync
        monkeypatch.setattr(wb, "save_case_slot_binary_sync", _store_down)
        failed = _decide(client, case_id, token, decision="approve", reviewer_name="審査部 佐藤", acknowledge_open_high=True, comment="ok")
        assert failed.status_code == 503 and "承認を確定していません" in failed.json()["error"]
        pending = client.get(f"/api/workbench/cases/{case_id}").json()["case"]
        assert pending["status"] == "pending_review" and pending["revision"] == body["case"]["revision"]
        assert pending["approval_history"] == [] and pending["review_decisions"] == []
        # 承認者リンクは失効しておらず、保管ストアの復旧後に同じリンクで承認できる
        assert _portal(client, case_id, token).status_code == 200
        monkeypatch.setattr(wb, "save_case_slot_binary_sync", original_store)
        retried = _decide(client, case_id, token, decision="approve", reviewer_name="審査部 佐藤", acknowledge_open_high=True, comment="ok")
        assert retried.status_code == 200, retried.text
        assert retried.json()["case"]["status"] == "approved"
        assert _portal(client, case_id, token).status_code == 404

    def test_concurrent_identical_approvals_use_distinct_slots_and_loser_cleanup_keeps_winner(self, tmp_path, monkeypatch) -> None:
        """R2-B1: 同一内容の並行承認でも物理スロットを共有せず、敗者の（遅延した）補償削除が勝者の承認版を消さない。"""
        import asyncio as _asyncio

        import src.workbench as wb
        from src.workbench_binary_store import load_case_slot_binary_sync

        client = TestClient(app)
        case = _applied_case(client)
        owner = _owner_of(tmp_path, case["case_id"])
        stale = wb.load_case_sync(case["case_id"], owner, ReviewCase)
        staged: list[str] = []
        real_stage = wb.save_case_slot_binary_sync
        real_save = wb._save_case_atomic
        real_load = wb.load_case_sync
        stale_reads = {"remaining": 0}
        raced = {"done": False}

        def _record_stage(case_id, owner_id, slot, *args, **kwargs):
            staged.append(slot)
            return real_stage(case_id, owner_id, slot, *args, **kwargs)

        def _load_before_winner_commit(*args, **kwargs):
            if stale_reads["remaining"]:
                stale_reads["remaining"] -= 1
                return stale
            return real_load(*args, **kwargs)

        def _winner_commits_first(case_obj, **kwargs):
            if not raced["done"]:
                raced["done"] = True
                # 敗者 A の段階保存後・CAS 前に、同一内容（同一 SHA-256）の勝者 B の承認が確定する
                _asyncio.run(
                    wb.approve_review_case(
                        case_id=case["case_id"],
                        owner_id=owner,
                        approver_id=owner,
                        approver_name="部長 B",
                        approver_auth_mode="local_demo",
                        approval_comment="ok",
                        acknowledge_open_high=True,
                        expected_revision=case["revision"],
                    )
                )
                # 敗者の補償削除の参照確認が、勝者の確定より前の状態を読んだ（遅延した補償削除）
                stale_reads["remaining"] = 1
            return real_save(case_obj, **kwargs)

        monkeypatch.setattr(wb, "save_case_slot_binary_sync", _record_stage)
        monkeypatch.setattr(wb, "_save_case_atomic", _winner_commits_first)
        monkeypatch.setattr(wb, "load_case_sync", _load_before_winner_commit)
        lost = client.post(
            f"/api/workbench/cases/{case['case_id']}/approve",
            json={"approver_name": "部長 A", "approval_comment": "ok", "acknowledge_open_high": True, "expected_revision": case["revision"]},
        )
        assert lost.status_code == 409
        assert stale_reads["remaining"] == 0

        winner = client.get(f"/api/workbench/cases/{case['case_id']}").json()["case"]
        sha = winner["approved_artifact_sha256"]
        assert winner["status"] == "approved" and sha
        assert len(staged) == 2 and staged[0] != staged[1]
        assert all(re.fullmatch(rf"approved_artifact:{sha[:16]}:[0-9a-f]{{12}}", slot) for slot in staged)
        # 敗者は自分の物理スロットだけを補償削除し、勝者の確定済みスロットは残る
        assert _approved_artifact_slots(tmp_path, case["case_id"]) == [staged[1]]
        assert load_case_slot_binary_sync(case["case_id"], owner, staged[1], expected_sha256=sha) is not None
        artifact = client.get(f"/api/workbench/cases/{case['case_id']}/export?format=original")
        assert artifact.status_code == 200
        assert artifact.headers["X-Workbench-Artifact-Source"] == "approved_immutable"
        assert hashlib.sha256(artifact.content).hexdigest() == sha

    @pytest.mark.parametrize("path", ["legacy", "reviewer_link", "combined_upload"])
    def test_sqlite_lock_in_slot_store_returns_503_without_partial_state(self, tmp_path, monkeypatch, path) -> None:
        """R2-B3: SQLite の "database is locked" は 503 になり、案件・承認者リンクは変わらず、孤児の下書きも残さない。"""
        from src import workbench_binary_store as binary_store

        real_connect = binary_store._connect_slot_sqlite

        def _locked():
            raise sqlite3.OperationalError("database is locked")

        client = TestClient(app)
        if path == "combined_upload":
            monkeypatch.setattr(binary_store, "_connect_slot_sqlite", _locked)
            master = "物件ID,物件名,販売価格(万円)\nP-001,パークタワー品川,8500\n".encode()
            resp = client.post(
                "/api/workbench/cases/upload",
                data={"domain_id": "real_estate", "enable_llm_review": "false"},
                files={
                    "file": ("図面.txt", "パークタワー品川\n価格: 8,400万円".encode(), "text/plain"),
                    "master_file": ("台帳.csv", master, "text/csv"),
                },
            )
            assert resp.status_code == 503, resp.text
            assert client.get("/api/workbench/cases").json()["cases"] == []
            return

        case = _applied_case(client)
        if path == "legacy":
            monkeypatch.setattr(binary_store, "_connect_slot_sqlite", _locked)
            resp = client.post(
                f"/api/workbench/cases/{case['case_id']}/approve",
                json={"approver_name": "部長", "approval_comment": "ok", "acknowledge_open_high": True, "expected_revision": case["revision"]},
            )
            assert resp.status_code == 503 and "承認を確定していません" in resp.json()["error"]
            after = client.get(f"/api/workbench/cases/{case['case_id']}").json()["case"]
            assert (after["status"], after["revision"], after["approval_history"]) == ("applied", case["revision"], [])
            return

        body = _request(client, case, acknowledge_open_high=True, request_comment="確認済み")
        case_id, token = _token_from(body["review_portal_url"])
        monkeypatch.setattr(binary_store, "_connect_slot_sqlite", _locked)
        failed = _decide(client, case_id, token, decision="approve", reviewer_name="審査部 佐藤", acknowledge_open_high=True, comment="ok")
        assert failed.status_code == 503 and "承認を確定していません" in failed.json()["error"]
        pending = client.get(f"/api/workbench/cases/{case_id}").json()["case"]
        assert (pending["status"], pending["revision"], pending["approval_history"]) == ("pending_review", body["case"]["revision"], [])
        assert _portal(client, case_id, token).status_code == 200
        monkeypatch.setattr(binary_store, "_connect_slot_sqlite", real_connect)
        retried = _decide(client, case_id, token, decision="approve", reviewer_name="審査部 佐藤", acknowledge_open_high=True, comment="ok")
        assert retried.status_code == 200, retried.text
        assert retried.json()["case"]["status"] == "approved"


class TestReturnAndSecondDraft:
    def test_return_track_changes_rejection_second_draft_and_reapproval_with_docx_artifact(self, tmp_path) -> None:
        client = TestClient(app)
        raw = _docx(["Azure AI Foundry の導入提案です。", "運用は担当チームが実施します。"])
        case = client.post(
            "/api/workbench/cases/upload",
            data={"domain_id": "proposal_review", "enable_llm_review": "false"},
            files={"file": ("plan.docx", raw, _DOCX_MIME)},
        ).json()["case"]
        prop = [f["finding_id"] for f in case["findings"] if f["rule_id"] == "PROP-001"]
        case = client.post(
            f"/api/workbench/cases/{case['case_id']}/findings/bulk-decision",
            json={"finding_ids": prop, "decision": "accepted", "expected_revision": case["revision"]},
        ).json()["case"]
        case = client.post(f"/api/workbench/cases/{case['case_id']}/apply", json={"expected_revision": case["revision"]}).json()["case"]
        body = _request(client, case, acknowledge_open_high=True, request_comment="初回")
        case_id, token = _token_from(body["review_portal_url"])

        no_comment = _decide(client, case_id, token, decision="return", reviewer_name="法務 田中")
        assert no_comment.status_code == 400 and no_comment.json()["code"] == "RETURN_COMMENT_REQUIRED"
        returned = _decide(client, case_id, token, decision="return", reviewer_name="法務 田中", comment="運用体制の記載を具体化してください")
        assert returned.status_code == 200
        returned_case = returned.json()["case"]
        assert returned.json()["decision"] == returned_case["review_decisions"][-1]
        assert returned_case["status"] == "returned" and returned_case["review_request"] is None
        decision = returned_case["review_decisions"][0]
        assert (decision["decision"], decision["reviewer_name"], decision["reviewer_auth_mode"]) == ("returned", "法務 田中", "reviewer_link_demo")
        assert decision["comment"] == "運用体制の記載を具体化してください"
        assert _portal(client, case_id, token).status_code == 404

        tracked = _docx(["Microsoft Foundry の導入提案です。", "運用は"], tracked_insert="24時間体制で実施します。")
        rejected = client.post(
            f"/api/workbench/cases/{case_id}/upload-revision",
            files={"file": ("plan-v2.docx", tracked, _DOCX_MIME)},
            data={"expected_revision": str(returned_case["revision"])},
        )
        assert rejected.status_code == 400 and rejected.json()["code"] == "UNACCEPTED_TRACK_CHANGES"
        unchanged = client.get(f"/api/workbench/cases/{case_id}").json()["case"]
        assert unchanged["revision"] == returned_case["revision"]
        assert unchanged["original_document"] == returned_case["original_document"]
        assert unchanged["source_revision_history"] == []

        clean = _docx(["Microsoft Foundry の導入提案です。", "運用は 24 時間体制の専任チームが実施します。"])
        second = client.post(
            f"/api/workbench/cases/{case_id}/upload-revision",
            files={"file": ("plan-v2.docx", clean, _DOCX_MIME)},
            data={"expected_revision": str(returned_case["revision"]), "enable_llm_review": "false"},
        )
        assert second.status_code == 200, second.text
        draft2 = second.json()["case"]
        assert draft2["status"] == "reviewed" and draft2["source_filename"] == "plan-v2.docx"
        assert draft2["original_document"].splitlines()[1] == "運用は 24 時間体制の専任チームが実施します。"
        assert "-運用は担当チームが実施します。" in draft2["revision_diff"]
        assert "+運用は 24 時間体制の専任チームが実施します。" in draft2["revision_diff"]
        history = draft2["source_revision_history"]
        clean_sha = hashlib.sha256(clean).hexdigest()
        assert [(h["revision"], h["ext"], h["filename"]) for h in history] == [(2, "docx", "plan-v2.docx")]
        assert re.fullmatch(_rev_slot_re(2, clean), history[0]["slot"])
        assert history[0]["sha256"] == clean_sha == draft2["source_binary_sha256"]
        assert draft2["has_preserved_source_binary"] is True and draft2["review_decisions"][0]["decision"] == "returned"
        assert "PROP-001" not in {f["rule_id"] for f in draft2["findings"]}

        exported = client.get(f"/api/workbench/cases/{case_id}/export?format=original")
        assert exported.status_code == 200
        assert DocxDocument(io.BytesIO(exported.content)).paragraphs[1].text == "運用は 24 時間体制の専任チームが実施します。"

        reapplied = client.post(f"/api/workbench/cases/{case_id}/apply", json={"expected_revision": draft2["revision"]}).json()["case"]
        body2 = _request(client, reapplied, acknowledge_open_high=True, request_comment="2 稿目")
        assert body2["case"]["review_request"]["round_trip_count"] == 2
        _, token2 = _token_from(body2["review_portal_url"])
        approved = _decide(client, case_id, token2, decision="approve", reviewer_name="法務 田中", acknowledge_open_high=True, comment="2 稿目で解消を確認")
        assert approved.status_code == 200, approved.text
        final = approved.json()["case"]
        assert [d["decision"] for d in final["review_decisions"]] == ["returned", "approved"]
        assert final["approved_artifact_filename"] == "approved-plan-v2.docx"
        artifact = client.get(f"/api/workbench/cases/{case_id}/export?format=original")
        assert artifact.headers["X-Workbench-Artifact-Source"] == "approved_immutable"
        assert artifact.headers["X-Workbench-Approved-Artifact-Sha256"] == final["approved_artifact_sha256"]
        assert hashlib.sha256(artifact.content).hexdigest() == final["approved_artifact_sha256"]
        assert 'filename="approved-plan-v2.docx"' in artifact.headers["Content-Disposition"]
        verified = client.post(f"/api/workbench/cases/{case_id}/verify-artifact", files={"file": ("plan.docx", artifact.content, _DOCX_MIME)})
        assert verified.json()["matched"] is True

    def test_revision_generations_are_capped_at_five_and_pruned_from_store(self, tmp_path) -> None:
        client = TestClient(app)
        case = _applied_case(client)
        revision = case["revision"]
        for generation in range(2, 9):
            resp = client.post(
                f"/api/workbench/cases/{case['case_id']}/upload-revision",
                files={"file": (f"v{generation}.txt", f"Microsoft Foundry 第{generation}稿".encode(), "text/plain")},
                data={"expected_revision": str(revision), "enable_llm_review": "false"},
            )
            assert resp.status_code == 200, resp.text
            revision = resp.json()["case"]["revision"]
        history = resp.json()["case"]["source_revision_history"]
        assert [h["revision"] for h in history] == [4, 5, 6, 7, 8]
        with sqlite3.connect(tmp_path / "workbench_dual.db") as conn:
            slots = sorted(row[0] for row in conn.execute("SELECT slot FROM workbench_slot_binaries WHERE case_id = ?", (case["case_id"],)))
        assert slots == sorted(h["slot"] for h in history)
        for generation, slot in zip(range(4, 9), sorted(slots, key=lambda s: int(s.split("-")[1])), strict=True):
            assert re.fullmatch(_rev_slot_re(generation, f"Microsoft Foundry 第{generation}稿".encode()), slot)

    def test_upload_revision_requires_reviewed_state(self) -> None:
        client = TestClient(app)
        draft = client.post(
            "/api/workbench/cases",
            json={"domain_id": "proposal_review", "title": "下書き", "document": _DOC, "auto_review": False},
        ).json()["case"]
        resp = client.post(
            f"/api/workbench/cases/{draft['case_id']}/upload-revision",
            files={"file": ("v2.txt", b"Microsoft Foundry", "text/plain")},
        )
        assert resp.status_code == 400 and "draft" in resp.json()["error"]

    def test_office_second_draft_over_storage_limit_is_rejected_413_without_touching_case(self, tmp_path, monkeypatch) -> None:
        """R2-B4: 保管ストアの上限（Cosmos DB インライン 1.2MB）を超える .docx の 2 稿目は 413 で拒否し、案件を変更しない。"""
        from src import workbench_binary_store as binary_store

        client = TestClient(app)
        case = _applied_case(client)
        before = client.get(f"/api/workbench/cases/{case['case_id']}").json()["case"]
        monkeypatch.setattr(workbench_approval_flow, "max_case_slot_bytes", lambda: binary_store.MAX_COSMOS_BINARY_BYTES)
        buf = io.BytesIO(_docx(["Microsoft Foundry の導入提案です。", "運用は担当チームが実施します。"]))
        with zipfile.ZipFile(buf, "a", compression=zipfile.ZIP_STORED) as archive:
            archive.writestr("word/media/padding.bin", os.urandom(1_300_000))
        oversized = buf.getvalue()
        assert len(oversized) > binary_store.MAX_COSMOS_BINARY_BYTES

        resp = client.post(
            f"/api/workbench/cases/{case['case_id']}/upload-revision",
            files={"file": ("plan-v2.docx", oversized, _DOCX_MIME)},
            data={"expected_revision": str(before["revision"]), "enable_llm_review": "false"},
        )
        assert resp.status_code == 413, resp.text
        assert "上限" in resp.json()["error"]
        after = client.get(f"/api/workbench/cases/{case['case_id']}").json()["case"]
        assert after == before
        assert after["source_revision_history"] == [] and after["source_filename"] == before["source_filename"]
        with sqlite3.connect(tmp_path / "workbench_dual.db") as conn:
            staged = conn.execute("SELECT COUNT(*) FROM workbench_slot_binaries WHERE case_id = ?", (case["case_id"],)).fetchone()[0]
        assert staged == 0

    def test_revision_binary_failure_or_cas_conflict_leaves_case_untouched_and_success_is_one_reviewed_commit(
        self, tmp_path, monkeypatch
    ) -> None:
        client = TestClient(app)
        case = _applied_case(client)
        before = client.get(f"/api/workbench/cases/{case['case_id']}").json()["case"]
        v2 = "Microsoft Foundry を導入します。\n運用は担当チームが実施します。".encode()

        def _store_down(*_args, **_kwargs):
            raise workbench_store.StorageUnavailableError("binary store down")

        real_store = workbench_approval_flow.save_case_slot_binary_sync
        monkeypatch.setattr(workbench_approval_flow, "save_case_slot_binary_sync", _store_down)
        failed = client.post(
            f"/api/workbench/cases/{case['case_id']}/upload-revision",
            files={"file": ("v2.txt", v2, "text/plain")},
            data={"expected_revision": str(before["revision"]), "enable_llm_review": "false"},
        )
        assert failed.status_code == 503
        monkeypatch.setattr(workbench_approval_flow, "save_case_slot_binary_sync", real_store)
        assert client.get(f"/api/workbench/cases/{case['case_id']}").json()["case"] == before

        def _conflict(*_args, **_kwargs):
            raise workbench_approval_flow.RevisionConflictError("concurrent update")

        real_save = workbench_approval_flow._save_case_atomic
        monkeypatch.setattr(workbench_approval_flow, "_save_case_atomic", _conflict)
        lost = client.post(
            f"/api/workbench/cases/{case['case_id']}/upload-revision",
            files={"file": ("v2.txt", v2, "text/plain")},
            data={"expected_revision": str(before["revision"]), "enable_llm_review": "false"},
        )
        assert lost.status_code == 409
        monkeypatch.setattr(workbench_approval_flow, "_save_case_atomic", real_save)
        assert client.get(f"/api/workbench/cases/{case['case_id']}").json()["case"] == before
        with sqlite3.connect(tmp_path / "workbench_dual.db") as conn:
            staged = conn.execute("SELECT COUNT(*) FROM workbench_slot_binaries WHERE case_id = ?", (case["case_id"],)).fetchone()[0]
        assert staged == 0

        saved = client.post(
            f"/api/workbench/cases/{case['case_id']}/upload-revision",
            files={"file": ("v2.txt", v2, "text/plain")},
            data={"expected_revision": str(before["revision"]), "enable_llm_review": "false"},
        )
        assert saved.status_code == 200, saved.text
        draft2 = saved.json()["case"]
        # 新しい原稿・差分・指摘・世代履歴・審査済み状態を 1 回の CAS で確定する（古い指摘が残った中間状態を作らない）
        assert draft2["revision"] == before["revision"] + 1 and draft2["status"] == "reviewed"
        assert draft2["original_document"] == v2.decode() and "PROP-001" not in {f["rule_id"] for f in draft2["findings"]}
        assert re.fullmatch(_rev_slot_re(2, v2), draft2["source_revision_history"][0]["slot"])


class TestConditionalDelete:
    def test_delete_racing_with_request_approval_keeps_case_and_binaries(self, tmp_path, monkeypatch) -> None:
        import src.workbench as wb
        from src import workbench_binary_store as binary_store

        client = TestClient(app)
        case = _applied_case(client)
        revised = client.post(
            f"/api/workbench/cases/{case['case_id']}/upload-revision",
            files={"file": ("v2.txt", "Microsoft Foundry を導入します。\n推論費を必ず40%削減します。".encode(), "text/plain")},
            data={"expected_revision": str(case["revision"]), "enable_llm_review": "false"},
        ).json()["case"]
        applied = client.post(f"/api/workbench/cases/{case['case_id']}/apply", json={"expected_revision": revised["revision"]}).json()["case"]
        owner = _owner_of(tmp_path, case["case_id"])
        stale = workbench_store.load_case_with_etag_sync(case["case_id"], owner, ReviewCase)
        assert stale[0] is not None and stale[0].status == "applied"

        # 削除要求が状態を読んだ後・削除する前に、別の要求が承認者へ回付した（pending_review へ遷移）
        _request(client, applied, acknowledge_open_high=True, request_comment="確認済み")
        monkeypatch.setattr(wb, "load_case_with_etag_sync", lambda *_args, **_kwargs: stale)
        raced = client.delete(f"/api/workbench/cases/{case['case_id']}")
        assert raced.status_code == 409 and raced.json()["code"] == "CASE_LOCKED_PENDING_REVIEW"

        kept = client.get(f"/api/workbench/cases/{case['case_id']}").json()["case"]
        assert kept["status"] == "pending_review"
        with sqlite3.connect(tmp_path / "workbench_dual.db") as conn:
            slots = conn.execute("SELECT COUNT(*) FROM workbench_slot_binaries WHERE case_id = ?", (case["case_id"],)).fetchone()[0]
        assert slots == 1
        with pytest.raises(workbench_store.CaseDeleteLockedError):
            binary_store.delete_case_and_binary_sync(case["case_id"], owner, expected_revision=stale[0].revision)

    def test_delete_with_stale_revision_conflicts_without_deleting(self, tmp_path) -> None:
        from src import workbench_binary_store as binary_store

        client = TestClient(app)
        case = _applied_case(client)
        owner = _owner_of(tmp_path, case["case_id"])
        with pytest.raises(workbench_store.StoreConflictError):
            binary_store.delete_case_and_binary_sync(case["case_id"], owner, expected_revision=case["revision"] - 1)
        assert client.get(f"/api/workbench/cases/{case['case_id']}").status_code == 200
        assert binary_store.delete_case_and_binary_sync(case["case_id"], owner, expected_revision=case["revision"]) == (True, False)


class TestEntraSeparationOfDuties:
    def test_entra_case_requires_same_tenant_auth_and_forbids_self_approval(self, monkeypatch) -> None:
        monkeypatch.setenv("TRUST_AUTH_HEADER_CLAIMS", "true")
        creator = _bearer(_CREATOR_OID, upn="creator@contoso.example")
        reviewer = _bearer(_REVIEWER_OID, upn="reviewer@contoso.example")
        outsider = _bearer(_REVIEWER_OID, tid="99999999-9999-9999-9999-999999999999")
        client = TestClient(app)
        case = _applied_case(client, headers=creator)
        body = _request(client, case, headers=creator, acknowledge_open_high=True, request_comment="確認済み")
        request_public = body["case"]["review_request"]
        assert request_public["created_by_auth_mode"] == "delegated"
        assert request_public["requested_by_name"] == "creator@contoso.example"
        case_id, token = _token_from(body["review_portal_url"])

        anonymous = _portal(client, case_id, token)
        assert anonymous.status_code == 401 and anonymous.json()["code"] == "REVIEWER_AUTH_REQUIRED"
        foreign = _portal(client, case_id, token, outsider)
        assert foreign.status_code == 403 and foreign.json()["code"] == "REVIEWER_TENANT_MISMATCH"
        own_view = _portal(client, case_id, token, creator)
        assert own_view.status_code == 200 and own_view.json()["requires_entra_auth"] is True

        anonymous_decision = _decide(client, case_id, token, decision="approve", reviewer_name="誰か", acknowledge_open_high=True, comment="x")
        assert anonymous_decision.status_code == 401
        self_approval = _decide(client, case_id, token, creator, decision="approve", acknowledge_open_high=True, comment="自分で承認")
        assert self_approval.status_code == 403 and self_approval.json()["code"] == "SELF_APPROVAL_FORBIDDEN"
        self_return = _decide(client, case_id, token, creator, decision="return", comment="自分で差し戻し")
        assert self_return.status_code == 403

        approved = _decide(client, case_id, token, reviewer, decision="approve", reviewer_name="偽名", acknowledge_open_high=True, comment="承認")
        assert approved.status_code == 200, approved.text
        record = approved.json()["case"]["approval_history"][-1]
        assert record["approver_auth_mode"] == "reviewer_link_delegated"
        assert (record["approver_id"], record["approver_name"]) == (_REVIEWER_OID, "reviewer@contoso.example")

    def test_legacy_single_approval_is_blocked_when_dual_approval_is_required(self, monkeypatch) -> None:
        monkeypatch.setenv("TRUST_AUTH_HEADER_CLAIMS", "true")
        creator = _bearer(_CREATOR_OID)
        client = TestClient(app)
        case = _applied_case(client, headers=creator)
        approve_body = {"approval_comment": "単独承認", "acknowledge_open_high": True, "expected_revision": case["revision"]}

        monkeypatch.setenv("WORKBENCH_REQUIRE_DUAL_APPROVAL", "true")
        blocked = client.post(f"/api/workbench/cases/{case['case_id']}/approve", json=approve_body, headers=creator)
        assert blocked.status_code == 403 and blocked.json()["code"] == "DUAL_APPROVAL_REQUIRED"

        # 回付中の案件は職務分掌の判定より先に回付中ロック（409）を返す
        pending = _request(client, case, headers=creator, acknowledge_open_high=True, request_comment="確認済み")["case"]
        locked = client.post(
            f"/api/workbench/cases/{case['case_id']}/approve",
            json={**approve_body, "expected_revision": pending["revision"]},
            headers=creator,
        )
        assert locked.status_code == 409 and locked.json()["code"] == "CASE_LOCKED_PENDING_REVIEW"
        case = client.post(
            f"/api/workbench/cases/{case['case_id']}/withdraw-approval", json={"expected_revision": pending["revision"]}, headers=creator
        ).json()["case"]
        approve_body["expected_revision"] = case["revision"]

        monkeypatch.setenv("WORKBENCH_REQUIRE_DUAL_APPROVAL", "false")
        allowed = client.post(f"/api/workbench/cases/{case['case_id']}/approve", json=approve_body, headers=creator)
        assert allowed.status_code == 200, allowed.text
        approved = allowed.json()["case"]
        assert approved["approval_history"][-1]["approver_auth_mode"] == "self_exception"
        assert approved["approved_artifact_sha256"]
        artifact = client.get(f"/api/workbench/cases/{case['case_id']}/export?format=original", headers=creator)
        assert artifact.status_code == 200 and hashlib.sha256(artifact.content).hexdigest() == approved["approved_artifact_sha256"]
        assert client.post(
            f"/api/workbench/cases/{case['case_id']}/verify-artifact", files={"file": ("a.txt", artifact.content, "text/plain")}, headers=creator
        ).json()["matched"] is True

    def test_local_demo_single_approval_stays_available_under_dual_approval_flag(self, monkeypatch) -> None:
        monkeypatch.setenv("WORKBENCH_REQUIRE_DUAL_APPROVAL", "true")
        client = TestClient(app)
        case = _applied_case(client)
        resp = client.post(
            f"/api/workbench/cases/{case['case_id']}/approve",
            json={"approver_name": "デモ承認者", "approval_comment": "デモ", "acknowledge_open_high": True, "expected_revision": case["revision"]},
        )
        assert resp.status_code == 200
        assert resp.json()["case"]["approval_history"][-1]["approver_auth_mode"] == "local_demo"


class TestOfficeExceptionsAndAuditSignature:
    def test_reviewer_must_acknowledge_office_exceptions_from_header_finding(self) -> None:
        doc = DocxDocument()
        doc.add_paragraph("Azure AI Foundry の導入提案です。")
        doc.sections[0].header.paragraphs[0].text = "社外秘 Azure AI Foundry"
        buf = io.BytesIO()
        doc.save(buf)
        client = TestClient(app)
        case = client.post(
            "/api/workbench/cases/upload",
            data={"domain_id": "proposal_review", "enable_llm_review": "false"},
            files={"file": ("hdr.docx", buf.getvalue(), _DOCX_MIME)},
        ).json()["case"]
        prop = [f["finding_id"] for f in case["findings"] if f["rule_id"] == "PROP-001"]
        assert len(prop) == 2
        case = client.post(
            f"/api/workbench/cases/{case['case_id']}/findings/bulk-decision",
            json={"finding_ids": prop, "decision": "accepted", "expected_revision": case["revision"]},
        ).json()["case"]
        case = client.post(f"/api/workbench/cases/{case['case_id']}/apply", json={"expected_revision": case["revision"]}).json()["case"]
        assert len(case["office_patch_audit"]["unmapped_finding_ids"]) == 1

        refused = client.post(
            f"/api/workbench/cases/{case['case_id']}/request-approval",
            json={"expected_revision": case["revision"], "acknowledge_open_high": True, "request_comment": "x"},
        )
        assert refused.status_code == 400 and "原本 Office" in refused.json()["error"]
        body = _request(client, case, acknowledge_open_high=True, acknowledge_office_exceptions=True, request_comment="ヘッダーは手修正")
        case_id, token = _token_from(body["review_portal_url"])
        assert _portal(client, case_id, token).json()["office_exception_count"] == 1

        no_office_ack = _decide(client, case_id, token, decision="approve", reviewer_name="承認者", acknowledge_open_high=True, comment="ok")
        assert no_office_ack.status_code == 400 and "原本 Office" in no_office_ack.json()["error"]
        approved = _decide(
            client, case_id, token, decision="approve", reviewer_name="承認者", acknowledge_open_high=True,
            acknowledge_office_exceptions=True, comment="ヘッダーは手修正済みを確認",
        )
        assert approved.status_code == 200, approved.text
        final = approved.json()["case"]
        artifact = client.get(f"/api/workbench/cases/{case_id}/export?format=original")
        assert artifact.status_code == 200
        assert artifact.headers["X-Workbench-Approved-Artifact"] == "true"
        assert artifact.headers["X-Workbench-Artifact-Sha256"] == final["approved_artifact_sha256"]
        assert hashlib.sha256(artifact.content).hexdigest() == final["approved_artifact_sha256"]
        # 承認版でも承認時に確定した原本 Office 反映検証の件数を返す（0 件の捏造をしない）
        assert artifact.headers["X-Workbench-Office-Patched-Count"] == "1"
        assert artifact.headers["X-Workbench-Office-Unmapped-Count"] == "1"
        assert artifact.headers["X-Workbench-Office-Skipped-Formula-Count"] == "0"
        assert "X-Workbench-Office-Unmapped-Count" in artifact.headers["Access-Control-Expose-Headers"]

    def test_hmac_signature_is_recorded_and_verified(self, monkeypatch, tmp_path) -> None:
        monkeypatch.setenv("WORKBENCH_AUDIT_HMAC_KEY", "unit-test-audit-key")
        client = TestClient(app)
        case = _applied_case(client)
        body = _request(client, case, acknowledge_open_high=True, request_comment="確認済み")
        case_id, token = _token_from(body["review_portal_url"])
        approved = _decide(client, case_id, token, decision="approve", reviewer_name="承認者", acknowledge_open_high=True, comment="ok").json()["case"]
        record = approved["approval_history"][-1]
        expected = hmac.new(b"unit-test-audit-key", record["chain_hash"].encode(), hashlib.sha256).hexdigest()
        assert record["hmac_signature"] == expected
        assert approved["approval_chain_valid"] is True and "HMAC" in approved["approval_chain_message"]

        stored = ReviewCase.model_validate({**approved, "owner_id": _owner_of(tmp_path, case_id)})
        tampered = stored.model_copy(deep=True)
        tampered.approval_history[-1].hmac_signature = "0" * 64
        assert verify_approval_chain(tampered)[0] is False
        stripped = stored.model_copy(deep=True)
        stripped.approval_history[-1].hmac_signature = ""
        assert verify_approval_chain(stripped)[0] is False
        artifact_swap = stored.model_copy(deep=True)
        artifact_swap.approved_artifact_sha256 = "f" * 64
        assert verify_approval_chain(artifact_swap)[0] is False
        monkeypatch.setenv("WORKBENCH_AUDIT_HMAC_KEY", "rotated-key")
        assert verify_approval_chain(stored)[0] is False
        monkeypatch.delenv("WORKBENCH_AUDIT_HMAC_KEY")
        assert verify_approval_chain(stored)[0] is True


class TestDeliveryAndTokenStore:
    def test_approval_trigger_webhook_switches_delivery_mode(self, monkeypatch) -> None:
        captured: list[tuple[str, dict]] = []
        outcome = {"ok": True}

        async def _fake_trigger(url: str, payload: dict) -> bool:
            captured.append((url, payload))
            return outcome["ok"]

        monkeypatch.setenv("WORKBENCH_APPROVAL_TRIGGER_URL", "https://logic.example.invalid/trigger")
        monkeypatch.setenv("WORKBENCH_PUBLIC_BASE_URL", "https://review.example.invalid/")
        monkeypatch.setattr(workbench_approval_flow, "post_approval_trigger", _fake_trigger)
        client = TestClient(app)
        case = _applied_case(client)
        body = _request(client, case, acknowledge_open_high=True, request_comment="確認済み", reviewer_email="reviewer@contoso.example")
        assert body["delivery_mode"] == "workflow" and body["case"]["review_request"]["delivery_mode"] == "workflow"
        assert body["review_portal_url"].startswith("https://review.example.invalid/?review_case_id=")
        url, payload = captured[0]
        assert url == "https://logic.example.invalid/trigger"
        assert payload["review_portal_url"] == body["review_portal_url"] and payload["reviewer_email"] == "reviewer@contoso.example"

        withdrawn = client.post(f"/api/workbench/cases/{case['case_id']}/withdraw-approval").json()["case"]
        outcome["ok"] = False
        retry = _request(client, withdrawn, acknowledge_open_high=True, request_comment="再回付")
        assert retry["delivery_mode"] == "manual"
        assert client.post(f"/api/workbench/cases/{case['case_id']}/withdraw-approval").status_code == 200
        bad_email = client.post(
            f"/api/workbench/cases/{case['case_id']}/request-approval",
            json={"reviewer_email": "not-an-email", "acknowledge_open_high": True, "request_comment": "x"},
        )
        assert bad_email.status_code == 400 and "メールアドレス" in bad_email.json()["error"]

    @pytest.mark.asyncio
    async def test_post_approval_trigger_refuses_non_https(self) -> None:
        assert await workbench_approval_flow.post_approval_trigger("http://insecure.example/", {}) is False

    def test_gateway_public_app_base_url_keeps_app_path_in_reviewer_link(self, monkeypatch) -> None:
        monkeypatch.setenv("PUBLIC_APP_BASE_URL", "https://gateway.example.invalid/app")
        client = TestClient(app)
        case = _applied_case(client)
        body = _request(client, case, acknowledge_open_high=True, request_comment="確認済み")
        assert body["review_portal_url"].startswith(
            f"https://gateway.example.invalid/app/?review_case_id={case['case_id']}#reviewer_token="
        )
        resolve = workbench_approval_flow.resolve_review_portal_base_url
        assert resolve("http://testserver/") == "https://gateway.example.invalid/app"
        monkeypatch.setenv("WORKBENCH_PUBLIC_BASE_URL", "https://review.example.invalid/")
        assert resolve("http://testserver/") == "https://review.example.invalid"
        monkeypatch.delenv("WORKBENCH_PUBLIC_BASE_URL")
        monkeypatch.delenv("PUBLIC_APP_BASE_URL")
        assert resolve("http://testserver/") == "http://testserver"

    def test_approval_webhook_is_sent_only_after_pending_review_commits(self, tmp_path, monkeypatch) -> None:
        statuses_at_delivery: list[str] = []

        async def _fake_trigger(_url: str, payload: dict) -> bool:
            with sqlite3.connect(tmp_path / "workbench_dual.db") as conn:
                stored = conn.execute("SELECT payload_json FROM workbench_cases WHERE case_id = ?", (payload["case_id"],)).fetchone()[0]
            statuses_at_delivery.append(json.loads(stored)["status"])
            return True

        def _conflict(*_args, **_kwargs):
            raise workbench_approval_flow.RevisionConflictError("concurrent update")

        monkeypatch.setenv("WORKBENCH_APPROVAL_TRIGGER_URL", "https://logic.example.invalid/trigger")
        monkeypatch.setattr(workbench_approval_flow, "post_approval_trigger", _fake_trigger)
        client = TestClient(app)
        case = _applied_case(client)
        real_save = workbench_approval_flow._save_case_atomic
        monkeypatch.setattr(workbench_approval_flow, "_save_case_atomic", _conflict)
        lost = client.post(
            f"/api/workbench/cases/{case['case_id']}/request-approval",
            json={"expected_revision": case["revision"], "acknowledge_open_high": True, "request_comment": "確認済み"},
        )
        assert lost.status_code == 409 and statuses_at_delivery == []
        monkeypatch.setattr(workbench_approval_flow, "_save_case_atomic", real_save)

        body = _request(client, case, acknowledge_open_high=True, request_comment="確認済み")
        assert statuses_at_delivery == ["pending_review"]
        assert body["delivery_mode"] == "workflow"
        persisted = client.get(f"/api/workbench/cases/{case['case_id']}").json()["case"]
        assert persisted["review_request"]["delivery_mode"] == "workflow"
        assert persisted["revision"] == persisted["review_request"]["submitted_revision"] == case["revision"] + 1
        _, token = _token_from(body["review_portal_url"])
        approved = _decide(client, case["case_id"], token, decision="approve", reviewer_name="承認者", acknowledge_open_high=True, comment="ok")
        assert approved.status_code == 200, approved.text

    def test_decision_and_approval_comments_share_a_500_character_limit(self) -> None:
        client = TestClient(app)
        case = _applied_case(client)
        too_long = "あ" * 501
        legacy = client.post(
            f"/api/workbench/cases/{case['case_id']}/approve",
            json={"approver_name": "部長", "approval_comment": too_long, "acknowledge_open_high": True, "expected_revision": case["revision"]},
        )
        assert legacy.status_code == 422
        body = _request(client, case, acknowledge_open_high=True, request_comment="確認済み")
        case_id, token = _token_from(body["review_portal_url"])
        rejected = _decide(client, case_id, token, decision="return", reviewer_name="承認者", comment=too_long)
        assert rejected.status_code == 422
        assert client.get(f"/api/workbench/cases/{case_id}").json()["case"]["status"] == "pending_review"
        with pytest.raises(ValueError, match="500"):
            workbench_approval_flow.normalize_approval_comment(too_long)
        exact = _decide(client, case_id, token, decision="approve", reviewer_name="承認者", acknowledge_open_high=True, comment="い" * 500)
        assert exact.status_code == 200, exact.text
        assert exact.json()["case"]["approval_history"][-1]["approval_comment"] == "い" * 500

    def test_cosmos_review_token_lookup_uses_dedicated_partition(self, monkeypatch) -> None:
        class _CosmosError(Exception):
            def __init__(self, status_code: int) -> None:
                super().__init__(f"({status_code})")
                self.status_code = status_code

        class _Container:
            def __init__(self) -> None:
                self.items: dict[tuple[str, str], dict[str, object]] = {}

            def create_item(self, body):
                key = (str(body["id"]), str(body["user_id"]))
                if key in self.items:
                    raise _CosmosError(409)
                self.items[key] = dict(body)
                return body

            def read_item(self, item, partition_key):
                try:
                    return dict(self.items[(item, partition_key)])
                except KeyError as exc:
                    raise _CosmosError(404) from exc

            def delete_item(self, item, partition_key):
                if self.items.pop((item, partition_key), None) is None:
                    raise _CosmosError(404)

        container = _Container()
        monkeypatch.setenv("COSMOS_DB_ENDPOINT", "https://fake.documents.azure.com:443/")
        monkeypatch.setenv("WORKBENCH_DISABLE_COSMOS", "0")
        monkeypatch.setattr(workbench_store, "_get_cosmos_container", lambda: container)
        sha = hashlib.sha256(b"token").hexdigest()
        workbench_store.save_review_token_lookup_sync(
            token_sha256=sha, case_id="case-1", owner_id="owner-a", request_id="RQ-1",
            created_by_auth_mode="delegated", expires_at="2099-01-01T00:00:00+00:00",
        )
        item = container.items[(f"wb-review-token-{sha}", "__review_token__")]
        assert item["doc_type"] == "workbench_review_token" and item["owner_id"] == "owner-a" and item["ttl"] > 0
        assert "token" not in {k for k, v in item.items() if v == "token"}
        assert workbench_store.load_review_token_lookup_sync(sha) == {
            "case_id": "case-1", "owner_id": "owner-a", "request_id": "RQ-1",
            "created_by_auth_mode": "delegated", "expires_at": "2099-01-01T00:00:00+00:00",
        }
        with pytest.raises(workbench_store.StoreConflictError):
            workbench_store.save_review_token_lookup_sync(
                token_sha256=sha, case_id="case-2", owner_id="owner-b", request_id="RQ-2",
                created_by_auth_mode="local_demo", expires_at="2099-01-01T00:00:00+00:00",
            )
        assert workbench_store.load_review_token_lookup_sync("not-a-hash") is None
        assert workbench_store.delete_review_token_lookup_sync(sha) is True
        assert workbench_store.load_review_token_lookup_sync(sha) is None
        assert workbench_store.delete_review_token_lookup_sync(sha) is False

    def test_track_change_detector_covers_insertions_deletions_and_moves(self) -> None:
        detector = workbench_approval_flow.docx_has_unaccepted_track_changes
        assert detector(_docx(["本文"])) is False
        assert detector(_docx(["本文"], tracked_insert="追加")) is True
        doc = DocxDocument()
        paragraph = doc.add_paragraph("残す")
        paragraph._p.append(parse_xml(f'<w:del {nsdecls("w")} w:id="3" w:author="x"><w:r><w:delText>消す</w:delText></w:r></w:del>'))
        buf = io.BytesIO()
        doc.save(buf)
        assert detector(buf.getvalue()) is True
        with pytest.raises(ValueError):
            detector(b"not a zip")
