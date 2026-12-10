"""SÓ LEITURA: as usinas do meuWatt e do meuPlano que não estão no GS, e as que esperam confirmação.

Pedido do Renan (10/12/2026, Central de notificações): a mensagem do "Status das usinas" cobre as usinas do GS; esta
lista mostra o que fica de fora dela. Para cada empresa de O&M ativa, lê os dois produtos com a conta DA EMPRESA (a
mesma leitura da conferência diária, `services/conferencia._de_la`) e compara com `gs_plant_links`:

* usina de lá sem vínculo no GS: nome, sistema, referência e a parecida do GS, se houver (`dados_da_usina.parecidas`);
* a fila "A confirmar" (`gs_usinas_a_confirmar` sem decisão), de todos os sistemas, o TermoVision inclusive.

O TermoVision não tem como ser LISTADO daqui: o GS só fala com ele em nome de uma pessoa (a asserção dela), e o mapa
que lá existe chega ao GS quando alguém o envia ("Enviar ao GS" → `POST /api/v1/interno/usinas`). O script diz isso e
lista os mapas do TermoVision que já estão no GS (com `tv_codigo`) e os que esperam confirmação.

NÃO GRAVA NADA: não confirma usina, não põe na fila, não mexe no kWp. A sessão termina em rollback.

Rodar na srvclaude (as variáveis vêm do cofre; não há `.env`):

    cd bff && cofre com ".env Gestao Solar/Gestao-Solar/bff/.env" env PYTHONPATH=. venv/bin/python \\
        scripts/usinas_fora_do_gs.py
"""

from __future__ import annotations

import asyncio

from sqlalchemy import select

from app.core.db import SessionLocal
from app.models.empresa import Empresa
from app.models.plant import PlantLink, UsinaAConfirmar
from app.services import conferencia, dados_da_usina

NOME_DO_SISTEMA = {"meuwatt": "meuWatt", "meuplano": "meuPlano", "termovision": "TermoVision"}


def _parecida(db, empresa_id: int, d: dict) -> str:
    achadas = dados_da_usina.parecidas(db, empresa_id, d.get("nome") or "", d.get("latitude"), d.get("longitude"))
    if not achadas:
        return "—"
    a = achadas[0]
    km = f", {a['distancia_km']} km" if a.get("distancia_km") is not None else ""
    return f"{a['nome']} (GS #{a['gs']}{', inativa' if not a['ativo'] else ''}{km})"


async def main() -> None:
    with SessionLocal() as db:
        try:
            ligadas = {("meuwatt", s) for (s,) in db.execute(select(PlantLink.mw_plant_slug)) if s} | {
                ("meuplano", str(i)) for (i,) in db.execute(select(PlantLink.mp_usina_id)) if i}
            for emp in db.scalars(select(Empresa).where(Empresa.ativa).order_by(Empresa.nome)).all():
                print(f"\n{'=' * 70}\n{emp.nome} (empresa #{emp.id})\n{'=' * 70}")
                de_la, _ = await conferencia._de_la(db, emp.id)     # só lê (a conta da empresa nos dois produtos)
                if not de_la:
                    print("  (nenhuma leitura: a empresa não tem conta conectada, ou os produtos não responderam)")
                fila = {(p.sistema, p.referencia): p for p in db.scalars(
                    select(UsinaAConfirmar).where(UsinaAConfirmar.empresa_id == emp.id)).all()}
                fora = [(s, r, d) for s, r, d in de_la if (s, r) not in ligadas]
                print(f"\n  Fora do GS ({len(fora)}):")
                for s, r, d in sorted(fora, key=lambda x: (x[0], x[2].get("nome") or "")):
                    p = fila.get((s, r))
                    situacao = ("na fila A confirmar" if p is not None and p.decisao is None
                                else f"descartada pelo gerente" if p is not None and p.decisao == "descartada"
                                else "ainda não está na fila (entra na próxima conferência diária)")
                    print(f"    · {d.get('nome')} — {NOME_DO_SISTEMA[s]} ref {r} — parecida: {_parecida(db, emp.id, d)}"
                          f" — {situacao}")
                pendentes = [p for p in fila.values() if p.decisao is None]
                print(f"\n  Esperando confirmação em oem-gs › Usinas ({len(pendentes)}):")
                for p in sorted(pendentes, key=lambda x: x.em):
                    nomes = ", ".join(x.get("nome", "?") for x in (p.parecidas or [])) or "—"
                    print(f"    · {(p.dados or {}).get('nome')} — {NOME_DO_SISTEMA.get(p.sistema, p.sistema)} "
                          f"ref {p.referencia} — desde {p.em:%d/%m/%Y} — parecidas: {nomes}")
                tv = db.scalars(select(PlantLink).where(PlantLink.empresa_id == emp.id,
                                                        PlantLink.tv_codigo.is_not(None))).all()
                print(f"\n  TermoVision: {len(tv)} mapa(s) já no GS "
                      f"({', '.join(f'{u.nome}{'' if u.ativo else ' [fora do aplicativo]'}' for u in tv) or '—'}). "
                      "Os mapas que não foram enviados ao GS não são listáveis daqui.")
        finally:
            db.rollback()


if __name__ == "__main__":
    asyncio.run(main())
