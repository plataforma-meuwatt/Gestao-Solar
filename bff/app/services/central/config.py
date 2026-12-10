"""A configuração de uma versão: o que a tela manda, conferido, normalizado e com o hash.

Tudo o que muda o comportamento do gatilho é DADO aqui (horários, dias, usinas, destinatários e os canais de CADA um,
modelo, nome do modelo da Meta, limites; os canais em si são linhas de `gs_central_canais`) — o código só traz a SUGESTÃO do primeiro rascunho (`rascunho`). Destinatário e usina são
conferidos contra a empresa da sessão (nunca contra um id que a tela mandou de outra).
"""

from __future__ import annotations

import hashlib
import json
import re
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.plant import PlantLink
from app.models.user import User
from app.services import empresas
from app.services.central import agenda, modelo_texto

TIPOS = ("horario",)
CONTEUDOS = {"status_usinas": "Status das usinas"}
#: parâmetro → (padrão, mínimo, máximo, o que é)
PARAMETROS = {
    "frescor_min": (20, 5, 120, "Dado mais velho que isto não diz se a usina gera (min)"),
    "teto_atraso_min": (60, 10, 60, "Depois disto, o horário não sai mais: vira perdido ou falhou (min)"),
    "tentativas_max": (5, 1, 8, "Tentativas de envio por destinatário"),
}
MAX_DESTINATARIOS = 50
MAX_HORARIOS = 24
MOTIVO_MIN = 5
MOTIVO_MAX = 1000

CAMPOS = ("nome", "ligado", "tipo", "conteudo", "horarios", "dias", "fuso", "escopo", "destinatarios", "modelo",
          "modelo_meta", "parametros")


class ConfigInvalida(ValueError):
    """A frase vai à pessoa (422)."""


def rascunho(nome: str = "Status das usinas") -> dict:
    """A sugestão do código para o PRIMEIRO rascunho. Nasce desligado e SEM destinatários: ninguém recebe antes de uma
    pessoa escolher quem, com motivo, e ligar."""
    return {"nome": nome, "ligado": False, "tipo": "horario", "conteudo": "status_usinas",
            "horarios": ["08:00", "12:00", "15:00", "17:00"], "dias": [], "fuso": "America/Sao_Paulo",
            "escopo": {"todas": True, "menos": []}, "destinatarios": [], "modelo": dict(modelo_texto.PADRAO),
            "modelo_meta": None, "parametros": {k: v[0] for k, v in PARAMETROS.items()}}


def _horarios(v: Any) -> list[str]:
    if not isinstance(v, list) or not v:
        raise ConfigInvalida("Diga pelo menos um horário.")
    if len(v) > MAX_HORARIOS:
        raise ConfigInvalida(f"São no máximo {MAX_HORARIOS} horários.")
    saida = set()
    for h in v:
        m = re.fullmatch(r"([01]\d|2[0-3]):([0-5]\d)", str(h).strip())
        if not m:
            raise ConfigInvalida(f"Horário «{h}» não vale: use HH:MM, de 00:00 a 23:59.")
        saida.add(m.group(0))
    return sorted(saida)


def _dias(v: Any) -> list[int]:
    if v in (None, []):
        return []
    if not isinstance(v, list) or any(not isinstance(d, int) or isinstance(d, bool) or not 0 <= d <= 6 for d in v):
        raise ConfigInvalida("Os dias vão de 0 (segunda) a 6 (domingo); nenhum = todo dia.")
    dias = sorted(set(v))
    return [] if dias == list(range(7)) else dias


def usinas_da_empresa(db: Session, empresa_id: int) -> list[PlantLink]:
    """As usinas que a Central pode citar: as mesmas de `motor.usinas_do_escopo` (B3 da revisão: a ativa só do
    TermoVision aparecia no editor e nunca entrava na mensagem)."""
    from sqlalchemy import or_

    return list(db.scalars(select(PlantLink).where(
        PlantLink.empresa_id == empresa_id, PlantLink.ativo,
        or_(PlantLink.mw_plant_slug.is_not(None), PlantLink.mp_usina_id.is_not(None))).order_by(PlantLink.nome)).all())


def _ids(v: Any) -> list[int]:
    if not isinstance(v, list) or any(not str(x).isdigit() for x in v):
        raise ConfigInvalida("As usinas são uma lista de números.")
    return sorted({int(x) for x in v})


def _escopo(db: Session, empresa_id: int, v: Any) -> dict:
    ids = {u.id for u in usinas_da_empresa(db, empresa_id)}
    if not isinstance(v, dict):
        raise ConfigInvalida("Diga quais usinas: todas (menos algumas) ou uma lista.")
    if v.get("todas"):
        menos = _ids(v.get("menos") or [])
        if (fora := set(menos) - ids):
            raise ConfigInvalida(f"Usina(s) {sorted(fora)} não são desta empresa.")
        return {"todas": True, "menos": menos}
    lista = _ids(v.get("usinas") or [])
    if not lista:
        raise ConfigInvalida("Escolha pelo menos uma usina (ou todas).")
    if (fora := set(lista) - ids):
        raise ConfigInvalida(f"Usina(s) {sorted(fora)} não são desta empresa.")
    return {"usinas": lista}


def contas_validas(db: Session, empresa_id: int) -> dict[int, User]:
    """As contas ATIVAS desta empresa (a de origem ou membro): quem pode ser destinatário."""
    return {u.id: u for u in db.scalars(select(User).where(empresas.contas_da_empresa(empresa_id), User.ativo)
                                        .order_by(User.nome)).all()}


def _destinatarios(db: Session, empresa_id: int, v: Any, ja_escolhidos: set | None = None) -> list[dict]:
    """`ja_escolhidos` = os pares (conta, canal) da versão anterior: o canal que o Renan desligou DEPOIS de escolhido não
    trava a edição do resto (o envio dele fica "sem canal", visível); canal desligado NOVO é recusado."""
    if not isinstance(v, list):
        raise ConfigInvalida("Os destinatários são uma lista.")
    if len(v) > MAX_DESTINATARIOS:
        raise ConfigInvalida(f"São no máximo {MAX_DESTINATARIOS} destinatários.")
    from app.services.central import canais as svc_canais

    contas = contas_validas(db, empresa_id)
    catalogo = svc_canais.todos(db)
    vistos, saida = set(), []
    for d in v:
        if not isinstance(d, dict) or not str(d.get("user_id") or "").isdigit():
            raise ConfigInvalida("Cada destinatário é uma conta da empresa.")
        uid = int(d["user_id"])
        if uid not in contas:
            # a mesma frase para conta de outra empresa e conta que não existe: não ensina o que existe
            raise ConfigInvalida(f"A conta {uid} não é uma conta ativa desta empresa.")
        if uid in vistos:
            raise ConfigInvalida(f"{contas[uid].nome} está duas vezes na lista.")
        canais = sorted(set(d.get("canais") or []))
        if not canais:
            raise ConfigInvalida(f"Escolha ao menos um canal para {contas[uid].nome}.")
        for c in canais:
            if c not in catalogo:
                raise ConfigInvalida(f"Canal «{c}» não existe.")
            if not catalogo[c].habilitado and (uid, c) not in (ja_escolhidos or set()):
                raise ConfigInvalida(f"{catalogo[c].nome} está desligado: {catalogo[c].motivo or 'sem motivo dito'}")
        vistos.add(uid)
        saida.append({"user_id": uid, "canais": canais})
    return sorted(saida, key=lambda x: x["user_id"])


def _parametros(v: Any) -> dict:
    v = v if isinstance(v, dict) else {}
    saida = {}
    for k, (padrao, minimo, maximo, rotulo) in PARAMETROS.items():
        x = v.get(k, padrao)
        if not isinstance(x, int) or isinstance(x, bool) or not minimo <= x <= maximo:
            raise ConfigInvalida(f"{rotulo}: de {minimo} a {maximo}.")
        saida[k] = x
    if (sobram := set(v) - set(PARAMETROS)):
        raise ConfigInvalida("Parâmetro desconhecido: " + ", ".join(sorted(sobram)) + ".")
    return saida


def conferir(db: Session, empresa_id: int, cfg: Any, anterior: dict | None = None) -> dict:
    """A configuração inteira, normalizada (a mesma entrada dá o mesmo hash)."""
    if not isinstance(cfg, dict):
        raise ConfigInvalida("A configuração veio vazia.")
    nome = str(cfg.get("nome") or "").strip()
    if not 3 <= len(nome) <= 120:
        raise ConfigInvalida("O nome vai de 3 a 120 caracteres.")
    if cfg.get("tipo", "horario") not in TIPOS:
        raise ConfigInvalida("Por enquanto o gatilho é por horário.")
    if cfg.get("conteudo", "status_usinas") not in CONTEUDOS:
        raise ConfigInvalida("Conteúdo desconhecido.")
    fuso = cfg.get("fuso") or "America/Sao_Paulo"
    if fuso not in agenda.FUSOS:
        raise ConfigInvalida("O fuso é o de Brasília (America/Sao_Paulo).")
    try:
        modelo = modelo_texto.conferir(cfg.get("modelo"))
        meta = modelo_texto.conferir_meta(cfg.get("modelo_meta"))
    except modelo_texto.ModeloInvalido as e:
        raise ConfigInvalida(str(e)) from None
    return {"nome": nome, "ligado": bool(cfg.get("ligado")), "tipo": "horario", "conteudo": "status_usinas",
            "horarios": _horarios(cfg.get("horarios")), "dias": _dias(cfg.get("dias")), "fuso": fuso,
            "escopo": _escopo(db, empresa_id, cfg.get("escopo")),
            "destinatarios": _destinatarios(db, empresa_id, cfg.get("destinatarios"), {
                (d["user_id"], c) for d in (anterior or {}).get("destinatarios") or [] for c in d.get("canais") or []}),
            "modelo": modelo, "modelo_meta": meta, "parametros": _parametros(cfg.get("parametros"))}


def canonico(cfg: dict) -> str:
    return json.dumps({k: cfg.get(k) for k in CAMPOS}, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def hash_de(cfg: dict) -> str:
    return hashlib.sha256(canonico(cfg).encode()).hexdigest()


def da_versao(v) -> dict:
    """A configuração de uma linha de `gs_central_versoes`."""
    return {k: getattr(v, k) for k in CAMPOS}


def diferencas(antes: dict | None, depois: dict) -> dict:
    """{campo: [antes, depois]} só do que mudou (o modelo, por bloco)."""
    antes = antes or {}
    saida: dict = {}
    for k in CAMPOS:
        a, d = antes.get(k), depois.get(k)
        if k == "modelo" and isinstance(a, dict) and isinstance(d, dict):
            for b in sorted(set(a) | set(d)):
                if a.get(b) != d.get(b):
                    saida[f"modelo.{b}"] = [a.get(b), d.get(b)]
        elif a != d:
            saida[k] = [a, d]
    return saida
