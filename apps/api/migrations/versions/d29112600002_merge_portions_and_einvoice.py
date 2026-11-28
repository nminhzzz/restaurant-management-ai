"""Join the two heads that both follow d23112600001.

d28112600001 (stored dish portions) and d29112600001 (electronic invoices) were built on
separate branches from the 2026-11-28 handoff. They create different tables, so this
revision only joins the history; it changes no schema.

Revision ID: d29112600002
Revises: d28112600001, d29112600001
"""

from collections.abc import Sequence

revision: str = "d29112600002"
down_revision: str | Sequence[str] | None = ("d28112600001", "d29112600001")
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
