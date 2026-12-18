"""Item-level editing of a scope, for API clients.

The browser editor posts forms and redirects; an API client (or an AI agent
calling the MCP server) needs the same operations as plain functions that
validate, apply and report. Everything here assumes the caller has already
checked tenancy and the ``write`` scope.

Concurrency: an API client reads a scope, thinks, then writes. ``row_version``
(SQLAlchemy's ``version_id_col``) stops two overlapping transactions, but on
its own it cannot tell that a write was built from a read made minutes ago.
:func:`check_version` closes that gap -- the client sends back the version it
read, and a mismatch is a 409 instead of a silent overwrite.
"""

from __future__ import annotations

from sqlalchemy.orm.attributes import flag_modified

from ..errors import ConflictError, NotFoundError, PreconditionRequiredError, ValidationError
from ..extensions import db
from ..models.scope import Scope, ScopeItem, ScopeSection, SectionKind
from .sanitize import sanitize_inline

#: Gap between sibling positions, matching the browser editor's reorder logic.
POSITION_STEP = 10


def parse_version(header: str | None, body_value: object = None) -> int | None:
    """Read the client's version from ``If-Match`` or a ``row_version`` field.

    Accepts ``If-Match: 7``, ``If-Match: "7"`` and weak ``W/"7"``. A header
    wins over a body field when both are present.
    """
    raw: object = None
    if header:
        raw = header.strip()
        if isinstance(raw, str):
            if raw.startswith("W/"):
                raw = raw[2:]
            raw = raw.strip('"')
    elif body_value is not None:
        raw = body_value
    if raw is None or raw == "":
        return None
    try:
        return int(str(raw))
    except (TypeError, ValueError) as exc:
        raise ValidationError(
            "If-Match / row_version must be the integer row_version you read.",
            code="invalid_version",
        ) from exc


def check_version(scope: Scope, expected: int | None, *, required: bool) -> None:
    """Refuse a write built from a stale read."""
    if expected is None:
        if required:
            raise PreconditionRequiredError(
                "Send the scope's row_version in an If-Match header (or a "
                "row_version field). Read it from GET /api/v1/scopes/{id}/outline.",
                details={"row_version": scope.row_version},
            )
        return
    if expected != scope.row_version:
        raise ConflictError(
            "This scope changed after you read it. Read it again and re-apply "
            "your edit.",
            details={"expected": expected, "row_version": scope.row_version},
        )


def require_editable(scope: Scope) -> None:
    if scope.is_locked:
        raise ValidationError(
            f"This scope is {scope.status_label.lower()}. Create a revision "
            "before editing it.",
            code="scope_locked",
        )


def touch(scope: Scope, user_id: str | None) -> None:
    """Mark the scope itself as changed, so ``row_version`` advances.

    Item rows live in other tables; without this an item edit would leave the
    scope row untouched and its version unchanged, and a client holding the
    old version would never be told the document moved under it.
    """
    scope.updated_by_id = user_id
    flag_modified(scope, "updated_by_id")


def get_section(scope: Scope, key: str) -> ScopeSection:
    section = scope.section(key)
    if section is None:
        raise NotFoundError(f"This scope has no section {key!r}.")
    return section


def get_item(scope: Scope, item_id: str) -> ScopeItem:
    item = db.session.get(ScopeItem, item_id)
    if item is not None:
        section = db.session.get(ScopeSection, item.section_id)
        if section is not None and section.scope_id == scope.id:
            return item
    raise NotFoundError("No item with that id on this scope.")


def _clean_text(text: str) -> str:
    cleaned = str(sanitize_inline(text)).strip()
    if not cleaned:
        raise ValidationError("Item text cannot be empty.", code="empty_text")
    return cleaned


def _siblings(
    section: ScopeSection, parent_id: str | None, *, exclude: str | None = None
) -> list[ScopeItem]:
    return sorted(
        (i for i in section.items if i.parent_id == parent_id and i.id != exclude),
        key=lambda i: i.position,
    )


def _creates_cycle(section: ScopeSection, item_id: str, parent_id: str) -> bool:
    by_id = {i.id: i for i in section.items}
    seen: set[str] = set()
    cursor: str | None = parent_id
    while cursor:
        if cursor == item_id or cursor in seen:
            return True
        seen.add(cursor)
        parent = by_id.get(cursor)
        cursor = parent.parent_id if parent else None
    return False


def _place(item: ScopeItem, siblings: list[ScopeItem], index: int | None) -> None:
    """Put ``item`` at ``index`` among ``siblings`` (end when None) and renumber."""
    ordered = list(siblings)
    if index is None or index >= len(ordered):
        ordered.append(item)
    else:
        ordered.insert(max(index, 0), item)
    for n, sibling in enumerate(ordered):
        sibling.position = n * POSITION_STEP


def _check_parent(section: ScopeSection, parent_id: str | None) -> None:
    if parent_id is not None and not any(i.id == parent_id for i in section.items):
        raise ValidationError(
            "parent_id must be an item in the same section.", code="invalid_parent"
        )


def add_item(
    scope: Scope,
    *,
    section_key: str,
    text: str,
    parent_id: str | None = None,
    index: int | None = None,
    user_id: str | None = None,
) -> ScopeItem:
    require_editable(scope)
    section = get_section(scope, section_key)
    if section.kind != SectionKind.ITEMS:
        raise ValidationError(
            f"Section {section_key!r} holds text, not numbered items.",
            code="not_an_item_section",
        )
    _check_parent(section, parent_id)

    item = ScopeItem(
        section_id=section.id,
        parent_id=parent_id,
        text_html=_clean_text(text),
        position=0,
        is_edited=True,
        meta={"role": "custom"},
    )
    siblings = _siblings(section, parent_id)
    db.session.add(item)
    section.items.append(item)
    _place(item, siblings, index)
    touch(scope, user_id)
    db.session.commit()
    return item


_UNSET = object()


def update_item(
    scope: Scope,
    item: ScopeItem,
    *,
    text: str | None = None,
    parent_id: object = _UNSET,
    index: int | None = None,
    user_id: str | None = None,
) -> ScopeItem:
    """Reword and/or move one item. ``parent_id=None`` moves it to the top level."""
    require_editable(scope)
    section = db.session.get(ScopeSection, item.section_id)
    assert section is not None

    if text is not None:
        cleaned = _clean_text(text)
        if cleaned != item.text_html:
            item.text_html = cleaned
            item.is_edited = True

    moving = parent_id is not _UNSET or index is not None
    if moving:
        new_parent = item.parent_id if parent_id is _UNSET else parent_id
        if new_parent is not None and not isinstance(new_parent, str):
            raise ValidationError("parent_id must be a string or null.", code="invalid_parent")
        _check_parent(section, new_parent)
        if new_parent is not None and (
            new_parent == item.id or _creates_cycle(section, item.id, new_parent)
        ):
            raise ValidationError(
                "An item cannot be moved under itself or its own sub-items.",
                code="invalid_parent",
            )
        old_parent = item.parent_id
        item.parent_id = new_parent
        _place(item, _siblings(section, new_parent, exclude=item.id), index)
        if old_parent != new_parent:
            for n, sibling in enumerate(_siblings(section, old_parent, exclude=item.id)):
                sibling.position = n * POSITION_STEP

    touch(scope, user_id)
    db.session.commit()
    return item


def delete_item(scope: Scope, item: ScopeItem, *, user_id: str | None = None) -> int:
    """Delete an item and its sub-items. Returns how many lines were removed."""
    require_editable(scope)
    section = db.session.get(ScopeSection, item.section_id)
    assert section is not None

    by_parent: dict[str | None, list[ScopeItem]] = {}
    for i in section.items:
        by_parent.setdefault(i.parent_id, []).append(i)
    doomed: list[ScopeItem] = []
    stack = [item]
    while stack:
        current = stack.pop()
        doomed.append(current)
        stack.extend(by_parent.get(current.id, []))

    parent_id = item.parent_id
    # Children first, so no row is left pointing at a deleted parent mid-flush.
    for victim in reversed(doomed):
        section.items.remove(victim)
        db.session.delete(victim)
    for n, sibling in enumerate(_siblings(section, parent_id)):
        sibling.position = n * POSITION_STEP
    touch(scope, user_id)
    db.session.commit()
    return len(doomed)


def set_section_enabled(
    scope: Scope, section_key: str, enabled: bool, *, user_id: str | None = None
) -> ScopeSection:
    require_editable(scope)
    section = get_section(scope, section_key)
    section.is_enabled = enabled
    touch(scope, user_id)
    db.session.commit()
    return section
