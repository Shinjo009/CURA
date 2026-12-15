"""Store citations and provenance beside each completed answer.

Revision ID: 0006_message_payload
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0006_message_payload"
down_revision = "0005_drop_consent"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    columns = {column["name"] for column in sa.inspect(bind).get_columns("messages")}
    if "payload_json" in columns:
        return
    op.add_column("messages", sa.Column("payload_json", sa.Text(), nullable=True))


def downgrade() -> None:
    # Leave payload_json in place. An older application ignores the extra column,
    # and dropping it would delete citations already stored for completed answers.
    # Remove the column only with a later migration written for that purpose.
    return None
