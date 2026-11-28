import sqlalchemy as sa
from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None

SCHEMA = "athena"


def upgrade() -> None:
    op.create_table(
        "cortes",
        sa.Column("pergunta", sa.Text, primary_key=True),
        sa.Column("alto", sa.Numeric(4, 3), nullable=False),
        sa.Column("baixo", sa.Numeric(4, 3), nullable=False),
        sa.Column("certificada_em", sa.Date),
        sa.Column("alterado_por", sa.Text),
        sa.Column(
            "alterado_em", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.CheckConstraint("baixo >= 0 AND baixo <= alto AND alto <= 1", name="cortes_em_ordem"),
        schema=SCHEMA,
    )
    op.execute(
        "CREATE TRIGGER cortes_alterado_em BEFORE UPDATE ON athena.cortes "
        "FOR EACH ROW EXECUTE FUNCTION athena.tocar_alterado_em()"
    )


def downgrade() -> None:
    op.drop_table("cortes", schema=SCHEMA)
