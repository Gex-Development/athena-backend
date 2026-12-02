import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0012"
down_revision = "0011"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "leituras_do_sensor",
        sa.Column("chave", sa.Text, primary_key=True),
        sa.Column("marca", JSONB, nullable=False),
        sa.Column("criada_em", sa.DateTime(True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("chave ~ '^[0-9a-f]{64}$'", name="leituras_do_sensor_chave"),
        schema="athena",
    )


def downgrade() -> None:
    op.drop_table("leituras_do_sensor", schema="athena")
