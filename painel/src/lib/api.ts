/**
 * Cliente HTTP do painel.
 *
 * O 401 desloga; o 403 **não** — ele significa "esta conta não abre esta área", e derrubar
 * a sessão faria o atendente ser expulso ao esbarrar numa tela de administrador, o que
 * pareceria bug em vez de permissão.
 */

import axios from 'axios'

declare global {
  interface Window {
    /** Endereço da API, escrito em `/config.js` quando o contêiner sobe. */
    __GS_API__?: string
  }
}

/**
 * Onde está a API.
 *
 * Vazio significa mesma origem — o caso do desenvolvimento, em que o Vite faz proxy de
 * `/api` para o BFF local. Em produção o painel e a API são serviços separados, em
 * domínios separados, e o valor vem de `/config.js` (gerado a partir de `API_URL`).
 *
 * A resolução acontece aqui, uma vez, e não em cada chamada: `baseURL` é fixado na criação
 * do cliente, então um `config.js` que chegasse tarde não teria efeito — é por isso que
 * ele é carregado de forma síncrona no `index.html`, antes deste módulo.
 */
const base = (window.__GS_API__ ?? '').replace(/\/$/, '')

/** Onde está a API. Exposta porque a rota de troca de papel não vive sob nenhum portão. */
export const baseDaApi = () => base

export const api = axios.create({ baseURL: `${base}/api/painel`, timeout: 30000 })

/**
 * O outro portão: as rotas do gerente da empresa de O&M.
 *
 * Dois clientes e não um com o prefixo variável, porque o prefixo NÃO é detalhe de
 * chamada — ele é o portão, e o token de um não vale no outro. Com um cliente só, uma
 * tela de plataforma chamaria `/api/empresa/*` sem nada quebrar em desenvolvimento (onde
 * a mesma pessoa tem as duas sessões) e tomaria 403 na casa do cliente.
 */
export const apiEmpresa = axios.create({ baseURL: `${base}/api/empresa`, timeout: 30000 })

/** O terceiro portão: o técnico, e só o WhatsApp dele. Mesmo motivo do cliente acima. */
export const apiTecnico = axios.create({ baseURL: `${base}/api/tecnico`, timeout: 30000 })

let token: string | null = null
let aoPerder: (() => void) | null = null

/**
 * O cookie de entrada do gestao.solar (01/12/2026, o dono: "se eu estiver logado no gestão solar, quando eu entrar em
 * qualquer produto é para entrar automaticamente"): toda sessão deste portão deixa no servidor o cookie que a página
 * `gestao.solar/entrar/<produto>` usa para entrar sozinha. Uma vez por token; sem rede, fica para a próxima abertura.
 */
let lembrado: string | null = null
function lembrarNoGS(valor: string) {
  if (lembrado === valor) return
  lembrado = valor
  fetch(`${base}/api/sessao/lembrar`, {
    method: 'POST',
    credentials: 'include',
    headers: { Authorization: `Bearer ${valor}` },
  }).catch(() => {
    lembrado = null
  })
}

export function definirToken(valor: string | null) {
  token = valor
  if (valor) lembrarNoGS(valor)
}

export function aoPerderSessao(cb: () => void) {
  aoPerder = cb
}

/** O mesmo tratamento para todo cliente: manda o token, e 401 derruba a sessão. */
export function aplicarInterceptores(cliente: typeof api) {
  cliente.interceptors.request.use((config) => {
    if (token) config.headers.Authorization = `Bearer ${token}`
    return config
  })

  cliente.interceptors.response.use(
    (r) => r,
    (erro) => {
      // só o 401 do token ATUAL derruba a sessão: a requisição que saiu com o de antes de uma troca de senha (ou de
      // papel) e volta depois não pode deslogar quem já tem o token novo
      const usado = String(erro?.config?.headers?.Authorization ?? '')
      if (erro?.response?.status === 401 && (!usado || usado === `Bearer ${token}`)) aoPerder?.()
      return Promise.reject(erro)
    },
  )
}

aplicarInterceptores(api)
aplicarInterceptores(apiEmpresa)
aplicarInterceptores(apiTecnico)

/** Mensagem pronta para a tela. O BFF sempre responde `detail`. */
export function mensagemDeErro(erro: unknown): string {
  if (axios.isAxiosError(erro)) {
    const detail = (erro.response?.data as { detail?: unknown } | undefined)?.detail
    if (typeof detail === 'string') return detail
    // Erro de validação do FastAPI vem como lista de campos.
    if (Array.isArray(detail) && detail.length) {
      const primeiro = detail[0] as { msg?: string; loc?: string[] }
      const campo = primeiro.loc?.slice(-1)[0]
      return campo ? `${campo}: ${primeiro.msg}` : String(primeiro.msg)
    }
    if (erro.code === 'ECONNABORTED') return 'A operação demorou demais. Tente de novo.'
    if (!erro.response) return 'Sem conexão com o servidor.'
    return `Erro ${erro.response.status}.`
  }
  if (erro instanceof Error && erro.message) return erro.message
  return 'Não foi possível completar a operação.'
}
