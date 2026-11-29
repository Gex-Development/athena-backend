from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None

SCHEMA = "athena"
TIPOS_ANTIGOS = (
    "recebida",
    "barrada_flood",
    "classificada",
    "pedido_buscado",
    "sugerida",
    "checagem_barrou",
    "enviada",
    "devolvida_humano",
    "feedback",
    "controle_alterado",
)
TIPOS = (*TIPOS_ANTIGOS, "passo", "falhou")
GLOBAIS = ("controle_alterado", "passo", "falhou")


def trocar_tipos(tipos: tuple[str, ...]) -> None:
    op.drop_constraint("eventos_tipo_valido", "eventos", schema=SCHEMA)
    op.create_check_constraint("eventos_tipo_valido", "eventos", f"tipo IN {tipos}", schema=SCHEMA)


def upgrade() -> None:
    trocar_tipos(TIPOS)
    op.alter_column("eventos", "conversa_id", nullable=True, schema=SCHEMA)
    op.create_check_constraint(
        "eventos_conversa_ou_global",
        "eventos",
        f"conversa_id IS NOT NULL OR tipo IN {GLOBAIS}",
        schema=SCHEMA,
    )
    op.create_index("eventos_em", "eventos", ["em_utc"], schema=SCHEMA)


def downgrade() -> None:
    op.drop_index("eventos_em", "eventos", schema=SCHEMA)
    op.drop_constraint("eventos_conversa_ou_global", "eventos", schema=SCHEMA)
    op.execute(
        "DELETE FROM athena.eventos WHERE tipo IN ('passo', 'falhou') OR conversa_id IS NULL"
    )
    op.alter_column("eventos", "conversa_id", nullable=False, schema=SCHEMA)
    trocar_tipos(TIPOS_ANTIGOS)
