"""O "Status das usinas": cada usina com a hora do seu dado, e o que não se leu é dito, nunca vira "normal"."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from app.models.plant import PlantLink
from app.services.central import modelo_texto, status_usinas
from tests import central_apoio as apoio

AGORA = datetime(2026, 12, 10, 11, 0, tzinfo=UTC)          # 08:00 em Brasília
FRESCOR = timedelta(minutes=20)


def _u(nome, slug="x", i=1):
    return PlantLink(id=i, nome=nome, mw_plant_slug=slug, ativo=True)


def _texto(fatos, atrasado=False):
    return status_usinas.compor(modelo_texto.PADRAO, fatos, AGORA, AGORA, atrasado)[0]


def test_dado_velho_e_sem_dado_desde_nunca_ligada_nem_parada():
    f = status_usinas.avaliar(_u("Tietê"), apoio.monitoramento(AGORA, data_at=AGORA - timedelta(minutes=47)),
                              apoio.leituras(AGORA), AGORA, FRESCOR)
    assert f.estado == "branco" and f.resumo == "sem dado desde 07:13"
    assert "PARADA" not in _texto([f]) and "gerando" not in _texto([f])


def test_parada_na_janela_e_vermelha_e_vem_primeiro():
    parada = status_usinas.avaliar(_u("Ouro Fino", i=2), apoio.monitoramento(AGORA, potencias=(0.0, 0.0), down=True),
                                   apoio.leituras(AGORA), AGORA, FRESCOR)
    ok = status_usinas.avaliar(_u("Aaa", i=3), apoio.monitoramento(AGORA), apoio.leituras(AGORA), AGORA, FRESCOR)
    assert parada.estado == "vermelho"
    texto = _texto([ok, parada])
    assert texto.index("Ouro Fino") < texto.index("Aaa") and "🔴" in texto and "PARADA" in texto


def test_rele_sem_leitura_e_amarelo_e_o_ja_sei_nao_conta():
    mudo = status_usinas.avaliar(_u("Pirapozinho"), apoio.monitoramento(AGORA),
                                 apoio.leituras(AGORA, comm="no_comm", desde=AGORA - timedelta(minutes=40)),
                                 AGORA, FRESCOR)
    assert mudo.estado == "amarelo" and any("Relé Skid 1 sem leitura há 40 min" in p for p in mudo.problemas)
    sabido = status_usinas.avaliar(_u("Pirapozinho"), apoio.monitoramento(AGORA),
                                   apoio.leituras(AGORA, comm="no_comm", ignorado=True), AGORA, FRESCOR)
    assert sabido.estado == "verde"


def test_sem_a_tela_leituras_usa_a_reserva_e_diz():
    f = status_usinas.avaliar(_u("Tietê"), apoio.monitoramento(AGORA), RuntimeError("503"), AGORA, FRESCOR)
    assert f.prova["reles"]["fonte"].startswith("reserva")


def test_meuwatt_fora_em_todas_a_mensagem_sai_dizendo_que_nao_leu():
    fatos = [status_usinas.avaliar(_u(n, i=i), RuntimeError("timeout"), None, AGORA, FRESCOR)
             for i, n in enumerate(("A", "B"), 1)]
    texto = _texto(fatos)
    assert "Não consegui ler" in texto or "não consegui ler" in texto.lower()
    assert "Tudo normal" not in texto


def test_fora_da_janela_solar_nao_e_parada():
    f = status_usinas.avaliar(_u("Tietê"), apoio.monitoramento(AGORA, potencias=(0.0,), janela=False,
                                                               status="bedtime"),
                              apoio.leituras(AGORA), AGORA, FRESCOR)
    assert f.estado == "verde" and f.resumo == "fora da janela solar"


def test_usina_sem_meuwatt_entra_numa_linha_e_atraso_aparece_no_cabecalho():
    sem = status_usinas.Fatos(9, "Ibitinga", "sem_monitoramento", "sem monitoramento")
    ok = status_usinas.avaliar(_u("Tietê"), apoio.monitoramento(AGORA), apoio.leituras(AGORA), AGORA, FRESCOR)
    texto = status_usinas.compor(modelo_texto.PADRAO, [ok, sem], AGORA, AGORA + timedelta(minutes=25), True)[0]
    assert "Ibitinga" in texto and "atrasou" in texto and "08:25" in texto


# ── A1 da revisão de 10/12/2026: o motivo é frase curta e inteira, sem URL; ⛔ texto nunca é cortado ─────────────


def _erro_http(status, slug="tiete"):
    import httpx

    url = f"https://api.meuwatt.com.br/plants/{slug}/monitoring/current"
    req = httpx.Request("GET", url)
    return httpx.HTTPStatusError(f"Server error '{status}' for url '{url}'\nFor more information check: x",
                                 request=req, response=httpx.Response(status, request=req))


def _req():
    import httpx

    return httpx.Request("GET", "http://127.0.0.1:18702/plants/x/monitoring/current")


def test_motivo_vira_frase_curta_sem_url():
    import httpx

    assert status_usinas._motivo(_erro_http(500)) == "o meuWatt respondeu erro 500"
    assert status_usinas._motivo(httpx.ReadTimeout("timed out", request=_req())) == "o meuWatt não respondeu a tempo"
    assert status_usinas._motivo(httpx.ConnectError("refused", request=_req())) == "não consegui falar com o meuWatt"
    assert status_usinas._motivo(ValueError("http://interno/xyz")) == "o meuWatt deu um erro inesperado"


def test_falha_total_junta_os_motivos_iguais_e_nao_leva_url_nem_corte():
    import httpx

    fatos = [status_usinas.avaliar(_u(n, i=i), _erro_http(500, str(i)), None, AGORA, FRESCOR)
             for i, n in enumerate(("Tietê", "Ibitinga", "Ouro Fino"), 1)]
    texto = _texto(fatos)
    assert "(o meuWatt respondeu erro 500)" in texto and texto.count("erro 500") == 1
    assert "http" not in texto and "For more" not in texto
    fatos.append(status_usinas.avaliar(_u("Pereiras", i=9), httpx.ReadTimeout("x", request=_req()), None, AGORA,
                                       FRESCOR))
    texto = _texto(fatos)
    assert "Ibitinga, Ouro Fino, Tietê: o meuWatt respondeu erro 500" in texto
    assert "Pereiras: o meuWatt não respondeu a tempo" in texto


def test_falha_parcial_diz_o_motivo_inteiro_na_linha_da_usina():
    ok = status_usinas.avaliar(_u("Aaa", i=1), apoio.monitoramento(AGORA), apoio.leituras(AGORA), AGORA, FRESCOR)
    ruim = status_usinas.avaliar(_u("Tietê", i=2), _erro_http(502), None, AGORA, FRESCOR)
    texto = _texto([ok, ruim])
    assert "Tietê — não consegui ler: o meuWatt respondeu erro 502" in texto and "http" not in texto


def test_lista_longa_sai_inteira_sem_reticencias():
    """Mais de 8 inversores parados: todos os nomes, nenhum "e mais N" (o WhatsApp e o Telegram não têm onde ver o
    resto; o texto longo é dividido em partes pela quebra de linha, nunca cortado)."""
    mon = apoio.monitoramento(AGORA, potencias=tuple([0.0] * 12 + [50_000.0] * 2))
    for i in mon["inverters"][:12]:
        i["down"] = True
    f = status_usinas.avaliar(_u("Pirapozinho"), mon, apoio.leituras(AGORA), AGORA, FRESCOR)
    texto = _texto([f])
    assert f.estado == "amarelo"
    assert all(f"Inv {n}," in texto or f"Inv {n}\n" in texto for n in range(1, 13))
    assert "e mais" not in texto and "…" not in texto


def test_inversor_ignorado_fica_fora_da_conta():
    mon = apoio.monitoramento(AGORA, potencias=(50_000.0, 0.0))
    mon["inverters"][1].update(down=True, ignored=True)
    f = status_usinas.avaliar(_u("Tietê"), mon, apoio.leituras(AGORA), AGORA, FRESCOR)
    assert f.estado == "verde" and f.prova["inversores"] == 1 and "Inv 2" not in _texto([f])


def test_reles_pela_reserva_aparecem_na_mensagem():
    """B1: Leituras fora e o relé ok pela reserva: a mensagem diz que leu pela reserva (não só a prova)."""
    f = status_usinas.avaliar(_u("Ouro Fino"), apoio.monitoramento(AGORA), RuntimeError("503"), AGORA, FRESCOR)
    assert "relés lidos pela reserva" in _texto([f])


def test_partes_nunca_cortam_palavra():
    from app.services.central import canais

    linha = " ".join(f"palavra{i}" for i in range(400))
    partes = canais._partes("Cabeçalho\n" + linha, 300)
    assert all(len(p) <= 300 for p in partes)
    assert " ".join(p.replace("\n", " ") for p in partes) == "Cabeçalho " + linha


def test_nenhum_texto_da_central_e_fatiado_nem_tem_reticencias():
    """⛔ Texto NUNCA é cortado (CLAUDE.md): nenhuma fatia `x[:N]` e nenhum "…"/"..." nas frases da Central (fora das
    docstrings). A única fatia aceita é a do user-agent gravado na auditoria (cabeçalho do navegador, não é frase)."""
    import ast
    import pathlib

    base = pathlib.Path(__file__).resolve().parents[1] / "app"
    arquivos = sorted((base / "services" / "central").glob("*.py")) + [base / "api" / "v1" / "empresa_central.py"]
    assert len(arquivos) > 5
    for arq in arquivos:
        arvore = ast.parse(arq.read_text(encoding="utf-8"))
        docs = {id(n.body[0].value) for n in ast.walk(arvore)
                if isinstance(n, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
                and n.body and isinstance(n.body[0], ast.Expr) and isinstance(n.body[0].value, ast.Constant)}
        for n in ast.walk(arvore):
            if isinstance(n, ast.Constant) and isinstance(n.value, str) and id(n) not in docs:
                assert "…" not in n.value and "..." not in n.value, f"{arq.name}: reticências em {n.value!r}"
            if isinstance(n, ast.Subscript) and isinstance(n.slice, ast.Slice) and n.slice.lower is None \
                    and n.slice.upper is not None:
                trecho = ast.unparse(n)
                assert arq.name == "auditoria.py" and "user-agent" in trecho, f"{arq.name}: fatia {trecho}"
