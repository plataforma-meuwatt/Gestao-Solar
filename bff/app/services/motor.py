"""O motor de notificações: o que aconteceu, quem quer saber, e o envio.

Três perguntas, nesta ordem, e cada uma mora num lugar:

1. **O que aconteceu** — os coletores deste arquivo, um por tipo do catálogo. Eles leem
   os upstreams e devolvem eventos com uma CHAVE estável.
2. **Quem quer saber** — `services/notificacoes.destinatarios`, que aplica preferência do
   cliente, escopo de usina e aptidão (ativo, telefone, aceite). O motor não reimplementa
   nada disso: a tela da central mostra exatamente o que esta função responde.
3. **O envio** — um template aprovado por tipo, pelo gateway.

**A chave é o que impede repetir.** Ela descreve o EVENTO, não a execução: rodar o motor
de dez em dez minutos não manda dez vezes o mesmo aviso, porque a linha em
`gs_notificacoes_enviadas` (único por `user_id + chave`) já existe. E ela carrega o que
torna o evento novo — a parada do mesmo inversor DEPOIS de ele voltar tem `down_since`
diferente, então é evento novo e avisa de novo. É a diferença entre silenciar repetição e
silenciar o assunto.

**Toda tentativa vira linha, inclusive a que falhou.** O log existe para responder "por que
o cliente não recebeu", e uma tabela que só guarda sucesso não responde isso. Falha grava
`falhou` com a frase da Meta; a trava de repetição continua valendo, para um erro
permanente (número bloqueado, template pausado) não virar mil tentativas.

**Fora da janela de 24 h só sai template.** Todo aviso daqui é a empresa começando a
conversa, então é sempre template — nunca texto livre. Ver `TEMPLATE_POR_TIPO`.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.clients import whatsapp as gateway
from app.services import trava_de_horario
from app.core.datas import hoje as hoje_na_usina, hora_brt
from app.models.integracao import Produto
from app.models.notificacao import NotificacaoEnviada
from app.models.plant import PlantLink
from app.models.user import Perfil, User
from app.services import avisos as svc_avisos
from app.services import integracoes
from app.services import notificacoes as catalogo
from app.services import vinculos

log = logging.getLogger("gs.motor")
BRT = ZoneInfo("America/Sao_Paulo")

#: O modelo aprovado na Meta para cada tipo do catálogo.
#:
#: O nome é acordo com a conta da Meta: mudar aqui sem criar lá (ou o contrário) produz
#: recusa no envio, não erro de programa — por isso o diagnóstico confere os dois lados.
TEMPLATE_POR_TIPO: dict[str, str] = {
    "parada": "gs_usina_parada",
    "os_iniciada": "gs_manutencao_iniciada",
    "os_finalizada": "gs_manutencao_concluida",
    "energia_dia": "gs_energia_dia",
    "energia_semana": "gs_energia_semana",
    "energia_mes": "gs_energia_mes",
}


#: Os modelos que começam pelo nome de quem recebe ("Olá, {{1}}!"): o primeiro nome vai na frente dos parâmetros.
COM_NOME = {"gs_manutencao_iniciada", "gs_manutencao_concluida"}


def parametros_para(template: str, nome: str, parametros: list[str]) -> list[str]:
    return [(nome or "").split()[0] if (nome or "").strip() else "cliente", *parametros] \
        if template in COM_NOME else parametros


@dataclass(frozen=True)
class Evento:
    """Algo que aconteceu numa usina, pronto para virar mensagem."""

    tipo: str
    plant_link_id: int
    #: Estável e descritiva do evento — não da execução. Entra em `gs_notificacoes_enviadas`.
    chave: str
    #: Os `{{1}}`, `{{2}}`… do template, na ordem.
    parametros: list[str]
    #: A hora do EVENTO, para a trava de horário (`services/trava_de_horario.py`): sem ela, ou com mais de 1 h, o
    #: modelo não sai. O resumo de um período fechado e a agenda do dia são o próprio evento: a hora da emissão.
    evento_em: datetime | str | None = None


@dataclass
class Linha:
    """O que aconteceu com UM destinatário de UM evento."""

    tipo: str
    chave: str
    usuario_id: int
    usuario: str
    usina: str
    situacao: str  # enviada | falhou | repetida | simulada | barrada (a trava de horário)
    detalhe: str | None = None


@dataclass
class Relatorio:
    eventos: int = 0
    enviadas: int = 0
    falhas: int = 0
    repetidas: int = 0
    simuladas: int = 0
    linhas: list[Linha] = field(default_factory=list)
    #: Tipos que não puderam ser coletados, com o motivo. Não é erro do motor: upstream
    #: fora do ar, usina sem vínculo, ninguém com token.
    avisos: list[str] = field(default_factory=list)
    #: Usinas em que o meuWatt acabou de confirmar parada (webhook): sem a persistência daqui.
    imediatas: frozenset[str] = frozenset()


# ── formatação ──────────────────────────────────────────────────────────────


def _numero(valor: float) -> str:
    """pt-BR: ponto de milhar, vírgula decimal. O cliente lê a mensagem, não o JSON."""
    return f"{valor:,.1f}".replace(",", "§").replace(".", ",").replace("§", ".")


def _data(d: date) -> str:
    return d.strftime("%d/%m/%Y")


MESES = (
    "janeiro", "fevereiro", "março", "abril", "maio", "junho",
    "julho", "agosto", "setembro", "outubro", "novembro", "dezembro",
)


def _mes_por_extenso(d: date) -> str:
    return f"{MESES[d.month - 1]} de {d.year}"


# ── leitura dos upstreams ───────────────────────────────────────────────────


def _usinas_com_interesse(db: Session, tipo: str | tuple[str, ...]) -> dict[int, PlantLink]:
    """As usinas em que ALGUÉM marcou este tipo — o universo que vale a pena consultar.

    Sem este filtro o motor leria todas as usinas a cada volta para descobrir, no fim, que
    ninguém pediu aviso nenhum. A carga no upstream é do tamanho do interesse real.
    """
    from app.models.notificacao import NotificacaoPreferencia

    tipos = (tipo,) if isinstance(tipo, str) else tipo
    ids = set(
        db.scalars(
            select(NotificacaoPreferencia.plant_link_id).where(
                NotificacaoPreferencia.tipo.in_(tipos)
            )
        ).all()
    )
    if "os_finalizada" in tipos:                           # quem soube da chegada hoje fica sabendo do fim
        ids |= set(_avisados_da_chegada(db, hoje_na_usina()))
    if not ids:
        return {}
    links = db.scalars(
        select(PlantLink).where(PlantLink.id.in_(ids), PlantLink.ativo)
    ).all()
    return {l.id: l for l in links}


def _leitor(db: Session, plant_link_id: int, produto: Produto) -> int | None:
    """Um cliente com acesso à usina E com token do produto — quem empresta a leitura.

    Mesma razão de `services/avisos`: a leitura de uma usina é igual para todo mundo que a
    enxerga, e repeti-la por pessoa multiplicaria a carga no upstream sem trazer dado novo.
    Usina sem ninguém conectado fica de fora, em silêncio — não temos como saber o estado
    dela, e calar é melhor do que inventar.
    """
    from app.api.v1.plants import usinas_do_usuario
    from app.models.user import UserPlantAccess

    candidatos = list(
        db.scalars(
            select(User)
            .join(UserPlantAccess, UserPlantAccess.user_id == User.id)
            .where(UserPlantAccess.plant_link_id == plant_link_id, User.ativo)
        ).all()
    )
    # O GERENTE não tem concessão — ele vê a carteira da empresa por ser gerente —, e é
    # justamente ele quem costuma ter o token dos produtos. Procurar só em
    # `gs_user_plant_access` deixava toda usina sem leitor no dia em que as concessões
    # dele foram removidas: o relatório enchia de "ninguém com token do meuWatt para ler"
    # e nenhum aviso de parada saía. `usinas_do_usuario` é a MESMA régua de alcance que o
    # aplicativo usa, então quem enxerga a usina lá enxerga aqui.
    gerentes = db.scalars(
        select(User).where(User.ativo, User.perfil == Perfil.GESTOR_EMPRESA)
    ).all()
    candidatos += [
        g for g in gerentes
        if any(u.id == plant_link_id for u in usinas_do_usuario(db, g))
    ]
    for pessoa in candidatos:
        if vinculos.obter(db, pessoa.id, produto) is not None:
            return pessoa.id
    return None


# ── coletores ───────────────────────────────────────────────────────────────


async def _coletar_parada(db: Session, rel: Relatorio) -> list[Evento]:
    """Inversor em falha material agora, pela mesma régua das telas (`services/avisos`)."""
    eventos: list[Evento] = []
    for link in _usinas_com_interesse(db, "parada").values():
        if not link.mw_plant_slug:
            continue
        dono = _leitor(db, link.id, Produto.MEUWATT)
        if dono is None:
            rel.avisos.append(f"{link.nome}: ninguém com token do meuWatt para ler.")
            continue
        try:
            cliente = vinculos.cliente_meuwatt(db, dono)
            agora = await cliente.monitoramento_atual(link.mw_plant_slug)
        except Exception as exc:  # noqa: BLE001
            rel.avisos.append(f"{link.nome}: monitoramento indisponível ({exc}).")
            continue

        for inv in svc_avisos._parados(agora, link.mw_plant_slug in rel.imediatas):
            equipamento = str(inv.get("id") or "")
            nome = str(inv.get("name") or inv.get("serial_number") or "Inversor")
            desde = inv.get("down_since")
            hora = "—"
            if isinstance(desde, str) and len(desde) >= 16:
                try:
                    hora = datetime.fromisoformat(desde.replace("Z", "+00:00")).strftime("%H:%M")
                except ValueError:
                    hora = "—"
            eventos.append(
                Evento(
                    tipo="parada",
                    plant_link_id=link.id,
                    # `down_since` entra na chave: o mesmo inversor parando OUTRA vez,
                    # depois de voltar, é evento novo e avisa de novo.
                    chave=f"parada:{link.id}:{equipamento}:{desde or ''}",
                    parametros=[link.nome, nome, hora],
                    evento_em=desde,
                )
            )
    eventos.extend(await _coletar_parada_micro(db, rel))
    return eventos


async def _coletar_parada_micro(db: Session, rel: Relatorio) -> list[Evento]:
    """Micro usina parada, pelos alertas do MICRO do meuWatt (`GET /micro/alerts`).

    A usina daqui aponta para uma micro usina por `mw_micro_plant_id` — usinas que vêm dos
    portais dos fabricantes (Solis, Canadian) e que o monitoramento do meuWatt não conhece.
    Quem decide "parou" é o verificador do meuWatt (de dia, persistindo 20 min, fecha só com
    leitura boa); daqui se lê o que ele confirmou e se entrega pelo mesmo tipo "parada" —
    mesmo template, mesmas pessoas que marcaram o aviso para a usina.

    **A exceção à regra do motor, e por quê:** tudo o mais é lido com o token de um cliente
    (`_leitor`), e este não pode ser: o MICRO não é escopado por usina no meuWatt — só
    administrador o lê —, então nenhum token de cliente o enxerga. Lê-se com a conta da
    EMPRESA dona da usina (a plataforma não tem token), uma chamada por empresa por volta.
    Empresa sem conexão ou conta sem acesso vira aviso no relatório e silêncio no WhatsApp
    — nunca "parou" sem saber.
    """
    links = [l for l in _usinas_com_interesse(db, "parada").values() if l.mw_micro_plant_id]
    if not links:
        return []
    alertas_da_usina, falhas = await integracoes.micro_alertas_das_usinas(db, links)
    for falha in falhas:
        rel.avisos.append(f"MICRO: alertas de micro usina indisponíveis ({falha}).")

    eventos: list[Evento] = []
    for link in links:
        for alerta in alertas_da_usina.get(link.id, []):
            episodio = alerta.get("key") or alerta.get("id")
            if episodio is None:
                continue
            estacao = str(alerta.get("station_name") or "Estação")
            motivo = str(alerta.get("kind_label") or "parada").lower()
            eventos.append(
                Evento(
                    tipo="parada",
                    plant_link_id=link.id,
                    # A chave do EPISÓDIO no meuWatt é estável: a mesma parada nunca avisa
                    # duas vezes, e uma parada nova da mesma estação, depois de resolvida,
                    # tem outra chave e avisa de novo.
                    chave=f"parada:{episodio}",
                    parametros=[link.nome, f"{estacao} ({motivo})", hora_brt(alerta.get("started_at"))],
                    evento_em=alerta.get("started_at"),
                )
            )
    return eventos


def chave_da_chegada(plant_link_id: int, dia: date) -> str:
    """Uma mensagem de chegada por usina por dia, venha do motor ou do bot (`assistente_aviso_cliente`): duas OS na
    mesma visita, ou o gestor avisando antes do play no app, não mandam duas."""
    return f"os_iniciada:{plant_link_id}:{dia.isoformat()}"


def _avisados_da_chegada(db: Session, dia: date) -> list[int]:
    """As usinas cuja chegada de hoje saiu a alguém (a do bot também): o fim do serviço vai a quem soube do começo —
    a mensagem de chegada promete "avisaremos quando o serviço terminar"."""
    return [int(c.split(":")[1]) for c in db.scalars(
        select(NotificacaoEnviada.chave).where(NotificacaoEnviada.chave.like(f"os_iniciada:%:{dia.isoformat()}"),
                                               NotificacaoEnviada.status != "falhou")).all()]


def _destinos(db: Session, evento: Evento) -> list[catalogo.Destino]:
    """Quem recebe: quem marcou o tipo. O fim do serviço vai também a quem marcou a chegada e a quem recebeu a chegada
    de hoje (inclusive a mandada pelo bot), porque ela promete o aviso do fim."""
    lista = catalogo.destinos(db, evento.tipo, evento.plant_link_id)
    if evento.tipo == "os_finalizada":
        from app.models.contato import ContatoUsina
        lista += catalogo.destinos(db, "os_iniciada", evento.plant_link_id)
        for n in db.scalars(select(NotificacaoEnviada).where(
                NotificacaoEnviada.chave == chave_da_chegada(evento.plant_link_id, hoje_na_usina()),
                NotificacaoEnviada.status != "falhou")).all():
            if n.user_id and (u := db.get(User, n.user_id)) and catalogo.apto(u):
                lista.append(catalogo.Destino("cliente", u.id, u.nome, u.telefone or ""))
            elif n.contato_id and (c := db.get(ContatoUsina, n.contato_id)) and c.ativo and c.apto:
                lista.append(catalogo.Destino("contato", c.id, c.nome, c.telefone))
    vistos: set[tuple[str, int]] = set()
    return [d for d in lista if (d.especie, d.id) not in vistos and not vistos.add((d.especie, d.id))]


def _hhmm(t: datetime) -> str:
    return t.astimezone(BRT).strftime("%H:%M")


def servico_da_os(o: dict) -> str:
    """O que a equipe foi fazer, em uma linha (a Meta recusa parâmetro com quebra de linha): o objetivo da OS."""
    texto = " ".join(str(o.get("objetivo") or "").split())
    return (texto[:147] + "…" if len(texto) > 150 else texto) or f"manutenção (OS {o.get('id')})"


async def _coletar_manutencao(db: Session, rel: Relatorio, tipo: str) -> list[Evento]:
    """A equipe CHEGOU hoje (`os_iniciada`) ou fechou a OS hoje (`os_finalizada`).

    A chegada é o primeiro play do dia (START/RESUME) no cronômetro da OS, no app do meuPlano: o modelo diz "nossa
    equipe chegou à usina às HH:MM", e a data agendada não prova que alguém chegou (o gatilho antigo). O fim é o
    `closed_at`, o que o meuPlano preenche quando o técnico fecha a OS.
    """
    from app.services.trava_de_horario import instante

    hoje = hoje_na_usina()
    eventos: list[Evento] = []
    for link in _usinas_com_interesse(db, tipo if tipo == "os_iniciada" else (tipo, "os_iniciada")).values():
        if not link.mp_usina_id:
            continue
        dono = _leitor(db, link.id, Produto.MEUPLANO)
        if dono is None:
            rel.avisos.append(f"{link.nome}: ninguém com token do meuPlano para ler.")
            continue
        try:
            cliente = vinculos.cliente_meuplano(db, dono)
            ordens = await cliente.ordens_servico(link.mp_usina_id)
        except Exception as exc:  # noqa: BLE001
            rel.avisos.append(f"{link.nome}: ordens de serviço indisponíveis ({exc}).")
            continue

        for o in ordens:
            if not isinstance(o, dict):
                continue
            os_id = o.get("id")
            if tipo == "os_iniciada":
                if o.get("status") != "EM_EXECUCAO":
                    continue
                try:
                    logs = (await cliente.cronometro_da_ordem(os_id)).get("logs") or []
                except Exception as exc:  # noqa: BLE001
                    rel.avisos.append(f"{link.nome}: cronômetro da OS {os_id} indisponível ({exc}).")
                    continue
                plays = sorted(t for g in logs if g.get("kind") in ("START", "RESUME")
                               and (t := instante(g.get("at"))) and t.astimezone(BRT).date() == hoje)
                if not plays:
                    continue
                eventos.append(
                    Evento(
                        tipo=tipo,
                        plant_link_id=link.id,
                        chave=chave_da_chegada(link.id, hoje),
                        parametros=[link.nome, _hhmm(plays[0]), servico_da_os(o)],
                        evento_em=plays[0],
                    )
                )
            else:
                fechada = instante(o.get("closed_at"))
                if fechada is None or fechada.astimezone(BRT).date() != hoje:
                    continue
                eventos.append(
                    Evento(
                        tipo=tipo,
                        plant_link_id=link.id,
                        chave=f"os_finalizada:{os_id}",
                        parametros=[link.nome, _hhmm(fechada), servico_da_os(o)],
                        evento_em=fechada,
                    )
                )
    return eventos


async def _coletar_energia(db: Session, rel: Relatorio, tipo: str) -> list[Evento]:
    """Resumo de energia de um período FECHADO.

    Período fechado, e não o corrente, por honestidade: "a usina gerou 1.284 kWh hoje"
    enviado às duas da tarde é um número que vai mudar, e o cliente guarda o primeiro.
    O dia só vira aviso quando acabou; a semana, na segunda; o mês, no dia 1º.
    """
    hoje = hoje_na_usina()
    if tipo == "energia_dia":
        inicio = fim = hoje - timedelta(days=1)
        rotulo = _data(inicio)
    elif tipo == "energia_semana":
        if hoje.weekday() != 0:  # só na segunda-feira
            return []
        fim = hoje - timedelta(days=1)
        inicio = fim - timedelta(days=6)
        rotulo = _data(fim)
    else:  # energia_mes
        if hoje.day != 1:
            return []
        fim = hoje - timedelta(days=1)
        inicio = fim.replace(day=1)
        rotulo = _mes_por_extenso(inicio)

    eventos: list[Evento] = []
    for link in _usinas_com_interesse(db, tipo).values():
        if not link.mw_plant_slug:
            continue
        dono = _leitor(db, link.id, Produto.MEUWATT)
        if dono is None:
            rel.avisos.append(f"{link.nome}: ninguém com token do meuWatt para ler.")
            continue
        try:
            cliente = vinculos.cliente_meuwatt(db, dono)
            relatorio = await cliente.geracao_periodo(link.mw_plant_slug, inicio, fim)
        except Exception as exc:  # noqa: BLE001
            rel.avisos.append(f"{link.nome}: geração indisponível ({exc}).")
            continue

        total = relatorio.get("total_generation_kwh") if isinstance(relatorio, dict) else None
        if not isinstance(total, (int, float)):
            # Sem número não há aviso. Mandar "0 kWh" quando não se sabe é o erro que a
            # REGRA 0 reserva para ausência: o dono leria "não gerou".
            rel.avisos.append(f"{link.nome}: sem total de geração no período.")
            continue

        eventos.append(
            Evento(
                tipo=tipo,
                plant_link_id=link.id,
                chave=f"{tipo}:{link.id}:{fim.isoformat()}",
                parametros=[rotulo, link.nome, _numero(float(total))],
                evento_em=datetime.now(UTC),               # o resumo de um período FECHADO: o aviso é a emissão
            )
        )
    return eventos


COLETORES = {
    "parada": _coletar_parada,
    "os_iniciada": lambda db, rel: _coletar_manutencao(db, rel, "os_iniciada"),
    "os_finalizada": lambda db, rel: _coletar_manutencao(db, rel, "os_finalizada"),
    "energia_dia": lambda db, rel: _coletar_energia(db, rel, "energia_dia"),
    "energia_semana": lambda db, rel: _coletar_energia(db, rel, "energia_semana"),
    "energia_mes": lambda db, rel: _coletar_energia(db, rel, "energia_mes"),
}


# ── envio ───────────────────────────────────────────────────────────────────


async def disparar(
    db: Session, *, tipos: list[str] | None = None, simular: bool = False,
    imediatas: frozenset[str] = frozenset(),
) -> Relatorio:
    """Coleta, decide quem recebe e envia. Idempotente por construção.

    `simular=True` percorre tudo e não manda nada — é o que a rota de diagnóstico usa
    para provar o caminho inteiro sem acordar cliente às duas da manhã.
    """
    rel = Relatorio(imediatas=imediatas)
    escolhidos = tipos or list(TEMPLATE_POR_TIPO)

    for tipo in escolhidos:
        if tipo not in COLETORES:
            rel.avisos.append(f"Tipo sem coletor: {tipo}.")
            continue
        try:
            eventos = await COLETORES[tipo](db, rel)
        except Exception as exc:  # noqa: BLE001 — um tipo quebrado não derruba os outros
            log.exception("coletor %s falhou", tipo)
            rel.avisos.append(f"Coletor {tipo} falhou: {exc}")
            continue

        rel.eventos += len(eventos)
        for evento in eventos:
            await _entregar(db, evento, rel, simular=simular)

    return rel


async def _entregar(db: Session, evento: Evento, rel: Relatorio, *, simular: bool) -> None:
    usina = db.get(PlantLink, evento.plant_link_id)
    nome_usina = usina.nome if usina else str(evento.plant_link_id)
    template = TEMPLATE_POR_TIPO[evento.tipo]

    for destino in _destinos(db, evento):
        ja = (
            catalogo.ja_enviada(db, destino.id, evento.chave)
            if destino.especie == "cliente"
            else catalogo.ja_enviada_para_contato(db, destino.id, evento.chave)
        )
        if ja:
            rel.repetidas += 1
            rel.linhas.append(
                Linha(evento.tipo, evento.chave, destino.id, destino.nome, nome_usina,
                      "repetida", "já avisado antes")
            )
            continue

        if m := trava_de_horario.barrada(evento.evento_em, f"motor:{evento.tipo}", destino.nome):
            rel.linhas.append(Linha(evento.tipo, evento.chave, destino.id, destino.nome, nome_usina, "barrada", m))
            continue

        if simular:
            rel.simuladas += 1
            rel.linhas.append(
                Linha(evento.tipo, evento.chave, destino.id, destino.nome, nome_usina,
                      "simulada", f"{template}({' | '.join(evento.parametros)})")
            )
            continue

        # A linha nasce ANTES do envio, como no gateway: se o processo morrer no meio, o
        # que fica é uma tentativa registrada — e não um envio invisível.
        linha = NotificacaoEnviada(
            user_id=destino.id if destino.especie == "cliente" else None,
            contato_id=destino.id if destino.especie == "contato" else None,
            tipo=evento.tipo,
            chave=evento.chave,
            plant_link_id=evento.plant_link_id,
            canal="whatsapp",
            destino=destino.telefone,
            status="pendente",
        )
        db.add(linha)
        db.commit()

        try:
            r = await gateway.enviar_template(
                telefone=destino.telefone,
                template=template,
                parametros=parametros_para(template, destino.nome, evento.parametros),
                origem=f"motor:{evento.tipo}",
                evento_em=evento.evento_em,
            )
            ok = bool(r.get("ok"))
            linha.wamid = r.get("wamid")
            linha.status = "enviada" if ok else "falhou"
            linha.erro = None if ok else str(r.get("erro") or "recusado pela Meta")
        except Exception as exc:  # noqa: BLE001 — gateway fora não derruba a volta inteira
            ok = False
            linha.status = "falhou"
            linha.erro = str(exc)[:500]

        linha.status_em = datetime.now(UTC)
        db.commit()

        if ok:
            rel.enviadas += 1
        else:
            rel.falhas += 1
        rel.linhas.append(
            Linha(evento.tipo, evento.chave, destino.id, destino.nome, nome_usina,
                  linha.status, linha.erro)
        )


def registrar_status(db: Session, wamid: str, status: str, erro: str | None = None) -> bool:
    """A Meta disse o que aconteceu com a mensagem. Devolve se alguma linha foi atualizada.

    O status só ANDA para frente (`pendente → enviada → entregue → lida`): as entregas da
    Meta chegam fora de ordem, e sem essa trava um aviso de "entregue" atrasado apagaria o
    "lida" que já tinha chegado — o log diria menos do que sabe.
    """
    ordem = {"pendente": 0, "enviada": 1, "entregue": 2, "lida": 3}
    linha = db.scalar(select(NotificacaoEnviada).where(NotificacaoEnviada.wamid == wamid))
    if linha is None:
        return False
    if status == "falhou":
        linha.status = "falhou"
        linha.erro = erro
    elif ordem.get(status, -1) > ordem.get(linha.status, -1):
        linha.status = status
    else:
        return False
    linha.status_em = datetime.now(UTC)
    db.commit()
    return True
