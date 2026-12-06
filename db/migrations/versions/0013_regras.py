import sqlalchemy as sa
from alembic import op

revision = "0013"
down_revision = "0012"
branch_labels = None
depends_on = None

SCHEMA = "athena"


def upgrade() -> None:
    op.create_table(
        "regras",
        sa.Column("titulo", sa.Text, primary_key=True),
        sa.Column("regra", sa.Text, nullable=False),
        sa.Column("alterado_por", sa.Text, nullable=False),
        sa.Column("alterado_em", sa.DateTime(True), nullable=False, server_default=sa.func.now()),
        sa.Column("apagada", sa.Boolean, nullable=False, server_default=sa.false()),
        sa.Column("do_arquivo", sa.Boolean, nullable=False, server_default=sa.false()),
        sa.CheckConstraint("btrim(titulo) <> '' AND btrim(regra) <> ''", name="regras_preenchidas"),
        schema=SCHEMA,
    )
    op.execute(
        "CREATE TRIGGER regras_alterado_em BEFORE UPDATE ON athena.regras "
        "FOR EACH ROW EXECUTE FUNCTION athena.tocar_alterado_em()"
    )
    op.create_table(
        "regras_historico",
        sa.Column("id", sa.BigInteger, sa.Identity(), primary_key=True),
        sa.Column("titulo", sa.Text, nullable=False),
        sa.Column("antes", sa.Text),
        sa.Column("depois", sa.Text),
        sa.Column("acao", sa.Text, nullable=False, server_default="editar"),
        sa.Column("alterado_por", sa.Text, nullable=False),
        sa.Column("alterado_em", sa.DateTime(True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("btrim(alterado_por) <> ''", name="regras_historico_com_autor"),
        sa.CheckConstraint(
            "acao IN ('editar', 'apagar', 'restaurar') AND (depois IS NULL) = (acao = 'apagar')",
            name="regras_historico_acao",
        ),
        schema=SCHEMA,
    )
    colunas = ["titulo", "id"]
    op.create_index("regras_historico_titulo", "regras_historico", colunas, schema=SCHEMA)


def downgrade() -> None:
    op.drop_table("regras_historico", schema=SCHEMA)
    op.drop_table("regras", schema=SCHEMA)
