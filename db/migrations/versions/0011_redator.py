from alembic import op

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        INSERT INTO athena.configuracao (chave, valor)
        VALUES (
            'redator',
            jsonb_build_object(
                'modelo', 'anthropic/claude-sonnet-5.5',
                'esforco', 'minimal',
                'temperatura', 0.4,
                'max_tokens', 3000,
                'ligado', true
            )
        )
        ON CONFLICT (chave) DO NOTHING
        """
    )


def downgrade() -> None:
    op.execute("DELETE FROM athena.configuracao WHERE chave = 'redator' AND alterado_por IS NULL")
