import pytest

from athena.planilhas.google import motivo_do_corpo


@pytest.mark.parametrize(
    ("corpo", "motivo"),
    [
        ({"error": {"errors": [{"reason": "accessNotConfigured"}]}}, "accessNotConfigured"),
        (
            {"error": {"errors": [{"reason": "a"}], "details": [{}, {"reason": "B"}]}},
            "B",
        ),
        ({"error": {"errors": [{"reason": "a"}], "status": "C"}}, "a"),
        ({"error": {"errors": [{"reason": "a b"}], "status": "C"}}, "C"),
        ({"error": {"status": "ana@exemplo.com", "message": "x"}}, "error"),
        ({"error": {"errors": ["x"], "details": 3, "status": None}}, "error"),
        ({"error": "invalid_grant", "error_description": "x"}, "invalid_grant"),
        ({"error": "ana@exemplo.com"}, "error"),
        ({"error": ["x"]}, "error"),
        ({}, "error"),
        ([{"error": "forbidden"}], "error"),
        ("forbidden", "error"),
        (None, "error"),
    ],
)
def test_motivo_vem_do_codigo_curto_do_google(corpo, motivo):
    assert motivo_do_corpo(corpo) == motivo
