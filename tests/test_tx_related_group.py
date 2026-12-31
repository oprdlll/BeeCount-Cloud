"""关联账单(related_group_id)同步契约与读接口测试。"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from src.database import Base, get_db
from src.main import app
from src.models import Ledger, ReadTxProjection, SyncChange


def _make_client():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=engine)
    sf = sessionmaker(bind=engine, autocommit=False, autoflush=False)

    def override_get_db():
        db = sf()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    return TestClient(app), sf


def _iso(dt=None):
    return (dt or datetime.now(timezone.utc)).isoformat()


def _login(client, email, *, device_id, client_type):
    client.post("/api/v1/auth/register", json={"email": email, "password": "Pa$$word1!"})
    r = client.post("/api/v1/auth/login", json={
        "email": email, "password": "Pa$$word1!",
        "device_id": device_id, "client_type": client_type,
        "device_name": f"pytest-{client_type}", "platform": "test",
    })
    assert r.status_code == 200, r.text
    return r.json()["access_token"]


def _push(client, hdr, device_id, ledger_id, changes):
    r = client.post(
        "/api/v1/sync/push", headers=hdr,
        json={"device_id": device_id, "changes": changes},
    )
    assert r.status_code == 200, r.text
    return r


def _tx_row(sf, ledger_external_id, tx_id):
    with sf() as db:
        lid = db.scalar(select(Ledger.id).where(Ledger.external_id == ledger_external_id))
        return db.scalar(select(ReadTxProjection).where(
            ReadTxProjection.ledger_id == lid, ReadTxProjection.sync_id == tx_id,
        ))


def _latest_tx_change(sf, ledger_external_id, tx_id):
    with sf() as db:
        lid = db.scalar(select(Ledger.id).where(Ledger.external_id == ledger_external_id))
        return db.scalar(select(SyncChange).where(
            SyncChange.ledger_id == lid,
            SyncChange.entity_type == "transaction",
            SyncChange.entity_sync_id == tx_id,
        ).order_by(SyncChange.change_id.desc()).limit(1))


def test_mobile_push_transaction_partial_update_keeps_related_group_id():
    """增量 push 只带 note 时必须保留 related_group_id;显式 null 才解除关联。"""
    client, sf = _make_client()
    try:
        tok = _login(client, "rel-partial@t.com", device_id="phone", client_type="app")
        hdr = {"Authorization": f"Bearer {tok}"}
        start = datetime.now(timezone.utc)

        _push(client, hdr, "phone", "lg1", [{
            "ledger_id": "lg1", "entity_type": "transaction", "entity_sync_id": "tx1",
            "action": "upsert", "updated_at": _iso(start),
            "payload": {
                "syncId": "tx1", "type": "expense", "amount": 151.32,
                "happenedAt": _iso(start), "note": "主账单",
                "relatedGroupId": "order:3317240064142006850",
            },
        }])
        assert _tx_row(sf, "lg1", "tx1").related_group_id == "order:3317240064142006850"

        # 缺键(只改 note)→ 保留分组
        _push(client, hdr, "phone", "lg1", [{
            "ledger_id": "lg1", "entity_type": "transaction", "entity_sync_id": "tx1",
            "action": "upsert", "updated_at": _iso(start + timedelta(seconds=1)),
            "payload": {"syncId": "tx1", "note": "改备注"},
        }])
        row = _tx_row(sf, "lg1", "tx1")
        assert row.note == "改备注"
        assert row.related_group_id == "order:3317240064142006850"

        # 显式 None 在 mobile partial-update 中视作缺键 → 仍保留分组
        _push(client, hdr, "phone", "lg1", [{
            "ledger_id": "lg1", "entity_type": "transaction", "entity_sync_id": "tx1",
            "action": "upsert", "updated_at": _iso(start + timedelta(seconds=2)),
            "payload": {"syncId": "tx1", "relatedGroupId": None},
        }])
        assert _tx_row(sf, "lg1", "tx1").related_group_id == "order:3317240064142006850"

        # 显式 "" → 解除分组(mobile 清空语义)
        _push(client, hdr, "phone", "lg1", [{
            "ledger_id": "lg1", "entity_type": "transaction", "entity_sync_id": "tx1",
            "action": "upsert", "updated_at": _iso(start + timedelta(seconds=3)),
            "payload": {"syncId": "tx1", "relatedGroupId": ""},
        }])
        assert _tx_row(sf, "lg1", "tx1").related_group_id is None
    finally:
        app.dependency_overrides.clear()


def test_related_endpoint_returns_group_and_isolates_ledgers():
    """同账本同组按时间升序返回;相同 group_id 在另一账本不串数据;无权用户 404。"""
    client, sf = _make_client()
    try:
        tok_app = _login(client, "rel-read-a@t.com", device_id="d1", client_type="app")
        hdr_app = {"Authorization": f"Bearer {tok_app}"}
        tok_a = _login(client, "rel-read-a@t.com", device_id="d1-web", client_type="web")
        tok_b = _login(client, "rel-read-b@t.com", device_id="d2-web", client_type="web")
        hdr_a = {"Authorization": f"Bearer {tok_a}"}
        hdr_b = {"Authorization": f"Bearer {tok_b}"}
        group = "order:3317240064142006850"
        t0 = datetime(2026, 12, 29, 20, 54, tzinfo=timezone.utc)

        def change(ledger, tx_id, amount, seconds, *, gid=group):
            payload = {
                "syncId": tx_id, "type": "expense", "amount": amount,
                "happenedAt": _iso(t0 + timedelta(seconds=seconds)),
                "note": f"账单-{tx_id}",
            }
            if gid is not None:
                payload["relatedGroupId"] = gid
            return {
                "ledger_id": ledger, "entity_type": "transaction",
                "entity_sync_id": tx_id, "action": "upsert",
                "updated_at": _iso(t0 + timedelta(seconds=seconds)),
                "payload": payload,
            }

        _push(client, hdr_app, "d1", "lga", [
            change("lga", "tx-main", 151.32, 0),
            change("lga", "tx-fee-1", 9.08, 10),
            change("lga", "tx-fee-2", 0.91, 20),
            change("lga", "tx-other", 5.0, 30, gid=None),
        ])
        # 同样的 group_id 在另一账本:按 group 查询不应混入 lga
        _push(client, hdr_app, "d1", "lgb", [change("lgb", "tx-other-ledger", 99.0, 5)])

        r = client.get("/api/v1/read/workspace/transactions/tx-main/related", headers=hdr_a)
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["group_id"] == group
        assert body["current"]["id"] == "tx-main"
        assert [i["id"] for i in body["items"]] == ["tx-main", "tx-fee-1", "tx-fee-2"]
        assert all(i["related_group_id"] == group for i in body["items"])

        # 无分组的账单
        r_none = client.get("/api/v1/read/workspace/transactions/tx-other/related", headers=hdr_a)
        assert r_none.status_code == 200
        assert r_none.json()["group_id"] is None
        assert r_none.json()["items"] == []

        # 另一账本按自身 tx 查只能看到自身
        r_b = client.get("/api/v1/read/workspace/transactions/tx-other-ledger/related", headers=hdr_a)
        assert r_b.status_code == 200
        assert [i["id"] for i in r_b.json()["items"]] == ["tx-other-ledger"]

        # 无权用户 404
        assert client.get(
            "/api/v1/read/workspace/transactions/tx-main/related", headers=hdr_b
        ).status_code == 404
    finally:
        app.dependency_overrides.clear()


def test_web_write_and_full_snapshot_propagate_related_group_id():
    """Web /write 创建/更新与 /sync/full 均携带 relatedGroupId。"""
    client, sf = _make_client()
    try:
        app_tok = _login(client, "rel-web@t.com", device_id="d-app", client_type="app")
        web_tok = _login(client, "rel-web@t.com", device_id="d-web", client_type="web")
        hdr_app = {"Authorization": f"Bearer {app_tok}"}
        hdr_web = {"Authorization": f"Bearer {web_tok}", "X-Device-ID": "d-web"}
        _push(client, hdr_app, "d-app", "lgw", [{
            "ledger_id": "lgw", "entity_type": "ledger", "entity_sync_id": "lgw",
            "action": "upsert", "updated_at": _iso(),
            "payload": {"syncId": "lgw", "ledgerName": "账本", "currency": "CNY"},
        }])

        r_create = client.post(
            "/api/v1/write/ledgers/lgw/transactions", headers=hdr_web,
            json={
                "base_change_id": 0, "tx_type": "expense", "amount": 9.08,
                "happened_at": _iso(), "note": "手续费",
                "related_group_id": "order:3317240064142006850",
            },
        )
        assert r_create.status_code == 200, r_create.text
        tx_id = r_create.json()["entity_id"]
        assert _tx_row(sf, "lgw", tx_id).related_group_id == "order:3317240064142006850"
        assert _latest_tx_change(sf, "lgw", tx_id).payload_json.get("relatedGroupId") == "order:3317240064142006850"

        # PATCH 只改 note → 保留分组
        r_patch = client.patch(
            f"/api/v1/write/ledgers/lgw/transactions/{tx_id}", headers=hdr_web,
            json={"base_change_id": 0, "note": "手续费-改"},
        )
        assert r_patch.status_code == 200, r_patch.text
        assert _tx_row(sf, "lgw", tx_id).related_group_id == "order:3317240064142006850"

        # PATCH 显式 null → 解除
        r_clear = client.patch(
            f"/api/v1/write/ledgers/lgw/transactions/{tx_id}", headers=hdr_web,
            json={"base_change_id": 0, "related_group_id": None},
        )
        assert r_clear.status_code == 200, r_clear.text
        assert _tx_row(sf, "lgw", tx_id).related_group_id is None

        # 重新设置分组后检查 /sync/full
        client.patch(
            f"/api/v1/write/ledgers/lgw/transactions/{tx_id}", headers=hdr_web,
            json={"base_change_id": 0, "related_group_id": "order:group-2"},
        )
        r_full = client.get("/api/v1/sync/full", params={"ledger_id": "lgw"}, headers=hdr_app)
        assert r_full.status_code == 200, r_full.text
        snap = r_full.json()
        payload = (snap.get("snapshot") or {}).get("payload") or {}
        content = payload.get("content")
        assert isinstance(content, str), snap
        items = json.loads(content)["items"]
        matched = [i for i in items if i["syncId"] == tx_id]
        assert matched and matched[0].get("relatedGroupId") == "order:group-2"
    finally:
        app.dependency_overrides.clear()
