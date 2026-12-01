"""A ficha de um dispositivo para a equipe da O&M (guarda-chuva, fase 6, 30/11/2026): tudo o que os sistemas deixaram no
GS sobre UMA posição do índice, junto com a identidade que o próprio GS guarda (o número, o tipo, o pai, se está
presente, a mesma posição em cada sistema).

- `GET /api/empresa/usinas/{usina_id}/dispositivos/{gd}/ficha`: o gerente da O&M da usina.
- `GET /api/tecnico/usinas/{usina_id}/dispositivos/{gd}/ficha`: o técnico da mesma empresa.

Quem pode: toda conta da empresa de O&M da usina (o gerente e o técnico; a decisão do dono, 30/11/2026). A usina tem de
estar no escopo da empresa (senão 404, a mesma frase da tela Equipamentos) e o dispositivo tem de ser dela e ter
nascido (com `NASCIMENTOS` ligado, o cadastrado no GS que o sistema ainda não criou dá o mesmo 404, como na tela
Equipamentos: a regra é `dispositivos.so_nascidos`). O cliente
(o dono da usina) e o bot NÃO leem ficha: por isso ela pode dizer se há serviço em andamento na usina.

Desligado (`FICHAS_LER` falso), responde 404 como rota que não existe. É uma leitura de tela comum: não entra no
Registro de acessos. O que vem e de onde está em `services/fichas.do_dispositivo`.
"""
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.db import get_db
from app.core.security import gestor_empresa_atual, tecnico_atual
from app.models.plant import DeviceLink, PlantLink
from app.models.user import User
from app.services import dispositivos, fichas
from app.services import empresas as svc

router = APIRouter(prefix="/api/empresa", tags=["empresa · O&M"])
router_tecnico = APIRouter(prefix="/api/tecnico", tags=["técnico"])


def _ficha(db: Session, usuario: User, usina_id: int, gd: int) -> dict:
    if not get_settings().fichas_ler:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Não encontrado")
    usina = db.scalar(svc.no_escopo(select(PlantLink).where(PlantLink.id == usina_id), PlantLink.empresa_id, usuario))
    if usina is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Usina não encontrada nesta empresa")
    linha = db.scalar(select(DeviceLink).where(DeviceLink.id == gd, DeviceLink.plant_link_id == usina.id,
                                               *dispositivos.so_nascidos()))
    if linha is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Equipamento não encontrado nesta usina")
    return fichas.do_dispositivo(db, usina, linha)


@router.get("/usinas/{usina_id}/dispositivos/{gd}/ficha", response_model=None)
def ficha_do_dispositivo(usina_id: int, gd: int, db: Session = Depends(get_db),
                         gerente: User = Depends(gestor_empresa_atual)) -> dict:
    """A identidade do dispositivo, as fichas vivas de cada sistema, as fichas da usina e quem ainda não mandou."""
    return _ficha(db, gerente, usina_id, gd)


@router_tecnico.get("/usinas/{usina_id}/dispositivos/{gd}/ficha", response_model=None)
def ficha_para_o_tecnico(usina_id: int, gd: int, db: Session = Depends(get_db),
                         tecnico: User = Depends(tecnico_atual)) -> dict:
    """A mesma ficha, para o técnico da empresa de O&M da usina."""
    return _ficha(db, tecnico, usina_id, gd)
