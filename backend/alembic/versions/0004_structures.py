"""Protection / drainage structures registry (dykes, dams, culverts, basins, reservoirs, pump stations).

Revision ID: 0004_structures
Revises: 0003_scenario_model_version
"""

from alembic import op

import app.models  # noqa: F401
from app.db.base import Base

revision = "0004_structures"
down_revision = "0003_scenario_model_version"
branch_labels = None
depends_on = None

_NEW = ("structures",)


def upgrade() -> None:
    Base.metadata.create_all(op.get_bind(), tables=[Base.metadata.tables[t] for t in _NEW], checkfirst=True)


def downgrade() -> None:
    Base.metadata.drop_all(op.get_bind(), tables=[Base.metadata.tables[t] for t in _NEW], checkfirst=True)
