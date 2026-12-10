"""O script `scripts/usinas_fora_do_gs.py` é SÓ LEITURA (o Renan: "NÃO confirme usina nenhuma")."""

from pathlib import Path

FONTE = (Path(__file__).resolve().parents[1] / "scripts" / "usinas_fora_do_gs.py").read_text(encoding="utf-8")


def test_o_script_nao_grava_nem_confirma():
    codigo = "\n".join(linha for linha in FONTE.splitlines() if not linha.lstrip().startswith("#"))
    for proibido in (".commit(", ".add(", ".delete(", ".merge(", "conferencia.conferir(", "conferir_todas",
                     "decisao = ", "importar_do_meuplano", ".post(", ".put(", ".patch("):
        assert proibido not in codigo, proibido
    assert "db.rollback()" in codigo
