import sqlalchemy as sa
from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None

SCHEMA = "athena"


def upgrade() -> None:
    op.create_table(
        "pedidos_conversa",
        sa.Column("conversa_id", sa.BigInteger, primary_key=True, autoincrement=False),
        sa.Column("gateway", sa.Text, primary_key=True),
        sa.Column("id_grupo", sa.Text, primary_key=True),
        sa.Column("como_achou", sa.Text, nullable=False),
        sa.Column("regra", sa.Text, nullable=False),
        sa.Column("prob_vinculo", sa.Float),
        sa.Column("fora_da_garantia", sa.Boolean, nullable=False),
        sa.Column(
            "gravado_em", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.CheckConstraint("conversa_id > 0", name="pedidos_conversa_id_positivo"),
        sa.CheckConstraint(
            r"gateway ~ '\S' AND id_grupo ~ '\S' AND regra ~ '\S'",
            name="pedidos_conversa_preenchido",
        ),
        sa.CheckConstraint(
            "como_achou IN ('contato', 'codigo', 'ia', 'corrigido')",
            name="pedidos_conversa_como_achou",
        ),
        sa.CheckConstraint("prob_vinculo BETWEEN 0 AND 1", name="pedidos_conversa_prob"),
        schema=SCHEMA,
    )


def downgrade() -> None:
    op.drop_table("pedidos_conversa", schema=SCHEMA)
