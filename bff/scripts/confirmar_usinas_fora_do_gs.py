"""Aplica as decisões do Renan sobre as usinas da fila `gs_usinas_a_confirmar` (10/12/2026).

O dono: "são usinas esporádicas e micro, e o Gestão Solar é a FONTE ÚNICA, então todas entram no GS". A lista saiu do
banco de produção (terminal Nuvem); a decisão é dele, e este script só a aplica.

Pelo MESMO caminho da tela da fila (oem-gs › Usinas › a confirmar): cada decisão chama a própria rota
`api/v1/empresa.decidir_usina_a_confirmar`, com a conta do gerente que decidiu, então valem as mesmas travas (o pedido
já decidido, a usina de lá já ligada, a do GS já ligada a outra desse sistema, outra empresa) e a mesma trilha (o
`decidido_por` do pedido e o histórico da usina). As 4 do TermoVision são DISPENSADAS ("descartada", o
botão Descartar da tela): ficam só no TermoVision. Depois de cada decisão APLICADA, uma linha `observacao` no histórico
da usina diz que veio do Renan pela Nuvem e, nas criadas, que é esporádica/micro e, quando for o caso, a possível
duplicata. O modelo não tem campo de esporádica/micro nem de observação: fica no histórico, que é o registro da usina.

ENSAIO é o padrão: cada decisão roda o caminho inteiro numa transação que é DESFEITA no fim (nada é gravado) e o script
imprime o que faria. `--aplicar` grava, uma decisão por transação. Idempotente: o pedido já decidido é pulado e dito
("já decidido"), então rodar de novo não cria nem liga nada outra vez.

Rodar de dentro de `bff/`, com as variáveis do cofre (nada de .env na srvclaude):

    cofre com ".env Gestao Solar/Gestao-Solar/bff/.env" env PYTHONPATH=. venv/bin/python \\
        scripts/confirmar_usinas_fora_do_gs.py                 # ensaio
    cofre com ".env Gestao Solar/Gestao-Solar/bff/.env" env PYTHONPATH=. venv/bin/python \\
        scripts/confirmar_usinas_fora_do_gs.py --aplicar        # grava

O ensaio mostra a ORIGEM de cada usina do GS que recebe um vínculo: a que veio do TermoVision (o Renan, 10/12/2026:
"o TermoVision é a ÚNICA EXCEÇÃO… FICAM SÓ NO TERMOVISION") não recebe a usina do meuPlano, que entra NOVA, marcada
"possível duplicata, revisar". No fim, só leitura, a lista das usinas JÁ no GS de origem ou vínculo TermoVision.

`--gerente <login>` troca a conta em nome de quem a decisão é registrada (padrão: renan.marquezini).
"""

from __future__ import annotations

import argparse
import sys
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.empresa import MembroDaEmpresa
from app.models.plant import PlantLink, UsinaAConfirmar
from app.models.user import User

QUEM = "Renan (via Nuvem)"
ESPORADICA = "usina esporádica/micro"


@dataclass(frozen=True)
class Decisao:
    sistema: str            # como o pedido guarda: meuplano | termovision
    referencia: str         # o id de lá
    nome_la: str            # o nome que o Renan viu na lista (conferido contra o pedido)
    acao: str               # mesma | outra | descartar
    alvo: str | None = None  # mesma: o nome da usina do GS
    nota: str = ""           # outra: a observação (possível duplicata)


def _m(ref: str, nome: str, alvo: str) -> Decisao:
    return Decisao("meuplano", ref, nome, "mesma", alvo)


def _d(ref: str, nome: str) -> Decisao:
    return Decisao("termovision", ref, nome, "descartar")


def _n(ref: str, nome: str, nota: str = "") -> Decisao:
    return Decisao("meuplano", ref, nome, "outra", nota=nota)


DECISOES: list[Decisao] = [
    # VINCULAR: a pendente é a usina que já existe no GS
    _m("2469", "BOITUVA AREA 170", "Boituva 170"),
    _m("2470", "CERQUILHO AREA 309", "Cerquilho"),
    _m("2471", "CONCHAS AREA 314", "Conchas"),
    _m("2472", "INDAIATUBA AREA 235", "Indaiatuba 235"),
    _m("2474", "MAIRINQUE AREA 205", "Mairinque"),
    _m("2476", "SOROCABA AREA 224", "Sorocaba 224"),
    _m("503", "UFV SÍTIO", "UFV Sitio Solis"),
    _m("504", "UFV ZEZE", "Zeze Vieira"),
    _m("852", "UFV Itatiba", "Itatiba - Ineer"),
    # CRIAR: usina nova no GS, sem parecida
    _n("2466", "ALUMINIO 177"),
    _n("2467", "BADY 01 AREA 318"),
    _n("2468", "BADY BASSIT 02 - AREA 319", "possível duplicata de Bady Bassit 2 (não unida)"),
    _n("2473", "ITATIBA AREA 248"),
    _n("2475", "SALTO AREA 246"),
    _n("2453", "UFV São Lourenço do Sul"),
    # AMBÍGUAS: o Renan mandou entrar todas; nova, marcada para revisar, sem unir
    _n("2455", "UFV Monte Sião", "possível duplicata, revisar: Monte Sião 6 ou Monte Sião 7"),
    _n("2465", "UFV TIETÊ (DEMONSTRAÇÃO)", "possível duplicata, revisar: Tiete"),
    _n("454", "UFV Stuqui", "possível duplicata, revisar: Stuqui - UFV 1 - Loja ou Stuqui - UFV 4 - Elias"),
    # DISPENSAR (correção do Renan, 10/12/2026): as 4 do TermoVision são excesso e ficam SÓ no TermoVision. Na fila
    # vira a decisão "descartada" da tela (o botão Descartar): nada é criado nem ligado no GS, e as usinas do GS com
    # esses nomes (Bady Bassit 2, UFV PANTANO GRANDE, Mairinque, Itatiba - Ineer) não são tocadas.
    _d("e5jkdbk0", "Bady 2 (Solarorto)"),
    _d("f9xbd32n", "Pântano Grande"),
    _d("khp6ynxr", "Mairinque 205"),
    _d("n73tye3n", "Itatiba - Ineer"),
]


def _chave(texto: str | None) -> str:
    """O nome para comparar: sem acento, sem caixa, espaços juntados. Só igualdade: nada de "parecido"."""
    sem = unicodedata.normalize("NFKD", texto or "").encode("ascii", "ignore").decode()
    return " ".join(sem.lower().split())


def _gerente(db: Session, login: str) -> User:
    g = db.scalar(select(User).where(User.apelido == login))
    if g is None or not g.ativo or not g.abre_empresa:
        raise SystemExit(f"A conta {login!r} não existe, está inativa ou não é gerente da O&M.")
    return g


def _da_empresa(db: Session, gerente: User, empresa_id: int) -> bool:
    if gerente.empresa_id == empresa_id:
        return True
    return db.scalar(select(MembroDaEmpresa.id).where(MembroDaEmpresa.user_id == gerente.id,
                                                      MembroDaEmpresa.empresa_id == empresa_id)) is not None


def _alvo(db: Session, empresa_id: int, nome: str) -> PlantLink:
    achadas = [u for u in db.scalars(select(PlantLink).where(PlantLink.empresa_id == empresa_id))
               if _chave(u.nome) == _chave(nome)]
    if len(achadas) != 1:
        raise ValueError(f"a usina do GS {nome!r} casou com {len(achadas)} usinas da empresa (precisa ser 1)")
    return achadas[0]


@dataclass(frozen=True)
class Origem:
    texto: str              # para a pessoa ler: "TermoVision (criada em 12/11/2026 14:03)"
    termovision: bool       # nasceu do TermoVision, ou só tem o TermoVision sem o histórico de criação
    criada_em: datetime | None
    tv_desde: datetime | None


def origem(db: Session, link: PlantLink) -> Origem:
    """De onde a usina do GS veio, pelo histórico dela (só leitura). A linha "criada" diz o sistema que pediu e o
    vínculo com que nasceu ("Mapa no TermoVision: …" quando nasceu do TermoVision, inclusive pela fila, onde o sistema
    gravado é "gs"). Sem a linha "criada" (usina de antes do histórico), a origem é desconhecida; se ela só tem o
    TermoVision (nem meuWatt nem meuPlano), é tratada como do TermoVision: na dúvida, não se liga nada a ela."""
    from app.models.plant import HistoricoDaUsina

    linhas = db.scalars(select(HistoricoDaUsina).where(HistoricoDaUsina.plant_link_id == link.id)
                        .order_by(HistoricoDaUsina.em, HistoricoDaUsina.id)).all()
    criada = next((h for h in linhas if h.campo == "criada"), None)
    tv = next((h for h in linhas if h.campo == "tv_codigo" and h.depois), None)
    tv_desde = tv.em if tv else (criada.em if criada and (criada.depois or "").startswith(_TV) else None)
    if criada is not None:
        do_tv = criada.sistema == "termovision" or (criada.depois or "").startswith(_TV)
        quem = "TermoVision" if do_tv else {"gs": "Gestão Solar", "meuwatt": "meuWatt", "meuplano": "meuPlano"}.get(
            criada.sistema, criada.sistema)
        return Origem(f"{quem} (criada em {_quando(criada.em)}: {criada.depois})", do_tv, criada.em, tv_desde)
    so_tv = bool(link.tv_codigo) and not link.mw_plant_slug and link.mp_usina_id is None
    return Origem("desconhecida (anterior ao histórico)" + ("; só tem o TermoVision" if so_tv else "")
                  + (f"; ligada ao TermoVision {link.tv_codigo}" if link.tv_codigo else ""), so_tv, None, tv_desde)


_TV = "Mapa no TermoVision"


def _quando(em: datetime | None) -> str:
    return em.strftime("%d/%m/%Y %H:%M") if em else "—"


def usinas_do_termovision(db: Session) -> list[tuple[PlantLink, Origem]]:
    """As usinas JÁ no GS que vieram do TermoVision ou estão ligadas a ele (só leitura: o Renan decide)."""
    saida = []
    for u in db.scalars(select(PlantLink).order_by(PlantLink.id)):
        o = origem(db, u)
        if o.termovision or u.tv_codigo:
            saida.append((u, o))
    return saida


def aplicar_uma(db: Session, d: Decisao, gerente: User) -> str:
    """Aplica UMA decisão na sessão (a rota dá o commit dela). Devolve a frase do que aconteceu; levanta ValueError
    com o motivo quando a decisão não pode ser aplicada."""
    from app.api.v1.empresa import DecisaoIn, decidir_usina_a_confirmar
    from app.services import dados_da_usina

    pedidos = db.scalars(select(UsinaAConfirmar).where(UsinaAConfirmar.sistema == d.sistema,
                                                       UsinaAConfirmar.referencia == d.referencia)).all()
    if not pedidos:
        raise ValueError("não há pedido na fila com este sistema e referência")
    if len(pedidos) > 1:
        raise ValueError(f"há {len(pedidos)} pedidos (empresas diferentes) com esta referência: decida pela tela")
    p = pedidos[0]
    nome_pedido = (p.dados or {}).get("nome")
    if _chave(nome_pedido) != _chave(d.nome_la):
        raise ValueError(f"o pedido se chama {nome_pedido!r}, não {d.nome_la!r}: confira a lista")
    if p.decisao is not None:
        u = db.get(PlantLink, p.usina_id) if p.usina_id else None
        return f"já decidido antes ({p.decisao}{f', {u.nome} #{u.id}' if u else ''}): nada a fazer"
    if not _da_empresa(db, gerente, p.empresa_id):
        raise ValueError(f"o pedido é da empresa {p.empresa_id}, e {gerente.apelido} não é dela")
    gerente.empresa_da_sessao = p.empresa_id      # o que a guarda do oem-gs põe depois de conferir a empresa
    alvo = _alvo(db, p.empresa_id, d.alvo) if d.acao == "mesma" else None
    de_onde = ""
    if alvo is not None:
        o = origem(db, alvo)
        de_onde = f" [alvo #{alvo.id} {alvo.nome}, origem: {o.texto}]"
        if o.termovision:
            # o esclarecimento do Renan (10/12/2026): o TermoVision é de clientes avulsos e fica SÓ lá; usina do
            # meuPlano não se liga a uma usina do GS que veio de lá: entra NOVA, marcada, e ele decide depois
            d = Decisao(d.sistema, d.referencia, d.nome_la, "outra",
                        nota=f"possível duplicata, revisar: {alvo.nome} (#{alvo.id}, de origem TermoVision; não ligada)")
            alvo = None
    try:
        r = decidir_usina_a_confirmar(p.id, DecisaoIn(decisao=d.acao, gs=alvo.id if alvo else None), db, gerente)
    except HTTPException as e:
        raise ValueError(f"a rota recusou ({e.status_code}): {e.detail}") from None
    if d.acao == "descartar":                    # sem usina no GS: a trilha é o decidido_por/decidido_em do pedido
        return f"DISPENSADA (fica só no {d.sistema}; nada criado nem ligado no GS)"
    link = db.get(PlantLink, r["usina"]["id"])
    nota = f"Decisão de {QUEM} sobre a fila de confirmação ({d.sistema} {d.referencia} «{d.nome_la}»)"
    if d.acao == "outra":
        nota += f"; {ESPORADICA}" + (f"; {d.nota}" if d.nota else "")
    dados_da_usina.historico(db, link, "observacao", None, nota, por=gerente, sistema="gs",
                             motivo=f"decisão de {QUEM} (scripts/confirmar_usinas_fora_do_gs.py)")
    db.commit()
    if d.acao == "mesma":
        return f"LIGADA à usina do GS {link.nome} #{link.id}{de_onde}"
    return f"CRIADA no GS: {link.nome} #{link.id} ({'no aplicativo' if link.ativo else 'fora do aplicativo'})" + \
        (f" — {d.nota}" if d.nota else "") + de_onde


def rodar(fabrica: Callable[[], Session], aplicar: bool, login: str, saida=print) -> dict:
    contagem = {"feitas": 0, "ja_decididas": 0, "recusadas": 0}
    saida(f"{'APLICANDO' if aplicar else 'ENSAIO (nada é gravado; --aplicar grava)'} — {len(DECISOES)} decisões, "
          f"em nome de {login}")
    for d in DECISOES:
        db = fabrica()
        if not aplicar:
            db.commit = db.flush                 # o caminho inteiro roda; o rollback do fim desfaz
        try:
            frase = aplicar_uma(db, d, _gerente(db, login))
            contagem["ja_decididas" if frase.startswith("já decidido") else "feitas"] += 1
        except ValueError as e:
            frase = f"NÃO APLICADA: {e}"
            contagem["recusadas"] += 1
        finally:
            if not aplicar:
                db.rollback()
            db.close()
        saida(f"  {d.sistema:<11} {d.referencia:<9} {d.nome_la:<28} → {frase}")
    saida(f"Resumo: {contagem['feitas']} {'feitas' if aplicar else 'seriam feitas'}, {contagem['ja_decididas']} já "
          f"decididas, {contagem['recusadas']} não aplicáveis.")
    db = fabrica()
    try:
        lista = usinas_do_termovision(db)
        saida(f"\nUsinas JÁ no GS com origem ou vínculo TermoVision (só leitura; nada foi mudado nelas): {len(lista)}")
        for u, o in lista:
            saida(f"  #{u.id:<5} {u.nome:<32} origem: {o.texto}; TermoVision: {u.tv_codigo or '—'} desde "
                  f"{_quando(o.tv_desde)}; meuWatt: {u.mw_plant_slug or '—'}; meuPlano: {u.mp_usina_id or '—'}; "
                  f"{'no aplicativo' if u.ativo else 'fora do aplicativo'}")
    finally:
        db.rollback()
        db.close()
    return contagem


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--aplicar", action="store_true", help="grava (sem isto, só o ensaio)")
    ap.add_argument("--gerente", default="renan.marquezini", help="a conta em nome de quem a decisão é registrada")
    args = ap.parse_args()
    from app.core.db import SessionLocal
    c = rodar(SessionLocal, args.aplicar, args.gerente)
    return 1 if c["recusadas"] else 0


if __name__ == "__main__":
    sys.exit(main())
