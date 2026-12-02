"""Confere, num Chromium sem tela, o padrão de entrada pelo GS em cada sistema (docs/CONTRATO_PASSE.md, "Entrar sem
tela de login"). O Renan, 02/12/2026: "essa correção de login do helper deve ser padrão para todos produtos".

A. Pelo botão do GS (`<entrada>#assercao=<passe>`): a tela de entrar do sistema não é desenhada enquanto o passe é
   trocado; aparece "Entrando com o Gestão Solar…"; recusado, volta a tela de entrar com o motivo. O pedido que leva o
   passe é interceptado no navegador (3 s e 401, o motivo em `detail`, `error` e `message`): nunca chega ao
   servidor.
B. Abrindo o sistema direto, sem sessão (a ida silenciosa, §2b): vai a gestao.solar/entrar/<sistema>?silencioso=1 sem
   desenhar a tela de entrar antes, e só a mostra na volta com #gs=sem_sessao (este navegador não tem sessão no GS).
C. Com `--prazo`: a troca que não responde (35 s) não prende a tela; em até 30 s a tela de entrar volta.

"Tela de entrar" = um campo de senha visível ou um botão que começa com "Entrar". Uso, de dentro de bff/ (o Chromium
é o do venv): `python scripts/conferir_entrada_sem_login.py [--prazo] [sistema ...]`. Sai com 1 se algum reprovar."""

import asyncio
import re
import sys
import time
from urllib.parse import urlsplit

from playwright.async_api import async_playwright

sys.path.insert(0, ".")
from app.core.config import get_settings  # noqa: E402
from app.services.login_externo import entradas  # noqa: E402

PASSE = "eyJhbGciOiJSUzI1NiJ9.eyJwcm92YSI6MX0.cHJvdmEtZGUtZW50cmFkYQ"
MOTIVO = "prova de entrada"
GS = {"gestao.solar", "app.gestao.solar", "oem.gestao.solar", "adm.gestao.solar"}
VIGIA = r"""
(() => {
  const vis = (e) => e.getClientRects().length && getComputedStyle(e).visibility !== 'hidden';
  let antes = '';
  (function q() {
    const login = [...document.querySelectorAll('input[type=password]')].some(vis)
      || [...document.querySelectorAll('button,a,[role=button]')].some(b => vis(b) && /^entrar\b/i.test((b.innerText || '').trim()));
    const entrando = /entrando (com o|pelo) gest[aã]o solar/i.test(document.body ? document.body.innerText : '');
    const agora = (login ? 'L' : '-') + (entrando ? 'E' : '-');
    if (agora !== antes) { antes = agora; if (window.__estado) window.__estado(location.href, login, entrando); }
    requestAnimationFrame(q);
  })();
})();
"""


async def _pagina(nav, eventos, t0):
    ctx = await nav.new_context(viewport={"width": 1280, "height": 760})
    pg = await ctx.new_page()
    await pg.expose_binding("__estado", lambda _src, url, login, entrando:
                            eventos.append((time.monotonic() - t0, url, login, entrando)))
    await pg.add_init_script(VIGIA)
    return ctx, pg


async def pelo_botao(nav, entrada: str, espera: float = 3.0, olhar: float = 3.0) -> tuple[bool, str]:
    """A (e C, com uma espera maior que o prazo)."""
    eventos, troca, t0 = [], {}, time.monotonic()
    ctx, pg = await _pagina(nav, eventos, t0)

    async def rota(route):
        r = route.request
        if PASSE not in r.url and PASSE not in (r.post_data or ""):
            return await route.continue_()
        troca.setdefault("pedido", time.monotonic() - t0)
        troca["url"] = r.url.split("?")[0]
        await asyncio.sleep(espera)
        troca["resposta"] = time.monotonic() - t0
        try:
            await route.fulfill(status=401, content_type="application/json", body=f'{{"ok":false,"detail":"{MOTIVO}","error":"{MOTIVO}","message":"{MOTIVO}"}}')
        except Exception:                                  # noqa: BLE001 — a página desistiu antes (o prazo dela)
            pass

    await pg.route("**/*", rota)
    await pg.goto(entrada + "#assercao=" + PASSE, wait_until="commit")
    await asyncio.sleep(min(espera, 30.0) + olhar)
    texto = await pg.evaluate("document.body ? document.body.innerText : ''")
    await ctx.close()
    if "pedido" not in troca:
        return False, "não trocou o passe (nenhum pedido levou o #assercao=)"
    fim = troca.get("resposta", time.monotonic() - t0)
    if espera > 30:                                        # C: a troca não respondeu; o login tem de voltar sozinho
        voltou = [t for t, _u, login, _e in eventos if login and t > troca["pedido"]]
        if not voltou:
            return False, "a troca que não responde PRENDE a tela (nenhuma tela de entrar em 30 s)"
        return True, f"a tela de entrar voltou {voltou[0] - troca['pedido']:.0f} s depois da troca sem resposta"
    antes = [e for e in eventos if e[0] < fim]
    if any(login for _t, _u, login, _e in antes):
        return False, f"desenhou a tela de entrar durante a troca ({troca['url']})"
    aviso = any(e for _t, _u, _l, e in antes)
    motivo = MOTIVO in texto and any(login for t, _u, login, _e in eventos if t >= fim)
    nota = ("" if aviso else "; sem o aviso \"Entrando com o Gestão Solar…\"") + \
           ("" if motivo else "; a recusa não mostrou a tela de entrar com o motivo")
    return aviso and motivo, f"sem tela de entrar durante a troca ({troca['url']}){nota}"


async def direto(nav, entrada: str) -> tuple[bool, str]:
    """B: a ida silenciosa ao GS, sem desenhar a tela de entrar antes."""
    eventos, navegou, t0 = [], [], time.monotonic()
    ctx, pg = await _pagina(nav, eventos, t0)
    pg.on("framenavigated", lambda f: f == pg.main_frame and navegou.append((time.monotonic() - t0, f.url)))
    await pg.goto(entrada, wait_until="commit")
    for _ in range(30):                                    # até 15 s pela volta com #gs=sem_sessao
        if "gs=sem_sessao" in pg.url:
            break
        await asyncio.sleep(0.5)
    await asyncio.sleep(2)
    await ctx.close()
    no_gs = [t for t, u in navegou if urlsplit(u).hostname in GS]
    if not no_gs:
        return False, "não vai ao GS sozinho (sem a ida silenciosa do §2b): mostra a tela de entrar"
    flash = [t for t, u, login, _e in eventos if login and t < no_gs[0] and urlsplit(u).hostname not in GS]
    if flash:
        return False, "desenhou a tela de entrar antes de ir ao GS"
    return True, "vai ao GS sem desenhar a tela de entrar antes"


async def main() -> int:
    prazo = "--prazo" in sys.argv
    pedidos = [a for a in sys.argv[1:] if not a.startswith("--")]
    sistemas = {**entradas(), "helper": f"{get_settings().helper_web_url.rstrip('/')}/"}
    reprovou = False
    async with async_playwright() as p:
        nav = await p.chromium.launch()
        for nome, entrada in sistemas.items():
            if pedidos and nome not in pedidos:
                continue
            provas = [("A pelo botão", pelo_botao(nav, entrada)), ("B direto", direto(nav, entrada))]
            if prazo:
                provas.append(("C prazo", pelo_botao(nav, entrada, espera=35.0, olhar=0.0)))
            for rotulo, prova in provas:
                try:
                    ok, texto = await prova
                except Exception as e:                     # noqa: BLE001
                    ok, texto = False, f"não abriu: {re.sub(r'\s+', ' ', str(e))[:160]}"
                reprovou |= not ok
                print(f"{'OK ' if ok else 'NÃO'} {nome:<11} {rotulo:<12} {texto}")
        await nav.close()
    return 1 if reprovou else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
