"""A foto do ZELADOR AUTÔNOMO, sem conversa (pedido do Renan, 07/12/2026: "quando eles mandarem foto roçando a usina,
que o bot NÃO negue, não faça perguntas, só fala: Foto salva … POUCA interação. Aí o bot se vira, se tiver OS de roçagem
aberta ele coloca a foto, senão tiver ele abre … ISSO SÓ FUNCIONA para zelador autônomo").

O zelador é técnico da O&M com UMA usina concedida (Jaime/Pirapozinho, David/Ouro Fino, Marcos/Tietê). A foto vai ao
meuPlano com o token DELE (`foto_do_zelador`), e lá a regra decide: acha a OS de roçagem aberta dele ou abre uma; uma
automação de lá fecha a OS com 7 dias e registra a roçada. Sem IA e sem Sim. Se o meuPlano disser que a pessoa não é
zelador daquela usina (403/404), a foto segue o caminho de sempre.
"""

import logging

import httpx
from sqlalchemy import select

from app.clients import whatsapp
from app.models.plant import PlantLink
from app.models.user import Perfil, UserPlantAccess
from app.services import assistente_fotos as fotos

log = logging.getLogger(__name__)


def usina_do_zelador(db, user) -> int | None:
    """A usina do meuPlano do zelador: técnico com UMA usina concedida, ligada ao meuPlano e com o bot do meuPlano."""
    if user.perfil is not Perfil.TECNICO or "bot_meuplano" not in user.bot_ativo:
        return None
    ids = db.scalars(select(PlantLink.mp_usina_id).join(UserPlantAccess, UserPlantAccess.plant_link_id == PlantLink.id)
                     .where(UserPlantAccess.user_id == user.id, PlantLink.ativo)).all()
    return ids[0] if len(ids) == 1 and ids[0] else None


async def salvar(db, user, telefone: str) -> str | None:
    """A resposta curta, ou None quando não é foto de zelador (segue o caminho de sempre)."""
    from app.services.vinculos import SemConexao, cliente_meuplano
    usina = usina_do_zelador(db, user)
    lista = fotos.recebidas(telefone)
    if usina is None or not lista:
        return None
    try:
        mp = cliente_meuplano(db, user.id, so_proprio=True)
    except SemConexao:
        return None
    db.commit()                                           # solta a conexão enquanto o meuPlano responde
    salvas = falhas = 0
    for i, f in enumerate(lista, 1):
        try:
            conteudo, tipo = await whatsapp.baixar_midia(f["id"])
            tipo = tipo or ("video/mp4" if f.get("video") else "image/jpeg")
            await mp.foto_do_zelador(usina, f"zelador-{i}.{tipo.split('/')[-1].split(';')[0]}", conteudo, tipo,
                                     f["legenda"])
        except httpx.HTTPStatusError as e:
            if e.response.status_code in (403, 404) and not salvas:
                return None                               # não é zelador lá (ou a rota não existe): caminho de sempre
            log.warning("zelador: o meuPlano deu %s", e.response.status_code)
            falhas += 1
            continue
        except (whatsapp.GatewayIndisponivel, httpx.HTTPError) as e:
            log.warning("zelador: %s", type(e).__name__)
            falhas += 1
            continue
        salvas += 1
        fotos._tirar(telefone, f["id"])
    if not salvas:
        return "⚠️ Não consegui salvar agora. Mande a foto de novo daqui a pouco."
    feito = "📷 Foto salva." if salvas == 1 else f"📷 {salvas} fotos salvas."
    return feito + (f" {falhas} não salvou: mande de novo." if falhas else "")
