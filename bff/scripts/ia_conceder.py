"""Bootstrap da Origem da IA: concede `ia.trocar`/`ia.gerir`, cadastra perfis e grava a escolha INICIAL.

Rodado uma vez, de dentro de `bff/`, com o banco do cofre (nunca com `.env`):

    cofre com ".env Gestao Solar/Gestao-Solar/bff/.env" env PYTHONPATH=. venv/bin/python scripts/ia_conceder.py \\
        renan.marquezini ia.trocar,ia.gerir --avisar \\
        --perfil "Renan=http://127.0.0.1:18090" --perfil "Gabriel=http://10.200.20.34:18091" \\
        --escolha-inicial Gabriel

* `<apelido> <chaves>`: concede (ou, com `--tirar`, tira) as permissões listadas (`ia.trocar`, `ia.gerir`).
* `--avisar`: põe a conta na lista de quem recebe o aviso de troca pelo Telegram do GS (nova linha de config).
* `--perfil NOME=ENDERECO` (repetível): cria o perfil se não existir com esse nome (não mexe no que existe).
* `--escolha-inicial NOME`: grava a 1ª escolha SÓ se ainda não há nenhuma, com o motivo "estado herdado do arquivo
  /var/lib/llm-origem" (o estado real de antes do GS: hoje `gabriel`). Não avisa ninguém: nada mudou de verdade.

Nenhum apelido nem endereço mora no código: tudo vem dos argumentos.
"""

from __future__ import annotations

import sys

from sqlalchemy import func, select

from app.core.db import SessionLocal
from app.models.ia_origem import IaPerfil
from app.models.user import User
from app.services import ia_origem as svc

MOTIVO_HERDADO = "estado herdado do arquivo /var/lib/llm-origem"


def _opcoes(nome: str) -> list[str]:
    valores, args = [], sys.argv[1:]
    for i, a in enumerate(args):
        if a == nome and i + 1 < len(args):
            valores.append(args[i + 1])
    return valores


def main() -> int:
    posicionais, pular = [], False
    for a in sys.argv[1:]:
        if pular:
            pular = False
            continue
        if a in ("--perfil", "--escolha-inicial"):
            pular = True
            continue
        if not a.startswith("--"):
            posicionais.append(a)
    if len(posicionais) != 2:
        print(__doc__)
        return 2
    apelido, chaves = posicionais[0].strip().lower(), [c.strip() for c in posicionais[1].split(",") if c.strip()]
    desconhecidas = [c for c in chaves if c not in svc.PERMISSOES]
    if desconhecidas:
        print(f"Permissão desconhecida: {', '.join(desconhecidas)} (use {', '.join(svc.PERMISSOES)})")
        return 2
    db = SessionLocal()
    try:
        alvo = db.scalar(select(User).where(User.apelido == apelido))
        if alvo is None:
            print(f"Nenhuma conta com o apelido {apelido!r}.")
            return 1
        for chave in chaves:
            mudou = svc.definir_permissao(db, alvo, chave, "--tirar" not in sys.argv, por=None,
                                          onde="scripts/ia_conceder.py")
            print(f"{chave}: {'mudou' if mudou else 'já estava assim'}")
        if "--avisar" in sys.argv:
            ids = list(svc.config_vigente(db).avisar_user_ids or [])
            if alvo.id not in ids:
                svc.gravar_config(db, None, {"avisar_user_ids": [*ids, alvo.id]})
                db.commit()
            print(f"{alvo.nome} recebe o aviso de troca.")
        for item in _opcoes("--perfil"):
            nome, _, endereco = item.partition("=")
            if db.scalar(select(IaPerfil.id).where(func.lower(IaPerfil.nome) == nome.strip().lower())):
                print(f"perfil {nome.strip()}: já existe (não mexi)")
                continue
            try:
                svc.criar_perfil(db, nome, endereco, None, None)
                db.commit()
                print(f"perfil {nome.strip()}: criado")
            except svc.Recusa as r:
                db.rollback()
                print(f"perfil {nome.strip()}: recusado ({r.frase})")
                return 1
        inicial = _opcoes("--escolha-inicial")
        if inicial:
            if svc.escolha_ativa(db) is not None:
                print("escolha inicial: já há escolha gravada (não mexi)")
            else:
                p = db.scalar(select(IaPerfil).where(func.lower(IaPerfil.nome) == inicial[0].strip().lower()))
                if p is None:
                    print(f"escolha inicial: perfil {inicial[0]!r} não existe")
                    return 1
                e = svc.trocar(db, p, por=None, origem="script", motivo=MOTIVO_HERDADO, versao_vista=0)
                db.commit()
                print(f"escolha inicial: {p.nome} (versão {e.id})")
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(main())
