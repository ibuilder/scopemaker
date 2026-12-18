"""Item-level editing, optimistic locking, search and signed export links."""

from __future__ import annotations

import pytest
from freezegun import freeze_time

from scopemaker.models import ApiToken


@pytest.fixture()
def token(db, user, organization):
    record, raw = ApiToken.issue(
        user=user, organization_id=organization.id, name="edit", scopes="read write"
    )
    db.session.add(record)
    db.session.commit()
    return raw


@pytest.fixture()
def readonly_token(db, user, organization):
    record, raw = ApiToken.issue(
        user=user, organization_id=organization.id, name="ro", scopes="read"
    )
    db.session.add(record)
    db.session.commit()
    return raw


def auth(token, version=None):
    headers = {"Authorization": f"Bearer {token}"}
    if version is not None:
        headers["If-Match"] = f'"{version}"'
    return headers


def outline(client, token, scope_id):
    response = client.get(f"/api/v1/scopes/{scope_id}/outline", headers=auth(token))
    assert response.status_code == 200, response.json
    return response.json


def section(payload, key):
    return next(s for s in payload["sections"] if s["key"] == key)


def walk(items):
    for item in items:
        yield item
        yield from walk(item["children"])


# -- Outline -----------------------------------------------------------------

def test_outline_lists_items_with_ids_numbers_and_version(client, token, scope):
    payload = outline(client, token, scope.id)
    assert payload["row_version"] == scope.row_version
    inclusions = section(payload, "inclusions")
    assert inclusions["items"], "Division 21 defaults should produce inclusions"
    first = inclusions["items"][0]
    assert first["id"] and first["number"] and first["text"]
    assert first["parent_id"] is None


def test_outline_sets_etag(client, token, scope):
    response = client.get(f"/api/v1/scopes/{scope.id}/outline", headers=auth(token))
    assert response.headers["ETag"] == f'"{scope.row_version}"'


def test_outline_includes_disabled_sections_unnumbered(client, token, scope):
    version = outline(client, token, scope.id)["row_version"]
    client.patch(
        f"/api/v1/scopes/{scope.id}/sections/exclusions",
        json={"is_enabled": False},
        headers=auth(token, version),
    )
    exclusions = section(outline(client, token, scope.id), "exclusions")
    assert exclusions["is_enabled"] is False
    assert exclusions["number"] is None
    assert all(i["number"] is None for i in walk(exclusions["items"]))


def test_outline_is_tenant_scoped(client, token, db, other_org, user):
    from scopemaker.services import library as library_service
    from scopemaker.services.scope_builder import ScopeDraft, build_scope

    foreign = build_scope(
        ScopeDraft(
            organization_id=other_org.id,
            division_code="26",
            clause_ids=library_service.default_clause_ids(other_org.id, "26"),
            spec_section_ids=[],
            created_by_id=user.id,
        )
    )
    response = client.get(f"/api/v1/scopes/{foreign.id}/outline", headers=auth(token))
    assert response.status_code == 404


# -- Adding ------------------------------------------------------------------

def test_add_item_appends_and_bumps_version(client, token, scope):
    before = outline(client, token, scope.id)
    count = len(section(before, "inclusions")["items"])
    response = client.post(
        f"/api/v1/scopes/{scope.id}/items",
        json={"section_key": "inclusions", "text": "Firestopping of all sprinkler penetrations"},
        headers=auth(token, before["row_version"]),
    )
    assert response.status_code == 201, response.json
    assert response.json["row_version"] > before["row_version"]
    assert response.headers["ETag"] == f'"{response.json["row_version"]}"'

    items = section(outline(client, token, scope.id), "inclusions")["items"]
    assert len(items) == count + 1
    assert items[-1]["text"] == "Firestopping of all sprinkler penetrations"
    assert items[-1]["id"] == response.json["item"]["id"]


def test_add_item_at_index_and_nested(client, token, scope):
    data = outline(client, token, scope.id)
    first = section(data, "inclusions")["items"][0]
    response = client.post(
        f"/api/v1/scopes/{scope.id}/items",
        json={"section_key": "inclusions", "text": "Goes first", "index": 0,
              "row_version": data["row_version"]},
        headers=auth(token),
    )
    assert response.status_code == 201
    version = response.json["row_version"]
    response = client.post(
        f"/api/v1/scopes/{scope.id}/items",
        json={"section_key": "inclusions", "text": "A sub-clause", "parent_id": first["id"]},
        headers=auth(token, version),
    )
    assert response.status_code == 201

    items = section(outline(client, token, scope.id), "inclusions")["items"]
    assert items[0]["text"] == "Goes first"
    parent = next(i for i in items if i["id"] == first["id"])
    assert parent["children"][-1]["text"] == "A sub-clause"
    assert parent["children"][-1]["number"].startswith(parent["number"])


def test_add_item_sanitizes_html(client, token, scope):
    version = outline(client, token, scope.id)["row_version"]
    response = client.post(
        f"/api/v1/scopes/{scope.id}/items",
        json={"section_key": "inclusions", "text": "Safe <script>alert(1)</script>text"},
        headers=auth(token, version),
    )
    assert response.status_code == 201
    inclusions = section(outline(client, token, scope.id), "inclusions")
    texts = [i["text"] for i in walk(inclusions["items"])]
    assert not any("<script" in t for t in texts)


def test_add_item_rejects_empty_text_after_sanitizing(client, token, scope):
    version = outline(client, token, scope.id)["row_version"]
    response = client.post(
        f"/api/v1/scopes/{scope.id}/items",
        json={"section_key": "inclusions", "text": "<script></script>"},
        headers=auth(token, version),
    )
    assert response.status_code == 422
    assert response.json["error"]["code"] == "empty_text"


def test_add_item_rejects_parent_from_another_section(client, token, scope):
    data = outline(client, token, scope.id)
    foreign_parent = section(data, "exclusions")["items"][0]["id"]
    response = client.post(
        f"/api/v1/scopes/{scope.id}/items",
        json={"section_key": "inclusions", "text": "x", "parent_id": foreign_parent},
        headers=auth(token, data["row_version"]),
    )
    assert response.status_code == 422
    assert response.json["error"]["code"] == "invalid_parent"


def test_add_item_to_prose_section_is_refused(client, token, scope):
    version = outline(client, token, scope.id)["row_version"]
    response = client.post(
        f"/api/v1/scopes/{scope.id}/items",
        json={"section_key": "intent", "text": "x"},
        headers=auth(token, version),
    )
    assert response.status_code == 422
    assert response.json["error"]["code"] == "not_an_item_section"


def test_add_item_unknown_section_key_is_validation_error(client, token, scope):
    version = outline(client, token, scope.id)["row_version"]
    response = client.post(
        f"/api/v1/scopes/{scope.id}/items",
        json={"section_key": "nonsense", "text": "x"},
        headers=auth(token, version),
    )
    assert response.status_code == 422


# -- Optimistic locking ------------------------------------------------------

def test_item_writes_require_a_version(client, token, scope):
    response = client.post(
        f"/api/v1/scopes/{scope.id}/items",
        json={"section_key": "inclusions", "text": "x"},
        headers=auth(token),
    )
    assert response.status_code == 428
    assert response.json["error"]["code"] == "precondition_required"
    assert response.json["error"]["details"]["row_version"] == scope.row_version


def test_stale_version_is_a_conflict_and_changes_nothing(client, token, scope):
    data = outline(client, token, scope.id)
    stale = data["row_version"]
    first = section(data, "inclusions")["items"][0]

    ok = client.patch(
        f"/api/v1/scopes/{scope.id}/items/{first['id']}",
        json={"text": "Edited by a person"},
        headers=auth(token, stale),
    )
    assert ok.status_code == 200

    conflict = client.patch(
        f"/api/v1/scopes/{scope.id}/items/{first['id']}",
        json={"text": "Edited by an agent from a stale read"},
        headers=auth(token, stale),
    )
    assert conflict.status_code == 409
    assert conflict.json["error"]["details"]["expected"] == stale

    items = section(outline(client, token, scope.id), "inclusions")["items"]
    assert items[0]["text"] == "Edited by a person"


def test_weak_etag_and_body_version_are_accepted(client, token, scope):
    data = outline(client, token, scope.id)
    first = section(data, "inclusions")["items"][0]
    headers = auth(token)
    headers["If-Match"] = f'W/"{data["row_version"]}"'
    response = client.patch(
        f"/api/v1/scopes/{scope.id}/items/{first['id']}", json={"text": "Weak"}, headers=headers
    )
    assert response.status_code == 200
    response = client.patch(
        f"/api/v1/scopes/{scope.id}/items/{first['id']}",
        json={"text": "Body", "row_version": response.json["row_version"]},
        headers=auth(token),
    )
    assert response.status_code == 200


def test_garbage_version_is_a_validation_error(client, token, scope):
    headers = auth(token)
    headers["If-Match"] = '"abc"'
    response = client.post(
        f"/api/v1/scopes/{scope.id}/items",
        json={"section_key": "inclusions", "text": "x"},
        headers=headers,
    )
    assert response.status_code == 422
    assert response.json["error"]["code"] == "invalid_version"


def test_scope_patch_version_is_optional_but_enforced_when_sent(client, token, scope):
    version = scope.row_version
    response = client.patch(
        f"/api/v1/scopes/{scope.id}", json={"title": "No version"}, headers=auth(token)
    )
    assert response.status_code == 200
    assert response.json["scope"]["row_version"] > version

    stale = client.patch(
        f"/api/v1/scopes/{scope.id}", json={"title": "Stale"}, headers=auth(token, version)
    )
    assert stale.status_code == 409


# -- Updating and moving ----------------------------------------------------

def test_update_item_text_marks_edited(client, token, scope, db):
    from scopemaker.models.scope import ScopeItem

    data = outline(client, token, scope.id)
    first = section(data, "inclusions")["items"][0]
    response = client.patch(
        f"/api/v1/scopes/{scope.id}/items/{first['id']}",
        json={"text": "Reworded"},
        headers=auth(token, data["row_version"]),
    )
    assert response.status_code == 200
    item = db.session.get(ScopeItem, first["id"])
    assert item.text_html == "Reworded" and item.is_edited is True


def test_move_item_to_index_and_under_parent_and_back(client, token, scope):
    data = outline(client, token, scope.id)
    items = section(data, "inclusions")["items"]
    assert len(items) >= 3
    a, b, c = items[0], items[1], items[2]

    r = client.patch(
        f"/api/v1/scopes/{scope.id}/items/{c['id']}",
        json={"index": 0},
        headers=auth(token, data["row_version"]),
    )
    assert r.status_code == 200
    order = [i["id"] for i in section(outline(client, token, scope.id), "inclusions")["items"]]
    assert order[:3] == [c["id"], a["id"], b["id"]]

    r = client.patch(
        f"/api/v1/scopes/{scope.id}/items/{b['id']}",
        json={"parent_id": a["id"]},
        headers=auth(token, r.json["row_version"]),
    )
    assert r.status_code == 200
    top = section(outline(client, token, scope.id), "inclusions")["items"]
    parent = next(i for i in top if i["id"] == a["id"])
    assert b["id"] in [child["id"] for child in parent["children"]]
    assert b["id"] not in [i["id"] for i in top]

    r = client.patch(
        f"/api/v1/scopes/{scope.id}/items/{b['id']}",
        json={"parent_id": None, "index": 1},
        headers=auth(token, r.json["row_version"]),
    )
    assert r.status_code == 200
    top = section(outline(client, token, scope.id), "inclusions")["items"]
    assert top[1]["id"] == b["id"]


def test_move_under_own_descendant_is_refused(client, token, scope):
    data = outline(client, token, scope.id)
    a, b = section(data, "inclusions")["items"][:2]
    r = client.patch(
        f"/api/v1/scopes/{scope.id}/items/{b['id']}",
        json={"parent_id": a["id"]},
        headers=auth(token, data["row_version"]),
    )
    r = client.patch(
        f"/api/v1/scopes/{scope.id}/items/{a['id']}",
        json={"parent_id": b["id"]},
        headers=auth(token, r.json["row_version"]),
    )
    assert r.status_code == 422
    assert r.json["error"]["code"] == "invalid_parent"
    r2 = client.patch(
        f"/api/v1/scopes/{scope.id}/items/{a['id']}",
        json={"parent_id": a["id"]},
        headers=auth(token, outline(client, token, scope.id)["row_version"]),
    )
    assert r2.status_code == 422


def test_update_with_nothing_to_change_is_refused(client, token, scope):
    data = outline(client, token, scope.id)
    first = section(data, "inclusions")["items"][0]
    r = client.patch(
        f"/api/v1/scopes/{scope.id}/items/{first['id']}",
        json={},
        headers=auth(token, data["row_version"]),
    )
    assert r.status_code == 422


def test_unknown_item_is_404(client, token, scope):
    version = outline(client, token, scope.id)["row_version"]
    r = client.patch(
        f"/api/v1/scopes/{scope.id}/items/does-not-exist",
        json={"text": "x"},
        headers=auth(token, version),
    )
    assert r.status_code == 404


# -- Deleting ----------------------------------------------------------------

def test_delete_item_removes_subtree_and_closes_gap(client, token, scope):
    data = outline(client, token, scope.id)
    a, b = section(data, "inclusions")["items"][:2]
    r = client.post(
        f"/api/v1/scopes/{scope.id}/items",
        json={"section_key": "inclusions", "text": "child of a", "parent_id": a["id"]},
        headers=auth(token, data["row_version"]),
    )
    r = client.delete(
        f"/api/v1/scopes/{scope.id}/items/{a['id']}",
        headers=auth(token, r.json["row_version"]),
    )
    assert r.status_code == 200
    assert r.json["removed"] >= 2
    top = section(outline(client, token, scope.id), "inclusions")["items"]
    assert top[0]["id"] == b["id"]
    assert all(i["text"] != "child of a" for i in walk(top))


def test_delete_requires_version(client, token, scope):
    first = section(outline(client, token, scope.id), "inclusions")["items"][0]
    r = client.delete(f"/api/v1/scopes/{scope.id}/items/{first['id']}", headers=auth(token))
    assert r.status_code == 428


# -- Sections, locking, permissions -----------------------------------------

def test_toggle_section(client, token, scope):
    version = outline(client, token, scope.id)["row_version"]
    r = client.patch(
        f"/api/v1/scopes/{scope.id}/sections/allowances",
        json={"is_enabled": True},
        headers=auth(token, version),
    )
    assert r.status_code == 200
    assert section(outline(client, token, scope.id), "allowances")["is_enabled"] is True


def test_issued_scope_refuses_item_edits(client, token, scope):
    assert client.post(f"/api/v1/scopes/{scope.id}/issue", headers=auth(token)).status_code == 200
    data = outline(client, token, scope.id)
    assert data["is_locked"] is True
    r = client.post(
        f"/api/v1/scopes/{scope.id}/items",
        json={"section_key": "inclusions", "text": "x"},
        headers=auth(token, data["row_version"]),
    )
    assert r.status_code == 422
    assert r.json["error"]["code"] == "scope_locked"


def test_read_only_token_cannot_edit(client, readonly_token, scope):
    version = outline(client, readonly_token, scope.id)["row_version"]
    r = client.post(
        f"/api/v1/scopes/{scope.id}/items",
        json={"section_key": "inclusions", "text": "x"},
        headers=auth(readonly_token, version),
    )
    assert r.status_code == 403


# -- Search ------------------------------------------------------------------

def test_clause_search_filters_by_every_word(client, token, scope):
    everything = client.get("/api/v1/library/clauses", headers=auth(token)).json
    some = client.get("/api/v1/library/clauses?q=fire", headers=auth(token)).json
    assert 0 < some["count"] < everything["count"]
    assert all(
        "fire" in c["text"].lower() or "fire" in (c["system_key"] or "")
        for c in some["clauses"]
    )
    none = client.get("/api/v1/library/clauses?q=zzqqxx", headers=auth(token)).json
    assert none["count"] == 0


def test_spec_section_search(client, token, scope):
    hits = client.get("/api/v1/library/spec-sections?q=firestopping", headers=auth(token)).json
    assert hits["count"] >= 1
    assert all("firestopping" in s["title"].lower() for s in hits["spec_sections"])


# -- Export links ------------------------------------------------------------

def test_export_link_round_trip_without_token(client, token, scope):
    r = client.post(f"/api/v1/scopes/{scope.id}/export/md/link", headers=auth(token))
    assert r.status_code == 200
    assert r.json["expires_in"] == 15 * 60
    url = r.json["url"]
    path = url.split("://", 1)[1].split("/", 1)[1]
    download = client.get("/" + path)
    assert download.status_code == 200
    assert download.mimetype == "text/markdown"
    assert download.headers["Cache-Control"] == "private, no-store"


def test_export_link_expires(client, token, scope):
    with freeze_time("2026-12-01 12:00:00") as frozen:
        r = client.post(f"/api/v1/scopes/{scope.id}/export/md/link", headers=auth(token))
        path = "/" + r.json["url"].split("://", 1)[1].split("/", 1)[1]
        frozen.tick(16 * 60)
        expired = client.get(path)
    assert expired.status_code == 404
    assert expired.json["error"]["code"] == "link_expired"


def test_tampered_export_link_is_rejected(client):
    assert client.get("/api/v1/exports/not-a-real-token").status_code == 404


def test_export_link_unknown_format(client, token, scope):
    r = client.post(f"/api/v1/scopes/{scope.id}/export/xls/link", headers=auth(token))
    assert r.status_code == 404


def test_export_link_is_audited(client, token, scope, db):
    from scopemaker.models.audit import AuditEvent

    client.post(f"/api/v1/scopes/{scope.id}/export/md/link", headers=auth(token))
    assert db.session.query(AuditEvent).filter_by(action="scope.export_link").count() == 1
