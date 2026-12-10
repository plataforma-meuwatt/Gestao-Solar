"""O cenário dos testes da Central de notificações: duas empresas, as contas de cada uma e as usinas.

Nada aqui fala com rede: o meuWatt, o gateway do WhatsApp e o Expo são substituídos nos testes (`Gateway`, `MeuWatt`).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from app.models.empresa import Empresa
from app.models.plant import PlantLink
from app.models.user import Perfil, User


@dataclass
class Cenario:
    empresa: Empresa
    outra: Empresa
    gerente: User
    kewyn: User
    tecnico: User
    gerente_outra: User
    usinas: list[PlantLink]
    usina_outra: PlantLink


def montar(db) -> Cenario:
    emp, outra = Empresa(nome="Splendor O&M"), Empresa(nome="Outra O&M")
    db.add_all([emp, outra])
    db.flush()
    gerente = User(apelido="renan.marquezini", nome="Renan", perfil=Perfil.GESTOR_EMPRESA, empresa_id=emp.id,
                   senha_hash="x", telefone="+5517997377626")
    kewyn = User(apelido="kewyn", nome="Kewyn", perfil=Perfil.GESTOR_EMPRESA, empresa_id=emp.id, senha_hash="x",
                 telefone="+5516999990001")
    tecnico = User(apelido="thiago", nome="Thiago", perfil=Perfil.TECNICO, empresa_id=emp.id, senha_hash="x",
                   telefone="+5516999990002")
    gerente_outra = User(apelido="fulano", nome="Fulano", perfil=Perfil.GESTOR_EMPRESA, empresa_id=outra.id,
                         senha_hash="x", telefone="+5516999990003")
    db.add_all([gerente, kewyn, tecnico, gerente_outra])
    usinas = [PlantLink(nome="Pirapozinho", mw_plant_slug="pirapozinho", empresa_id=emp.id, ativo=True),
              PlantLink(nome="Tietê", mw_plant_slug="tiete", empresa_id=emp.id, ativo=True),
              PlantLink(nome="Ouro Fino", mw_plant_slug="ouro-fino", empresa_id=emp.id, ativo=True),
              PlantLink(nome="Ibitinga", mp_usina_id=77, empresa_id=emp.id, ativo=True)]
    usina_outra = PlantLink(nome="Vizinha", mw_plant_slug="vizinha", empresa_id=outra.id, ativo=True)
    db.add_all([*usinas, usina_outra])
    db.commit()
    return Cenario(emp, outra, gerente, kewyn, tecnico, gerente_outra, usinas, usina_outra)


def cfg(c: Cenario, **mudar) -> dict:
    from app.services.central import config

    base = config.rascunho()
    base["destinatarios"] = [{"user_id": c.kewyn.id, "canais": ["whatsapp", "push"]}]
    base.update(mudar)
    return base


def z(dt: datetime) -> str:
    return dt.astimezone(UTC).isoformat().replace("+00:00", "Z")


def monitoramento(agora: datetime, *, potencias=(50_000.0, 48_000.0), data_at: datetime | None = None,
                  janela: bool = True, **inv_extra) -> dict:
    data_at = agora - timedelta(minutes=2) if data_at is None else data_at
    invs = [{"name": f"Inv {i + 1}", "status": "normal", "active_power": p, "timestamp": z(data_at),
             "ignored": False, "down": False, **inv_extra} for i, p in enumerate(potencias)]
    return {"data_at": z(data_at), "in_solar_window": janela, "plant_sleeping": not janela, "inverters": invs,
            "relays": [{"relay_db_id": 1, "name": "Relé Skid 1", "model": "sel751", "comm": True,
                        "timestamp": z(data_at)}], "read_evidence": "ok"}


def leituras(agora: datetime, comm: str = "ok", desde: datetime | None = None, ignorado: bool = False) -> dict:
    ultima = desde or agora - timedelta(minutes=1)
    return {"relays": [{"relay_id": 1, "name": "Relé Skid 1", "last_read_at": z(ultima),
                        "readings": [{"key": "comm", "status": comm, "last_valid_at": z(ultima),
                                      **({"mark": {"ignored": True}} if ignorado else {})}]}]}


@dataclass
class MeuWatt:
    """O cliente do meuWatt da empresa: `mon[slug]` e `leit[slug]` (um valor ou uma exceção)."""
    mon: dict = field(default_factory=dict)
    leit: dict = field(default_factory=dict)
    chamadas: list = field(default_factory=list)

    async def monitoramento_atual(self, slug):
        self.chamadas.append(("mon", slug))
        v = self.mon.get(slug)
        if isinstance(v, Exception):
            raise v
        return v

    async def leituras(self, slug):
        self.chamadas.append(("leit", slug))
        v = self.leit.get(slug)
        if isinstance(v, Exception):
            raise v
        return v or {"relays": []}


@dataclass
class Gateway:
    """O gateway do WhatsApp de mentira, COM a idempotência dele: a mesma chave não vai à Meta duas vezes."""
    falhas: int = 0
    erro: Exception | None = None
    recusa: str | None = None
    enviados: list = field(default_factory=list)
    chaves: dict = field(default_factory=dict)
    chamadas: int = 0

    async def enviar_conteudo(self, **k):
        self.chamadas += 1
        chave = k.get("idempotencia")
        if chave and chave in self.chaves:
            return self.chaves[chave]
        if self.falhas > 0:
            self.falhas -= 1
            raise self.erro or ConnectionError("gateway fora")
        if self.recusa:
            return {"ok": False, "status": "falhou", "erro": self.recusa}
        r = {"ok": True, "wamid": f"wamid.{len(self.enviados) + 1}", "status": "enviada"}
        self.enviados.append(k)
        if chave:
            self.chaves[chave] = r
        return r

    async def enviar_template(self, **k):
        k["_modelo"] = True
        return await self.enviar_conteudo(**k)
