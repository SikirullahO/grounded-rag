import uuid

from sqlalchemy import ColumnElement, or_

from app.models import Document


def visible_to(guest_id: uuid.UUID) -> ColumnElement[bool]:
    """The single authorization rule for reads: a guest's own documents plus the shared corpus."""
    return or_(Document.owner_id == guest_id, Document.owner_id.is_(None))
