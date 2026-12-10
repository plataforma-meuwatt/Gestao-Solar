"""O modelo editável da mensagem: blocos de texto com chaves `{nome}` de uma LISTA BRANCA por bloco.

Sem `str.format` (deixa `{x.__class__}` andar por atributo e `{0}`/`{hora!r}` mudarem o que sai), sem Jinja (não está
nas dependências e é linguagem demais para quem só quer trocar uma palavra), sem `eval`. A troca é uma regex
`\\{([a-z_]+)\\}` sobre um dicionário; ao SALVAR, tudo o que tem chave fora da lista do bloco, ou chave e chaveta que não
formam `{nome}`, é recusado com a frase (422). O compositor (`status_usinas`) calcula os FATOS; o texto é dado.
"""

from __future__ import annotations

import re

#: Bloco → as chaves que ele aceita, e o que cada bloco é (a tela mostra).
BLOCOS: dict[str, tuple[set[str], str]] = {
    "cabecalho": ({"hora", "data", "atraso"}, "A primeira linha."),
    "linha_usina": ({"icone", "usina", "resumo", "leitura_hora"}, "Uma usina que pede atenção (ou sem dado)."),
    "linha_ok_agrupada": ({"icone", "usina"}, "Cada usina sem problema, na linha das que estão bem."),
    "separador_ok": (set(), "O que vai entre as usinas sem problema."),
    "tudo_normal": ({"icone", "n_usinas", "leituras"}, "Quando nenhuma usina pede atenção."),
    "titulo_problemas": (set(), "O título da lista de problemas."),
    "linha_problema": ({"usina", "problema"}, "Um problema."),
    "linha_sem_monitoramento": ({"icone", "usinas"}, "As usinas que não têm o meuWatt (só o meuPlano)."),
    "falha_total": ({"icone", "hora", "motivo"}, "Quando não deu para ler nenhuma usina."),
    "rodape": ({"fonte", "consulta"}, "A última linha (a fonte e a hora da consulta)."),
}
#: Os ícones de cada estado da usina.
ICONES = {"vermelho": "Parada", "amarelo": "Pede atenção", "branco": "Sem dado / não li", "verde": "Tudo certo"}
#: As chaves que os PARÂMETROS do modelo da Meta aceitam (a Meta recusa quebra de linha na variável).
CHAVES_META = {"hora", "data", "resumo_meta", "n_usinas", "n_problemas"}
TAMANHO_MAX = 300

_CHAVE = re.compile(r"\{([a-z_]+)\}")

PADRAO: dict = {
    "cabecalho": "☀️ Status das usinas · {hora} ({data}){atraso}",
    "linha_usina": "{icone} {usina} — {resumo} (leitura {leitura_hora})",
    "linha_ok_agrupada": "{icone} {usina}",
    "separador_ok": " · ",
    "tudo_normal": "{icone} Tudo normal nas {n_usinas} usinas (leituras {leituras})",
    "titulo_problemas": "Problemas",
    "linha_problema": "• {usina}: {problema}",
    "linha_sem_monitoramento": "{icone} Sem monitoramento no meuWatt: {usinas}",
    "falha_total": "{icone} Não consegui ler o meuWatt às {hora} ({motivo}). Nada aqui afirma estado.",
    "rodape": "Fonte: {fonte}, consulta das {consulta}.",
    "icones": {"vermelho": "🔴", "amarelo": "🟡", "branco": "⚪", "verde": "🟢"},
}
#: O modelo padrão da Meta (nulo = não usa modelo). O nome é DADO: a versão guarda o que a pessoa escolheu.
PARAMETROS_META_PADRAO = ["{hora}", "{resumo_meta}"]


class ModeloInvalido(ValueError):
    """A frase vai à pessoa como veio (422)."""


def conferir_texto(texto: object, permitidas: set[str], onde: str, tamanho: int = TAMANHO_MAX) -> str:
    """Recusa chave fora da lista e chaveta solta. Devolve o texto."""
    if not isinstance(texto, str):
        raise ModeloInvalido(f"O bloco «{onde}» tem de ser um texto.")
    if len(texto) > tamanho:
        raise ModeloInvalido(f"O bloco «{onde}» passa de {tamanho} caracteres ({len(texto)}).")
    for nome in _CHAVE.findall(texto):
        if nome not in permitidas:
            lista = ", ".join("{" + c + "}" for c in sorted(permitidas)) or "nenhuma"
            raise ModeloInvalido(f"A chave {{{nome}}} não vale no bloco «{onde}». Valem: {lista}.")
    resto = _CHAVE.sub("", texto)
    if "{" in resto or "}" in resto:
        raise ModeloInvalido(f"O bloco «{onde}» tem uma chave escrita de um jeito que não vale (só {{nome}}, com "
                             "letras minúsculas e sublinhado).")
    return texto


def conferir(modelo: object) -> dict:
    """O modelo inteiro: todos os blocos e os quatro ícones. Bloco a mais é recusado (ninguém o usaria)."""
    if not isinstance(modelo, dict):
        raise ModeloInvalido("O modelo tem de ter os blocos de texto.")
    esperado = set(BLOCOS) | {"icones"}
    if (faltam := esperado - set(modelo)):
        raise ModeloInvalido("Faltam blocos no modelo: " + ", ".join(sorted(faltam)) + ".")
    if (sobram := set(modelo) - esperado):
        raise ModeloInvalido("Blocos desconhecidos no modelo: " + ", ".join(sorted(sobram)) + ".")
    saida = {b: conferir_texto(modelo[b], BLOCOS[b][0], b) for b in BLOCOS}
    icones = modelo["icones"]
    if not isinstance(icones, dict) or set(icones) != set(ICONES):
        raise ModeloInvalido("Os ícones são quatro: " + ", ".join(ICONES) + ".")
    saida["icones"] = {k: conferir_texto(v, set(), f"ícone {k}", tamanho=8) for k, v in icones.items()}
    return saida


def conferir_meta(meta: object) -> dict | None:
    """`{nome, idioma, parametros}` ou nulo. O nome é o do modelo aprovado na Meta; os parâmetros, sem quebra de linha."""
    if meta in (None, {}):
        return None
    if not isinstance(meta, dict):
        raise ModeloInvalido("O modelo da Meta tem nome, idioma e parâmetros.")
    nome = str(meta.get("nome") or "")
    if not re.fullmatch(r"[a-z0-9_]{1,80}", nome):
        raise ModeloInvalido("O nome do modelo da Meta é como está lá: letras minúsculas, números e sublinhado.")
    idioma = str(meta.get("idioma") or "pt_BR")
    if not re.fullmatch(r"[a-z]{2}(_[A-Z]{2})?", idioma):
        raise ModeloInvalido("O idioma do modelo da Meta é como «pt_BR».")
    params = meta.get("parametros")
    params = PARAMETROS_META_PADRAO if params is None else params
    if not isinstance(params, list) or len(params) > 5:
        raise ModeloInvalido("O modelo da Meta leva até 5 parâmetros.")
    for i, p in enumerate(params, 1):
        conferir_texto(p, CHAVES_META, f"parâmetro {i} do modelo da Meta", tamanho=200)
        if "\n" in p:
            raise ModeloInvalido("A Meta recusa quebra de linha nos parâmetros do modelo.")
    return {"nome": nome, "idioma": idioma, "parametros": list(params)}


def render(texto: str, valores: dict[str, object]) -> str:
    """Troca SÓ `{nome}` pelo valor do dicionário (texto). Nada de atributo, índice ou conversão."""
    return _CHAVE.sub(lambda m: str(valores.get(m.group(1), "")), texto)
