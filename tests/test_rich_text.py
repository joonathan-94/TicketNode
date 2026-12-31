"""El formato mínimo de los documentos y las notas de una versión (`rich_text.py`; docs/06, RN-244)."""

import time

import pytest

from src.ticketnode.rich_text import text_blocks, with_bold


def test_it_only_understands_headings_lists_and_steps():
    text = "## Uno\n- a\n* b\n\n- c\nTexto <b>\n#sin espacio\n1. uno\n2) dos\n2026. Un año"

    assert text_blocks(text) == [
        ("titulo", ["Uno"], 1),
        ("lista", ["a", "b"], 1),
        ("lista", ["c"], 1),
        ("texto", ["Texto <b>", "#sin espacio"], 1),
        ("pasos", ["uno", "dos"], 1),
        ("texto", ["2026. Un año"], 1),
    ]
    assert text_blocks(" \n\n") == []


def test_the_steps_keep_their_numbers():
    # Una línea vacía entre dos pasos no vuelve a empezar; un párrafo en medio, sigue donde iba.
    assert text_blocks("1. a\n\n2. b\nOjo\n3. c") == [
        ("pasos", ["a", "b"], 1),
        ("texto", ["Ojo"], 1),
        ("pasos", ["c"], 3),
    ]


@pytest.mark.parametrize(
    ("line", "shown"),
    [
        ("un **dato** y **otro**", "un <strong>dato</strong> y <strong>otro</strong>"),
        ("sin **cerrar", "sin **cerrar"),
        ("**uno** y **medio", "<strong>uno</strong> y **medio"),
        ("nada **** aquí ** **", "nada **** aquí ** **"),
        ("<script>**<img onerror=x>**</script>", "&lt;script&gt;<strong>&lt;img onerror=x&gt;</strong>&lt;/script&gt;"),
        ("a & \"b\"", "a &amp; &#34;b&#34;"),
    ],
)
def test_the_bold_never_lets_html_through(line, shown):
    assert str(with_bold(line)) == shown


def test_a_hostile_text_does_not_take_longer():
    started = time.perf_counter()

    for piece in ("**a ", "#", "1.", "- ", "* *", "** **"):
        for block in text_blocks(piece * 5000):
            [with_bold(line) for line in block.lines]

    assert time.perf_counter() - started < 2
