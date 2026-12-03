"""Drop the unused consent_records table.

Revision ID: 0005_drop_consent
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0005_drop_consent"
down_revision = "0004_schema_cleanup"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    if "consent_records" not in sa.inspect(bind).get_table_names():
        return
    op.drop_table("consent_records")


def downgrade() -> None:
    raise RuntimeError("Consent records were removed from CURA and are not recreated.")
