import sqlalchemy as sa
from alembic import op

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None

SCHEMA = "athena"
JEITOS_ANTIGOS = ("contato", "codigo", "ia", "corrigido")
JEITOS = (*JEITOS_ANTIGOS, "outra_conversa")


def trocar_jeitos(jeitos: tuple[str, ...]) -> None:
    nome, tabela = "pedidos_conversa_como_achou", "pedidos_conversa"
    op.drop_constraint(nome, tabela, schema=SCHEMA)
    op.create_check_constraint(nome, tabela, f"como_achou IN {jeitos}", schema=SCHEMA)


def upgrade() -> None:
    op.add_column("cortes", sa.Column("assinatura", sa.Text), schema=SCHEMA)
    op.add_column("cortes", sa.Column("versao_catalogo", sa.Text), schema=SCHEMA)
    op.execute(
        """
        CREATE FUNCTION athena.limpar_certificacao() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            NEW.certificada_em = NULL;
            RETURN NEW;
        END
        $$
        """
    )
    op.execute(
        "CREATE TRIGGER cortes_certificacao BEFORE UPDATE ON athena.cortes FOR EACH ROW "
        "WHEN ((OLD.alto, OLD.baixo, OLD.assinatura) "
        "IS DISTINCT FROM (NEW.alto, NEW.baixo, NEW.assinatura)) "
        "EXECUTE FUNCTION athena.limpar_certificacao()"
    )
    trocar_jeitos(JEITOS)


def downgrade() -> None:
    op.execute("DELETE FROM athena.pedidos_conversa WHERE como_achou = 'outra_conversa'")
    trocar_jeitos(JEITOS_ANTIGOS)
    op.execute("DROP TRIGGER cortes_certificacao ON athena.cortes")
    op.execute("DROP FUNCTION athena.limpar_certificacao()")
    op.drop_column("cortes", "versao_catalogo", schema=SCHEMA)
    op.drop_column("cortes", "assinatura", schema=SCHEMA)
