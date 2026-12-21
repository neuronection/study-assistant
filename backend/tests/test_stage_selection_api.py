"""Plan 243 H1B T2b native claim/consume/discard API + session/logout tests."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import jwt
import pytest
from conftest import AnonymousTestClient, mint_binding_token, mint_session
from fastapi import FastAPI
from nx_auth.session_flow import issue_session
from nx_auth.tokens import AuthMode
from sqlalchemy import select
from test_stage_selection import (
    _direct_stage,
    _seed_course,
    _stage_arguments,
)
from test_stage_selection_ipc import _loopback_client, _make_app

from app.domain.models import (
    ContextReceipt,
    McpBinding,
    StudyEvidence,
)
from app.middleware import RequestIdMiddleware
from app.services.platform.evidence import STAGE_SESSION_FAMILY_DOMAIN
from app.services.platform.profiles import get_or_create_default
from app.services.study import stage_selection
from app.services.study.stage_selection import SessionIdentity


def _client_for(
    app: FastAPI,
    *,
    cookie: str | None = None,
    csrf: str | None = None,
    profile: str | None = None,
    headers: dict[str, str] | None = None,
) -> AnonymousTestClient:
    merged: dict[str, str] = dict(headers or {})
    if cookie:
        merged["Cookie"] = cookie
    if csrf:
        merged["X-CSRF-Token"] = csrf
    if profile:
        merged["X-Profile-Id"] = profile
    return AnonymousTestClient(app, headers=merged)


def _family_id(cookie: str) -> str:
    token = next(
        part.split("=", 1)[1] for part in cookie.split("; ") if part.startswith("sa_access=")
    )
    return str(jwt.decode(token, options={"verify_signature": False})["fid"])


def _stage_receipt(
    app: FastAPI,
    profile_id: str,
    *,
    client_id: str | None = None,
    **overrides: Any,
) -> tuple[str, str, str]:
    token, binding_id = mint_binding_token(
        app,
        profile_id=profile_id,
        scopes=["study.stage"],
        stage_enabled=True,
        client_id=client_id or f"harness-{uuid.uuid4().hex[:8]}",
    )
    result = _direct_stage(app, token, _stage_arguments(**overrides))
    assert result.get("status") == "staged", result
    return str(result["receipt_id"]), token, str(binding_id)


def _nonce(seed: str = "n") -> str:
    return (seed * 40)[:40]


def _claim(client: AnonymousTestClient, receipt_id: str, nonce: str) -> Any:
    return client.post(
        f"/api/v1/staged-selections/{receipt_id}/claim",
        json={"claim_nonce": nonce},
    )


def _consume(
    client: AnonymousTestClient, receipt_id: str, nonce: str, retention: str = "excerpt"
) -> Any:
    return client.post(
        f"/api/v1/staged-selections/{receipt_id}/consume",
        json={"claim_nonce": nonce, "retention": retention},
    )


def _discard(client: AnonymousTestClient, receipt_id: str, body: Any = None) -> Any:
    return client.post(
        f"/api/v1/staged-selections/{receipt_id}/discard",
        json={} if body is None else body,
    )


def _family_session(app: FastAPI, email: str) -> tuple[AnonymousTestClient, str, str, str]:
    cookie, csrf, profile = mint_session(app, email, family=True)
    client = _client_for(app, cookie=cookie, csrf=csrf, profile=profile)
    return client, cookie, csrf, profile


def test_machine_bearer_403_anonymous_401_csrf_and_hidden_404(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = _make_app(tmp_path, monkeypatch, mcp_stage_enabled=True)
    with _loopback_client(app):
        client, cookie, _csrf, profile_id = _family_session(app, "authz-stage@study.local")
        receipt_id, token, _binding_id = _stage_receipt(app, profile_id)
        # Anonymous 401.
        anonymous = _client_for(app)
        assert anonymous.get("/api/v1/staged-selections").status_code == 401
        # Machine bearer token on a session route is rejected 403.
        machine = _client_for(app, headers={"Authorization": f"Bearer {token}"})
        assert machine.get("/api/v1/staged-selections").status_code == 403
        machine_post = machine.post(
            f"/api/v1/staged-selections/{receipt_id}/claim",
            json={"claim_nonce": _nonce()},
        )
        assert machine_post.status_code == 403
        # Missing CSRF on POST -> 403.
        no_csrf = _client_for(app, cookie=cookie, profile=profile_id)
        assert _claim(no_csrf, receipt_id, _nonce()).status_code == 403
        # Extra body fields and oversized body -> typed no-store validation/413.
        extra = client.post(
            f"/api/v1/staged-selections/{receipt_id}/claim",
            json={"claim_nonce": _nonce(), "extra": "x"},
        )
        assert extra.status_code == 422
        assert extra.headers.get("cache-control") == "no-store"
        assert extra.json()["detail"]["code"] == "validation_error"
        oversized = client.post(
            f"/api/v1/staged-selections/{receipt_id}/claim",
            content=b'{"claim_nonce":"' + b"a" * 5000 + b'"}',
            headers={"Content-Type": "application/json"},
        )
        assert oversized.status_code == 413
        assert oversized.headers.get("cache-control") == "no-store"
        assert "a" * 100 not in oversized.text
        # Unknown/malformed/foreign receipt IDs are hidden 404 (canonical
        # lowercase hyphenated UUID only).
        for bad_id in (
            "not-a-uuid",
            receipt_id.upper(),
            str(uuid.uuid4()).replace("-", ""),
            str(uuid.uuid4()),
        ):
            missing = client.get(f"/api/v1/staged-selections/{bad_id}")
            assert missing.status_code == 404
            assert missing.json()["detail"]["code"] == "receipt_not_found"
            missing_claim = _claim(client, bad_id, _nonce())
            assert missing_claim.status_code == 404
            assert missing_claim.json()["detail"]["code"] == "receipt_not_found"
        # Discard body is explicitly required and extra-forbidden.
        no_discard_body = client.post(f"/api/v1/staged-selections/{receipt_id}/discard")
        assert no_discard_body.status_code == 422
        assert no_discard_body.headers.get("cache-control") == "no-store"
        assert no_discard_body.json()["detail"]["code"] == "validation_error"
        extra_discard = _discard(client, receipt_id, {"extra": "x"})
        assert extra_discard.status_code == 422
        assert extra_discard.json()["detail"]["code"] == "validation_error"
        # Invalid retention on staged consume remains generic validation_error.
        bad_retention = client.post(
            f"/api/v1/staged-selections/{receipt_id}/consume",
            json={
                "claim_nonce": _nonce(),
                "retention": "STAGE-SENTINEL-RETENTION-INVALID",
            },
        )
        assert bad_retention.status_code == 422
        assert bad_retention.json()["detail"]["code"] == "validation_error"
        assert "retention_requires_excerpt" not in bad_retention.text
        assert "inference" not in bad_retention.text.lower()
        foreign_client, _fc, _fcsrf, _fprofile = _family_session(app, "foreign-stage@study.local")
        foreign_get = foreign_client.get(f"/api/v1/staged-selections/{receipt_id}")
        assert foreign_get.status_code == 404
        assert foreign_get.json()["detail"]["code"] == "receipt_not_found"
        assert receipt_id not in foreign_get.text
        # List is active-profile scoped and metadata only (no content).
        listing = client.get("/api/v1/staged-selections?status=pending&limit=1")
        assert listing.status_code == 200
        assert listing.headers.get("cache-control") == "no-store"
        assert listing.headers.get("pragma") == "no-cache"
        body = listing.json()
        assert body["items"][0]["id"] == receipt_id
        assert "selection" not in body["items"][0]
        assert "Stage selection text" not in listing.text
        assert listing.json()["items"][0]["claim_path"].startswith("/selections?receipt=")


def test_claim_consume_discard_concurrency_and_evidence_provenance(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = _make_app(tmp_path, monkeypatch, mcp_stage_enabled=True)
    with _loopback_client(app):
        client, cookie, csrf, profile_id = _family_session(app, "claim-stage@study.local")
        course_id, node_id = _seed_course(app, profile_id)
        receipt_id, _token, binding_id = _stage_receipt(
            app,
            profile_id,
            course_id=course_id,
            node_id=node_id,
            text="Provenance selection text",
            selection={
                "kind": "text",
                "label": "Provenance label",
                "text": "Provenance selection text",
                "redacted": False,
                "locator": {
                    "start": [0, 0],
                    "end": [0, 10],
                    "revision": "snapshot",
                },
            },
        )
        nonce = _nonce("c")
        first = _claim(client, receipt_id, nonce)
        assert first.status_code == 200, first.text
        assert first.headers.get("cache-control") == "no-store"
        preview = first.json()
        assert preview["status"] == "claimed"
        assert preview["selection"]["text"] == "Provenance selection text"
        assert preview["client"]["client_kind"] == "harness"
        assert preview["created_via"] == "external_harness"
        assert preview["provenance"]["client_binding_id"] == binding_id
        assert preview["suggested_course_id"] == course_id
        assert preview["suggested_node_id"] == node_id
        # Same session+nonce returns preview idempotently, no expiry extension.
        replay = _claim(client, receipt_id, nonce)
        assert replay.status_code == 200
        assert replay.json() == preview
        # Another session/nonce cannot claim.
        other_client, _oc, _ocsrf, _oprofile = _family_session(app, "claim-stage-other@study.local")
        assert _claim(other_client, receipt_id, _nonce("x")).status_code == 404
        same_profile_other = _client_for(app, cookie=cookie, csrf=csrf, profile=profile_id)
        assert _claim(same_profile_other, receipt_id, _nonce("x")).status_code == 409
        # Concurrent claims with different nonces: exactly one wins.
        receipt2, _t2, _b2 = _stage_receipt(app, profile_id)
        family_id = _family_id(cookie)
        identity = SessionIdentity(
            "family",
            STAGE_SESSION_FAMILY_DOMAIN,
            family_id,
        )
        results: list[str] = []
        import threading

        def worker(index: int) -> None:
            nonce_i = _nonce(f"w{index}")
            try:
                with app.state.session_factory() as session:
                    stage_selection.claim_receipt(
                        session,
                        profile_id=profile_id,
                        receipt_id=receipt2,
                        claim_nonce=nonce_i,
                        identity=identity,
                        snapshot=app.state.mcp_stage_flag_snapshot,
                        stage_store=app.state.stage_selections,
                    )
                results.append("ok")
            except stage_selection.StageActionError as error:
                results.append(error.code)

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=10)
        assert sorted(results) == ["ok", "receipt_already_claimed"]
        # Consume excerpt creates one canonical receipt evidence row.
        consumed = _consume(client, receipt_id, nonce, "excerpt")
        assert consumed.status_code == 200, consumed.text
        body = consumed.json()
        assert body["status"] == "consumed"
        evidence_id = body["result_evidence_id"]
        assert evidence_id
        with app.state.session_factory() as session:
            evidence = session.get(StudyEvidence, evidence_id)
            assert evidence is not None
            assert evidence.evidence_kind == "receipt"
            assert evidence.created_via == "external_harness"
            assert evidence.client_binding_id == binding_id
            assert evidence.retention == "excerpt"
            assert evidence.quote == "Provenance selection text"
            assert evidence.quote_mac is not None and evidence.mac_key_version
            assert evidence.locator_schema_version == 3
            assert evidence.locator is not None
            assert evidence.locator["coordinate_space"] == "external"
            assert evidence.locator["line_start"] == 0
            assert evidence.locator["column_end"] == 10
            assert evidence.locator["revision"] == "snapshot"
            assert evidence.verification_state == "unverified"
            row = session.get(ContextReceipt, receipt_id)
            assert row is not None and row.status == "consumed"
            assert row.retention == "excerpt"
            assert row.result_evidence_id == evidence_id
        evidence_response = client.get(f"/api/v1/evidence/{evidence_id}")
        assert evidence_response.status_code == 200, evidence_response.text
        payload = evidence_response.json()
        assert payload["client_binding_id"] == binding_id
        assert payload["created_via"] == "external_harness"
        assert "client_id" not in payload and "client_kind" not in payload
        # Another nonce/different retention conflicts.
        assert _consume(client, receipt_id, _nonce("x"), "excerpt").status_code == 409
        assert _consume(client, receipt_id, nonce, "reference_only").status_code == 409
        # Repeat same consume is idempotent and creates no second row.
        repeat = _consume(client, receipt_id, nonce, "excerpt")
        assert repeat.status_code == 200
        assert repeat.json() == body
        with app.state.session_factory() as session:
            assert len(list(session.scalars(select(StudyEvidence)))) == 1
        # Discard staged receipt is idempotent, creates nothing; consumed conflict.
        discard_receipt_id, _t3, _b3 = _stage_receipt(app, profile_id)
        discarded = _discard(client, discard_receipt_id)
        assert discarded.status_code == 200, discarded.text
        assert discarded.json()["status"] == "discarded"
        assert _discard(client, discard_receipt_id).status_code == 200
        assert _discard(client, receipt_id).status_code == 409
        with app.state.session_factory() as session:
            assert len(list(session.scalars(select(StudyEvidence)))) == 1
        # Redacted and reference_only retention clear quote/locator as required.
        redacted_receipt, _t4, _b4 = _stage_receipt(app, profile_id)
        nonce_r = _nonce("r")
        assert _claim(client, redacted_receipt, nonce_r).status_code == 200
        redacted = _consume(client, redacted_receipt, nonce_r, "redacted")
        assert redacted.status_code == 200, redacted.text
        with app.state.session_factory() as session:
            red_ev = session.get(StudyEvidence, redacted.json()["result_evidence_id"])
            assert red_ev is not None
            assert red_ev.quote is None and red_ev.quote_mac is None
            assert red_ev.locator is None
            assert red_ev.locator_schema_version == 3
        ref_receipt, _t5, _b5 = _stage_receipt(
            app,
            profile_id,
            selection={
                "kind": "text",
                "text": "ref text",
                "redacted": False,
                "locator": {
                    "start": [0, 0],
                    "end": [0, 3],
                    "revision": "unsaved",
                },
            },
        )
        nonce_ref = _nonce("f")
        assert _claim(client, ref_receipt, nonce_ref).status_code == 200
        reference = _consume(client, ref_receipt, nonce_ref, "reference_only")
        assert reference.status_code == 200, reference.text
        with app.state.session_factory() as session:
            ref_ev = session.get(StudyEvidence, reference.json()["result_evidence_id"])
            assert ref_ev is not None
            assert ref_ev.quote is None and ref_ev.quote_mac is None
            assert ref_ev.locator is not None
            assert ref_ev.locator["coordinate_space"] == "external"
            assert ref_ev.locator["revision"] == "unsaved"


def test_consume_repeat_retention_and_recovery(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = _make_app(tmp_path, monkeypatch, mcp_stage_enabled=True)
    with _loopback_client(app):
        client, _cookie, _csrf, profile_id = _family_session(app, "repeat-consume@study.local")
        receipt_id, _token, _binding_id = _stage_receipt(app, profile_id)
        nonce = _nonce("p")
        assert _claim(client, receipt_id, nonce).status_code == 200
        first = _consume(client, receipt_id, nonce, "excerpt")
        assert first.status_code == 200
        result = first.json()
        # Payload loss/recovery (store cleared) still returns stored result.
        app.state.stage_selections.clear_all()
        again = _consume(client, receipt_id, nonce, "excerpt")
        assert again.status_code == 200
        assert again.json() == result
        assert _consume(client, receipt_id, nonce, "redacted").status_code == 409
        with app.state.session_factory() as session:
            row = session.get(ContextReceipt, receipt_id)
            assert row is not None and row.retention == "excerpt"


def test_concurrent_consume_races_same_different_nonce_retention_and_discard(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = _make_app(tmp_path, monkeypatch, mcp_stage_enabled=True)
    with _loopback_client(app):
        client, cookie, _csrf, profile_id = _family_session(app, "consume-race@study.local")
        family_id = _family_id(cookie)
        identity = SessionIdentity("family", STAGE_SESSION_FAMILY_DOMAIN, family_id)
        import threading

        def claimed_receipt(nonce_seed: str) -> tuple[str, str]:
            receipt_id, _t, _b = _stage_receipt(app, profile_id)
            nonce = _nonce(nonce_seed)
            assert _claim(client, receipt_id, nonce).status_code == 200
            return receipt_id, nonce

        def run_consume(
            receipt_id: str, nonce_a: str, ret_a: str, nonce_b: str, ret_b: str
        ) -> tuple[list[Any], list[Any]]:
            barrier = threading.Barrier(2)
            results: list[Any] = []
            errors: list[str] = []

            def worker(nonce: str, retention: str) -> None:
                barrier.wait()
                try:
                    with app.state.session_factory() as session:
                        outcome = stage_selection.consume_receipt(
                            session,
                            profile_id=profile_id,
                            receipt_id=receipt_id,
                            claim_nonce=nonce,
                            retention=retention,
                            identity=identity,
                            snapshot=app.state.mcp_stage_flag_snapshot,
                            stage_store=app.state.stage_selections,
                        )
                    results.append(outcome)
                except stage_selection.StageActionError as error:
                    errors.append(error.code)

            threads = [
                threading.Thread(target=worker, args=(nonce_a, ret_a)),
                threading.Thread(target=worker, args=(nonce_b, ret_b)),
            ]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(timeout=15)
            return results, [str(item) for item in errors]

        # Same nonce+retention: both return the same stored result, one evidence.
        receipt_same, nonce_same = claimed_receipt("s")
        results, errors = run_consume(receipt_same, nonce_same, "excerpt", nonce_same, "excerpt")
        assert errors == []
        assert len(results) == 2
        assert results[0]["result_evidence_id"] == results[1]["result_evidence_id"]
        assert results[0]["retention"] == "excerpt"
        with app.state.session_factory() as db:
            rows = list(
                db.scalars(
                    select(StudyEvidence).where(
                        StudyEvidence.profile_id == profile_id,
                        StudyEvidence.id == results[0]["result_evidence_id"],
                    )
                )
            )
            assert len(rows) == 1
        # Different retention: one succeeds, one 409 receipt_conflict.
        receipt_ret, nonce_ret = claimed_receipt("r")
        results, errors = run_consume(
            receipt_ret, nonce_ret, "excerpt", nonce_ret, "reference_only"
        )
        assert len(results) == 1 and errors == ["receipt_conflict"]
        with app.state.session_factory() as db:
            consumed_count = len(
                list(
                    db.scalars(select(StudyEvidence).where(StudyEvidence.profile_id == profile_id))
                )
            )
        assert consumed_count == 2
        # Different nonce: one succeeds, one 409 receipt_conflict.
        receipt_nonce, nonce_one = claimed_receipt("n")
        nonce_two = _nonce("m")
        results, errors = run_consume(receipt_nonce, nonce_one, "excerpt", nonce_two, "excerpt")
        assert len(results) == 1 and errors == ["receipt_conflict"]
        # Consume-vs-discard: one succeeds, the other conflicts; at most one row.
        receipt_race, nonce_race = claimed_receipt("d")

        def discard_worker(results_box: list[Any], errors_box: list[str]) -> None:
            try:
                with app.state.session_factory() as db:
                    outcome = stage_selection.discard_receipt(
                        db,
                        profile_id=profile_id,
                        receipt_id=receipt_race,
                        identity=identity,
                        snapshot=app.state.mcp_stage_flag_snapshot,
                        stage_store=app.state.stage_selections,
                    )
                results_box.append(outcome)
            except stage_selection.StageActionError as error:
                errors_box.append(error.code)

        barrier = threading.Barrier(2)
        consume_results: list[Any] = []
        consume_errors: list[str] = []
        discard_results: list[Any] = []
        discard_errors: list[str] = []

        def consume_worker() -> None:
            barrier.wait()
            try:
                with app.state.session_factory() as db:
                    outcome = stage_selection.consume_receipt(
                        db,
                        profile_id=profile_id,
                        receipt_id=receipt_race,
                        claim_nonce=nonce_race,
                        retention="excerpt",
                        identity=identity,
                        snapshot=app.state.mcp_stage_flag_snapshot,
                        stage_store=app.state.stage_selections,
                    )
                consume_results.append(outcome)
            except stage_selection.StageActionError as error:
                consume_errors.append(error.code)

        def discard_race_worker() -> None:
            barrier.wait()
            discard_worker(discard_results, discard_errors)

        threads = [
            threading.Thread(target=consume_worker),
            threading.Thread(target=discard_race_worker),
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=15)
        assert len(consume_results) + len(discard_results) == 1
        assert len(consume_errors) + len(discard_errors) == 1
        assert (consume_errors + discard_errors)[0] == "receipt_conflict"
        with app.state.session_factory() as db:
            row = db.get(ContextReceipt, receipt_race)
            assert row is not None
            assert row.status in {"consumed", "discarded"}


def test_consume_repeat_branch_and_deleted_evidence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = _make_app(tmp_path, monkeypatch, mcp_stage_enabled=True)
    with _loopback_client(app):
        client, _cookie, _csrf, profile_id = _family_session(app, "deleted-evidence@study.local")
        receipt_id, _token, _binding_id = _stage_receipt(app, profile_id)
        nonce = _nonce("d")
        assert _claim(client, receipt_id, nonce).status_code == 200
        consumed = _consume(client, receipt_id, nonce, "excerpt")
        assert consumed.status_code == 200
        body = consumed.json()
        evidence_id = body["result_evidence_id"]
        with app.state.session_factory() as session:
            evidence = session.get(StudyEvidence, evidence_id)
            assert evidence is not None
            session.delete(evidence)
            session.commit()
            assert session.get(StudyEvidence, evidence_id) is None
        app.state.stage_selections.clear_all()
        repeat = _consume(client, receipt_id, nonce, "excerpt")
        assert repeat.status_code == 200
        assert repeat.json() == {
            "receipt_id": receipt_id,
            "status": "consumed",
            "result_evidence_id": evidence_id,
            "retention": "excerpt",
        }
        with app.state.session_factory() as session:
            assert session.get(StudyEvidence, evidence_id) is None
            assert list(session.scalars(select(StudyEvidence))) == []


def test_session_family_refresh_rotation_local_boot_and_revocation_paths(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = _make_app(tmp_path, monkeypatch, mcp_stage_enabled=True)
    with _loopback_client(app):
        # Create a password user, then log in for a real refresh family.
        _c, _csrf, profile_id = mint_session(app, "rotate-stage@study.local", family=True)
        login_client = AnonymousTestClient(
            app,
            base_url="http://127.0.0.1:8123",
            headers={"Host": "127.0.0.1:8123"},
        )
        login = login_client.post(
            "/api/v1/auth/login",
            json={
                "email": "rotate-stage@study.local",
                "password": "fixture-password-study",
            },
            headers={"Origin": "http://127.0.0.1:8123"},
        )
        assert login.status_code == 200, login.text
        login_csrf = login_client.cookies.get("sa_csrf") or ""
        login_client.headers.update(
            {
                "X-CSRF-Token": login_csrf,
                "X-Profile-Id": profile_id,
            }
        )
        receipt_id, _token, _binding_id = _stage_receipt(app, profile_id)
        nonce = _nonce("z")
        claimed = _claim(login_client, receipt_id, nonce)
        assert claimed.status_code == 200, claimed.text
        # Refresh rotation keeps the same family id, so idempotent claim works.
        rotated = login_client.post(
            "/api/v1/auth/refresh", headers={"Origin": "http://127.0.0.1:8123"}
        )
        assert rotated.status_code == 200, rotated.text
        login_client.headers["X-CSRF-Token"] = login_client.cookies.get("sa_csrf") or ""
        replay = _claim(login_client, receipt_id, nonce)
        assert replay.status_code == 200
        assert replay.json() == claimed.json()
        # A second login family cannot claim/consume/discard the same receipt.
        second = AnonymousTestClient(app)
        login2 = second.post(
            "/api/v1/auth/login",
            json={
                "email": "rotate-stage@study.local",
                "password": "fixture-password-study",
            },
            headers={"Origin": "http://127.0.0.1:8123"},
        )
        assert login2.status_code == 200, login2.text
        second.headers.update(
            {
                "X-CSRF-Token": second.cookies.get("sa_csrf") or "",
                "X-Profile-Id": profile_id,
            }
        )
        assert _claim(second, receipt_id, _nonce("q")).status_code == 409
        assert _consume(second, receipt_id, nonce, "excerpt").status_code == 409
        assert _discard(second, receipt_id).status_code == 409
        # Familyless non-local-boot session fails closed session_unavailable.
        famless_cookie, famless_csrf, famless_profile = mint_session(app, "familyless@study.local")
        famless = _client_for(
            app,
            cookie=famless_cookie,
            csrf=famless_csrf,
            profile=famless_profile,
        )
        famless_receipt, _ft, _fb = _stage_receipt(app, famless_profile)
        denied = _claim(famless, famless_receipt, _nonce("u"))
        assert denied.status_code == 403
        assert denied.json()["detail"]["code"] == "session_unavailable"
        # Desktop local-boot familyless identity works for claim.
        kit = app.state.auth
        owner = kit.provision_owner()
        kit.ensure_profile(owner.id)
        with app.state.session_factory() as session:
            owner_profile = str(get_or_create_default(session, owner.id).id)
        access, _refresh, csrf = issue_session(
            kit,
            owner,
            auth_mode=AuthMode.LOCAL_BOOT,
            label="desktop",
            with_refresh=False,
        )
        local_client = AnonymousTestClient(
            app,
            headers={
                "Cookie": f"sa_access={access}; sa_csrf={csrf}",
                "X-CSRF-Token": csrf,
                "X-Profile-Id": owner_profile,
            },
        )
        local_receipt, _lt, _lb = _stage_receipt(app, owner_profile)
        local_claim = _claim(local_client, local_receipt, _nonce("l"))
        assert local_claim.status_code == 200, local_claim.text
        assert local_claim.json()["status"] == "claimed"
        # App restart changes the local-boot identity; old local-boot payloads
        # are gone on restart anyway.
        old_boot = app.state.app_boot_id
        assert isinstance(old_boot, str) and old_boot
        identity_a = stage_selection.resolve_claim_session_identity(
            type(
                "P", (), {"user_id": owner.id, "family_id": None, "auth_mode": AuthMode.LOCAL_BOOT}
            )(),
            app_state=app.state,
        )
        assert identity_a.value.endswith(old_boot)


def test_session_family_rotation_revoke_readable_and_unreadable_stored_version(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.services.platform import evidence as evidence_service
    from app.services.study.stage_selection_store import StageSelectionStore

    app = _make_app(tmp_path, monkeypatch, mcp_stage_enabled=True)
    original_readable = evidence_service._readable_mac_versions
    try:
        with _loopback_client(app):
            client, cookie, _csrf, profile_id = _family_session(app, "rotation-revoke@study.local")
            family_id = _family_id(cookie)
            # Active new version with no stored entries must not fail or purge.
            monkeypatch.setattr(evidence_service, "_readable_mac_versions", lambda: ("v2",))
            with app.state.session_factory() as session:
                assert (
                    stage_selection.expire_receipts_for_session_family(session, family_id=family_id)
                    == []
                )
            assert StageSelectionStore().clear_session_family(family_id) == 0
            # Readable previous version matches through stored claim version.
            receipt1, _t1, _b1 = _stage_receipt(app, profile_id)
            nonce1 = _nonce("1")
            assert _claim(client, receipt1, nonce1).status_code == 200
            monkeypatch.setattr(
                evidence_service,
                "_readable_mac_versions",
                lambda: ("v2", "v1"),
            )
            with app.state.session_factory() as session:
                expired_rows = stage_selection.expire_receipts_for_session_family(
                    session, family_id=family_id
                )
                session.commit()
                assert expired_rows == [receipt1]
                row = session.get(ContextReceipt, receipt1)
                assert row is not None and row.status == "expired"
                assert row.expire_reason == "session_ended"
            assert app.state.stage_selections.clear_session_family(family_id) == 1
            # Stored version whose key is unreadable fails closed by explicitly
            # clearing/expiring the affected entries instead of leaving them.
            receipt2, _t2, _b2 = _stage_receipt(app, profile_id)
            nonce2 = _nonce("2")
            monkeypatch.setattr(
                evidence_service,
                "_readable_mac_versions",
                lambda: original_readable(),
            )
            assert _claim(client, receipt2, nonce2).status_code == 200
            monkeypatch.setattr(evidence_service, "_readable_mac_versions", lambda: ("v2",))
            with app.state.session_factory() as session:
                expired_unreadable = stage_selection.expire_receipts_for_session_family(
                    session, family_id=family_id
                )
                session.commit()
                assert expired_unreadable == [receipt2]
                row2 = session.get(ContextReceipt, receipt2)
                assert row2 is not None and row2.status == "expired"
                assert row2.expire_reason == "session_ended"
            assert app.state.stage_selections.clear_session_family(family_id) == 1
            assert app.state.stage_selections.get(receipt2) is None
    finally:
        monkeypatch.setattr(evidence_service, "_readable_mac_versions", original_readable)


def test_logout_observer_paths_and_refresh_only_401_residual(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = _make_app(tmp_path, monkeypatch, mcp_stage_enabled=True)
    with _loopback_client(app):
        client, _cookie, _csrf, profile_id = _family_session(app, "logout-stage@study.local")
        staged_id, _t1, _b1 = _stage_receipt(app, profile_id)
        claimed_id, _t2, _b2 = _stage_receipt(app, profile_id)
        nonce = _nonce("k")
        assert _claim(client, claimed_id, nonce).status_code == 200
        # Logout clears all user payloads and expires staged/claimed receipts.
        logged_out = client.post("/api/v1/auth/logout")
        assert logged_out.status_code == 200, logged_out.text
        assert app.state.stage_selections.get(staged_id) is None
        assert app.state.stage_selections.get(claimed_id) is None
        with app.state.session_factory() as session:
            for rid in (staged_id, claimed_id):
                row = session.get(ContextReceipt, rid)
                assert row is not None
                assert row.status == "expired"
                assert row.expire_reason == "session_ended"
        # Refresh-only logout returns 401 and leaves the session live: receipt
        # remains claimable until TTL (documented accepted residual).
        _c, _csrf, profile2 = mint_session(app, "refresh-only@study.local", family=True)
        refresh_client = AnonymousTestClient(app)
        login = refresh_client.post(
            "/api/v1/auth/login",
            json={
                "email": "refresh-only@study.local",
                "password": "fixture-password-study",
            },
            headers={"Origin": "http://127.0.0.1:8123"},
        )
        assert login.status_code == 200, login.text
        refresh_token = refresh_client.cookies.get("sa_refresh")
        assert refresh_token
        refresh_client.headers.update(
            {
                "X-CSRF-Token": refresh_client.cookies.get("sa_csrf") or "",
                "X-Profile-Id": profile2,
            }
        )
        residual_receipt, _rt, _rb = _stage_receipt(app, profile2)
        refresh_only = AnonymousTestClient(
            app,
            headers={
                "Cookie": (
                    f"sa_refresh={refresh_token}; sa_csrf={refresh_client.cookies.get('sa_csrf')}"
                ),
                "X-CSRF-Token": refresh_client.cookies.get("sa_csrf") or "",
                "X-Profile-Id": profile2,
            },
        )
        refused = refresh_only.post("/api/v1/auth/logout")
        assert refused.status_code == 401
        with app.state.session_factory() as session:
            row = session.get(ContextReceipt, residual_receipt)
            assert row is not None and row.status == "staged"
        assert app.state.stage_selections.get(residual_receipt) is not None
        # Still claimable by the live session until TTL.
        assert _claim(refresh_client, residual_receipt, _nonce("r")).status_code == 200
        # Bounded TTL residual: advancing the receipt expiry expires it.
        with app.state.session_factory() as session:
            row = session.get(ContextReceipt, residual_receipt)
            assert row is not None
            now = datetime.now(UTC)
            row.created_at = now - timedelta(hours=1)
            row.updated_at = now - timedelta(hours=1)
            row.expires_at = now - timedelta(seconds=1)
            row.purge_after = now + timedelta(hours=1)
            session.commit()
        expired_client = _client_for(
            app,
            cookie=(
                f"sa_access={refresh_client.cookies.get('sa_access')}; "
                f"sa_csrf={refresh_client.cookies.get('sa_csrf')}"
            ),
            csrf=refresh_client.cookies.get("sa_csrf"),
            profile=profile2,
        )
        expired = _claim(expired_client, residual_receipt, _nonce("r"))
        assert expired.status_code == 410
        assert expired.json()["detail"]["code"] == "receipt_expired"
        # Per-session revoke clears that family's payload/claimed receipt only.
        cookie_a, csrf_a, profile_a = mint_session(app, "per-session@study.local", family=True)
        client_a = _client_for(app, cookie=cookie_a, csrf=csrf_a, profile=profile_a)
        cookie_b, csrf_b, profile_b = mint_session(app, "per-session@study.local", family=True)
        client_b = _client_for(app, cookie=cookie_b, csrf=csrf_b, profile=profile_b)
        family_a = _family_id(cookie_a)
        receipt_a, _ta, _ba = _stage_receipt(app, profile_a)
        assert _claim(client_a, receipt_a, _nonce("a")).status_code == 200
        receipt_b, _tb, _bb = _stage_receipt(app, profile_b)
        assert _claim(client_b, receipt_b, _nonce("b")).status_code == 200
        revoked = client_b.delete(f"/api/v1/me/sessions/{family_a}")
        assert revoked.status_code == 204, revoked.text
        assert app.state.stage_selections.get(receipt_a) is None
        assert app.state.stage_selections.get(receipt_b) is not None
        with app.state.session_factory() as session:
            row_a = session.get(ContextReceipt, receipt_a)
            row_b = session.get(ContextReceipt, receipt_b)
            assert row_a is not None and row_a.status == "expired"
            assert row_a.expire_reason == "session_ended"
            assert row_b is not None and row_b.status == "claimed"
        # Literal revoke-others is never treated as a family id.
        assert client_b.delete("/api/v1/me/sessions/revoke-others").status_code == 404
        assert app.state.stage_selections.get(receipt_b) is not None


def test_logout_observer_pre_app_fallback_logout_all_pinned(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = _make_app(tmp_path, monkeypatch, mcp_stage_enabled=True)
    with _loopback_client(app):
        client, _cookie, _csrf, profile_id = _family_session(app, "logout-all-stage@study.local")
        staged_id, _t, _b = _stage_receipt(app, profile_id)
        claimed_id, _t2, _b2 = _stage_receipt(app, profile_id)
        nonce = _nonce("o")
        assert _claim(client, claimed_id, nonce).status_code == 200
        logged_all = client.post("/api/v1/auth/logout-all")
        assert logged_all.status_code == 200, logged_all.text
        assert app.state.stage_selections.get(staged_id) is None
        assert app.state.stage_selections.get(claimed_id) is None
        with app.state.session_factory() as session:
            for rid in (staged_id, claimed_id):
                row = session.get(ContextReceipt, rid)
                assert row is not None
                assert row.status == "expired"
                assert row.expire_reason == "session_ended"
        # Direct middleware fallback test: post-app principal is gone (token
        # version bumped), so cleanup must use the pre-app full principal.
        cookie2, _csrf2, profile2 = mint_session(app, "logout-fallback@study.local", family=True)
        fallback_receipt, _ft, _fb = _stage_receipt(app, profile2)

        async def inner(scope: Any, receive: Any, send: Any) -> None:
            del receive
            if isinstance(scope.get("state"), dict):
                scope["state"].pop("nx_principal", None)
            await send(
                {
                    "type": "http.response.start",
                    "status": 200,
                    "headers": [(b"content-type", b"application/json")],
                }
            )
            await send({"type": "http.response.body", "body": b"{}"})

        middleware = RequestIdMiddleware(inner)
        scope = {
            "type": "http",
            "method": "POST",
            "path": "/api/v1/auth/logout-all",
            "headers": [(b"cookie", cookie2.encode("latin-1"))],
            "state": {},
            "app": app,
        }

        async def receive() -> dict[str, Any]:
            return {"type": "http.request", "body": b"", "more_body": False}

        async def send(_message: Any) -> None:
            return None

        import anyio

        anyio.run(middleware, scope, receive, send)
        assert app.state.stage_selections.get(fallback_receipt) is None
        with app.state.session_factory() as session:
            row = session.get(ContextReceipt, fallback_receipt)
            assert row is not None and row.status == "expired"
            assert row.expire_reason == "session_ended"


def test_logout_observer_trailing_slash_redirect_and_foreign_family_refusal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = _make_app(tmp_path, monkeypatch, mcp_stage_enabled=True)
    with _loopback_client(app):
        victim_cookie, victim_csrf, victim_profile = mint_session(
            app, "trailing-victim@study.local", family=True
        )
        attacker_cookie, attacker_csrf, attacker_profile = mint_session(
            app, "trailing-attacker@study.local", family=True
        )
        victim_client = _client_for(
            app,
            cookie=victim_cookie,
            csrf=victim_csrf,
            profile=victim_profile,
        )
        victim_family = _family_id(victim_cookie)
        victim_receipt, _vt, _vb = _stage_receipt(app, victim_profile)
        assert _claim(victim_client, victim_receipt, _nonce("v")).status_code == 200
        # Trailing slash produces a 307 redirect route; the observer must not
        # treat that redirect or the slash-normalized path as a successful revoke.
        no_redirect_attacker = AnonymousTestClient(
            app,
            follow_redirects=False,
            headers={
                "Cookie": attacker_cookie,
                "X-CSRF-Token": attacker_csrf,
                "X-Profile-Id": attacker_profile,
            },
        )
        slash_foreign = no_redirect_attacker.delete(f"/api/v1/me/sessions/{victim_family}/")
        assert slash_foreign.status_code in (307, 404)
        assert app.state.stage_selections.get(victim_receipt) is not None
        with app.state.session_factory() as db:
            row = db.get(ContextReceipt, victim_receipt)
            assert row is not None and row.status == "claimed"
        # Even without trailing slash, a foreign family id is never purged by
        # the observer (endpoint 404 + ownership check defense).
        foreign = no_redirect_attacker.delete(f"/api/v1/me/sessions/{victim_family}")
        assert foreign.status_code == 404
        assert app.state.stage_selections.get(victim_receipt) is not None
        # Synthetic 204 inner response cannot bypass the middleware ownership check.
        import anyio

        async def inner(scope: Any, receive: Any, send: Any) -> None:
            del receive
            await send(
                {
                    "type": "http.response.start",
                    "status": 204,
                    "headers": [],
                }
            )
            await send({"type": "http.response.body", "body": b""})

        middleware = RequestIdMiddleware(inner)
        scope = {
            "type": "http",
            "method": "DELETE",
            "path": f"/api/v1/me/sessions/{victim_family}",
            "headers": [
                (b"cookie", attacker_cookie.encode("latin-1")),
                (b"x-stage-test", b"1"),
            ],
            "state": {},
            "app": app,
        }

        async def receive() -> dict[str, Any]:
            return {"type": "http.request", "body": b"", "more_body": False}

        async def send(_message: Any) -> None:
            return None

        anyio.run(middleware, scope, receive, send)
        assert app.state.stage_selections.get(victim_receipt) is not None
        with app.state.session_factory() as db:
            row = db.get(ContextReceipt, victim_receipt)
            assert row is not None and row.status == "claimed"
        # Owner cleanup still works on the canonical DELETE route.
        owner_client = AnonymousTestClient(
            app,
            follow_redirects=False,
            headers={
                "Cookie": victim_cookie,
                "X-CSRF-Token": victim_csrf,
                "X-Profile-Id": victim_profile,
            },
        )
        revoked = owner_client.delete(f"/api/v1/me/sessions/{victim_family}")
        assert revoked.status_code == 204, revoked.text
        assert app.state.stage_selections.get(victim_receipt) is None
        with app.state.session_factory() as db:
            row = db.get(ContextReceipt, victim_receipt)
            assert row is not None and row.status == "expired"
            assert row.expire_reason == "session_ended"


def test_concurrent_claim_then_per_session_revoke_race(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = _make_app(tmp_path, monkeypatch, mcp_stage_enabled=True)
    with _loopback_client(app):
        cookie_a, _csrf_a, profile_a = mint_session(
            app, "claim-revoke-race@study.local", family=True
        )
        cookie_b, csrf_b, profile_b = mint_session(
            app, "claim-revoke-race@study.local", family=True
        )
        client_b = _client_for(app, cookie=cookie_b, csrf=csrf_b, profile=profile_b)
        family_a = _family_id(cookie_a)
        identity = SessionIdentity("family", STAGE_SESSION_FAMILY_DOMAIN, family_a)
        receipt_id, _t, _b = _stage_receipt(app, profile_a)
        import threading

        barrier = threading.Barrier(2)
        results: list[str] = []

        def claim_worker(index: int) -> None:
            barrier.wait()
            nonce_i = _nonce(f"w{index}")
            try:
                with app.state.session_factory() as session:
                    stage_selection.claim_receipt(
                        session,
                        profile_id=profile_a,
                        receipt_id=receipt_id,
                        claim_nonce=nonce_i,
                        identity=identity,
                        snapshot=app.state.mcp_stage_flag_snapshot,
                        stage_store=app.state.stage_selections,
                    )
                results.append("ok")
            except stage_selection.StageActionError as error:
                results.append(error.code)

        threads = [threading.Thread(target=claim_worker, args=(i,)) for i in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=10)
        assert sorted(results) == ["ok", "receipt_already_claimed"]
        assert app.state.stage_selections.get(receipt_id) is not None
        # The losing concurrent claim must not have wiped the winner's
        # session-family index: revoking family A must still clear the payload.
        revoked = client_b.delete(f"/api/v1/me/sessions/{family_a}")
        assert revoked.status_code == 204, revoked.text
        assert app.state.stage_selections.get(receipt_id) is None
        with app.state.session_factory() as db:
            row = db.get(ContextReceipt, receipt_id)
            assert row is not None
            assert row.status == "expired"
            assert row.expire_reason == "session_ended"


def test_logout_observer_full_pre_app_principal_revoke_others(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = _make_app(tmp_path, monkeypatch, mcp_stage_enabled=True)
    with _loopback_client(app):
        cookie_a, csrf_a, profile_a = mint_session(app, "revoke-others@study.local", family=True)
        cookie_b, csrf_b, profile_b = mint_session(app, "revoke-others@study.local", family=True)
        client_a = _client_for(app, cookie=cookie_a, csrf=csrf_a, profile=profile_a)
        client_b = _client_for(app, cookie=cookie_b, csrf=csrf_b, profile=profile_b)
        family_a = _family_id(cookie_a)
        family_b = _family_id(cookie_b)
        receipt_a, _ta, _ba = _stage_receipt(app, profile_a)
        receipt_b, _tb, _bb = _stage_receipt(app, profile_b)
        staged_c, _tc, _bc = _stage_receipt(app, profile_b)
        assert _claim(client_a, receipt_a, _nonce("a")).status_code == 200
        assert _claim(client_b, receipt_b, _nonce("b")).status_code == 200
        # revoke-others with family B keeps B's claimed payload/receipt and
        # expires A's claimed receipt + any staged payloads.
        revoked = client_b.post("/api/v1/me/sessions/revoke-others")
        assert revoked.status_code == 200, revoked.text
        assert revoked.json()["revoked"] >= 1
        assert app.state.stage_selections.get(receipt_b) is not None
        assert app.state.stage_selections.get(receipt_a) is None
        assert app.state.stage_selections.get(staged_c) is None
        with app.state.session_factory() as session:
            row_a = session.get(ContextReceipt, receipt_a)
            row_b = session.get(ContextReceipt, receipt_b)
            row_c = session.get(ContextReceipt, staged_c)
            assert row_a is not None and row_a.status == "expired"
            assert row_a.expire_reason == "session_ended"
            assert row_b is not None and row_b.status == "claimed"
            assert row_c is not None and row_c.status == "expired"
            assert row_c.expire_reason == "session_ended"
        # The caller's family id was never treated as a literal path segment
        # family id: revoke-others did not clear family B's claimed payload.
        assert family_a != family_b
        # Caller can still consume its receipt.
        assert _consume(client_b, receipt_b, _nonce("b"), "excerpt").status_code == 200


def test_provenance_chip_revoked_deleted_binding_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = _make_app(tmp_path, monkeypatch, mcp_stage_enabled=True)
    with _loopback_client(app):
        client, _cookie, _csrf, profile_id = _family_session(app, "provenance-chip@study.local")
        receipt_id, _token, binding_id = _stage_receipt(
            app, profile_id, client_id="provenance-harness"
        )
        nonce = _nonce("v")
        assert _claim(client, receipt_id, nonce).status_code == 200
        consumed = _consume(client, receipt_id, nonce, "excerpt")
        assert consumed.status_code == 200
        evidence_id = consumed.json()["result_evidence_id"]
        shown = client.get(f"/api/v1/evidence/{evidence_id}")
        assert shown.status_code == 200
        assert shown.json()["client_binding_id"] == binding_id
        assert shown.json()["created_via"] == "external_harness"
        # Revoking the binding keeps the binding row id on existing evidence.
        revoked = client.post(f"/api/v1/me/mcp-clients/{binding_id}/revoke")
        assert revoked.status_code == 200, revoked.text
        still = client.get(f"/api/v1/evidence/{evidence_id}")
        assert still.status_code == 200
        assert still.json()["client_binding_id"] == binding_id
        assert "client_id" not in still.json() and "client_kind" not in still.json()
        # Deleting the binding sets client_binding_id NULL (fallback to created_via).
        with app.state.session_factory() as session:
            binding = session.get(McpBinding, binding_id)
            assert binding is not None
            session.delete(binding)
            session.commit()
        gone = client.get(f"/api/v1/evidence/{evidence_id}")
        assert gone.status_code == 200
        body = gone.json()
        assert body["client_binding_id"] is None
        assert body["created_via"] == "external_harness"
        assert "client_id" not in body and "client_kind" not in body
