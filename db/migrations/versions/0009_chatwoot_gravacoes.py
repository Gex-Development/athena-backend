import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "chatwoot_gravacoes",
        sa.Column("conversa_id", sa.BigInteger, primary_key=True, autoincrement=False),
        sa.Column("atributos", JSONB, nullable=False, server_default="{}"),
        sa.Column("etiquetas", JSONB, nullable=False, server_default="[]"),
        sa.Column("times", JSONB, nullable=False, server_default="[]"),
        sa.Column("alterado_em", sa.DateTime(True), nullable=False, server_default=sa.func.now()),
        schema="athena",
    )
    op.create_table(
        "chatwoot_notas",
        sa.Column("conversa_id", sa.BigInteger, primary_key=True, autoincrement=False),
        sa.Column("mensagem_id", sa.BigInteger, primary_key=True, autoincrement=False),
        sa.Column("nota_sha256", sa.Text, nullable=False),
        sa.Column("nota_id", sa.BigInteger),
        sa.Column("criada_em", sa.DateTime(True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("nota_sha256 ~ '^[0-9a-f]{64}$'", name="chatwoot_notas_sha256"),
        schema="athena",
    )
    op.execute(
        "CREATE TRIGGER chatwoot_gravacoes_alterado_em BEFORE UPDATE "
        "ON athena.chatwoot_gravacoes "
        "FOR EACH ROW EXECUTE FUNCTION athena.tocar_alterado_em()"
    )


def downgrade() -> None:
    op.drop_table("chatwoot_notas", schema="athena")
    op.drop_table("chatwoot_gravacoes", schema="athena")
