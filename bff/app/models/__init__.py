"""Modelos do BFF.

Só existe aqui o que NÃO existe nos upstreams: a identidade do usuário no Gestão Solar, o
vínculo entre a usina do meuWatt e a do meuPlano, e as assinaturas/mensalidades. Geração,
equipamentos, cronograma e OS não são replicados — vêm por API, sempre.
"""

from app.models.acesso_painel import AcessoPainel
from app.models.automacao import Automacao, AutomacaoDisparo, MemoriaBot
from app.models.billing import Invoice, Subscription
from app.models.central import (CentralAuditoria, CentralCanal, CentralCanalHistorico, CentralEnvio, CentralGatilho, CentralPermissao,
                                CentralTelegram, CentralTentativa, CentralVersao)
from app.models.contato import ContatoPreferencia, ContatoUsina
from app.models.acesso import AcessoGS
from app.models.conversa_whatsapp import ConversaWhatsapp, RegistroBot
from app.models.empresa import Empresa, MembroDaEmpresa, Proprietaria
from app.models.caixa_pessoal import LigacaoDaCaixa
from app.models.ensino_wiki import EnsinoWiki
from app.models.fluxo_paradas import FluxoParadas
from app.models.ia_origem import (IaAuditoria, IaConfig, IaConsumidor, IaEscolha, IaPerfil, IaPermissao, IaSaude,
                                  IaSaudeEvento)
from app.models.integracao import EstadoTeste, Integracao, Produto
from app.models.mcp import TokenMcp
from app.models.notificacao import NotificacaoEnviada, NotificacaoPreferencia
from app.models.pessoa import Pessoa
from app.models.permissao import AvisoEnviado, Dispositivo, Permissao
from app.models.plant import (DeviceCard, DeviceCardRev, DeviceCardSync, DeviceLink, HistoricoDaUsina, Nascimento,
                              PlantLink, UsinaAConfirmar)
from app.models.sessao import RedefinicaoDeSenha, SessaoGS
from app.models.processamento_tv import ProcessamentoTV
from app.models.usina_oculta import UsinaOculta
from app.models.user import (
    Perfil,
    SenhaProvisoria,
    User,
    UserPlantAccess,
    VinculoProduto,
)

__all__ = [
    "IaAuditoria",
    "IaConfig",
    "IaConsumidor",
    "IaEscolha",
    "IaPerfil",
    "IaPermissao",
    "IaSaude",
    "IaSaudeEvento",
    "AcessoGS",
    "Automacao",
    "AutomacaoDisparo",
    "CentralAuditoria",
    "CentralCanal",
    "CentralCanalHistorico",
    "CentralTelegram",
    "CentralEnvio",
    "CentralGatilho",
    "CentralPermissao",
    "CentralTentativa",
    "CentralVersao",
    "MemoriaBot",
    "ProcessamentoTV",
    "Empresa",
    "MembroDaEmpresa",
    "RegistroBot",
    "EnsinoWiki",
    "FluxoParadas",
    "LigacaoDaCaixa",
    "Pessoa",
    "User",
    "Perfil",
    "UserPlantAccess",
    "VinculoProduto",
    "SenhaProvisoria",
    "PlantLink",
    "DeviceCard",
    "DeviceCardRev",
    "DeviceCardSync",
    "DeviceLink",
    "Nascimento",
    "SessaoGS",
    "RedefinicaoDeSenha",
    "Proprietaria",
    "HistoricoDaUsina",
    "UsinaAConfirmar",
    "UsinaOculta",
    "TokenMcp",
    "Permissao",
    "AcessoPainel",
    "ContatoUsina",
    "ContatoPreferencia",
    "Dispositivo",
    "AvisoEnviado",
    "Subscription",
    "Invoice",
    "Integracao",
    "Produto",
    "EstadoTeste",
]
