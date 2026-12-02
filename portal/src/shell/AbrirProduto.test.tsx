/**
 * O botão que abre um sistema pelo GS (o helper, o meuWatt…). O que este teste guarda:
 *
 * 1. **A aba abre NO clique**, antes da resposta do GS: aberta depois, o bloqueador de pop-up pode barrá-la e o clique
 *    "não faz nada" (02/12/2026, os cliques no helper que geraram o passe e nenhuma aba).
 * 2. **Com o endereço, a aba perde o `opener` antes de ir ao sistema** (o `noopener` de sempre).
 * 3. **Com a recusa do GS, a aba fecha** e o motivo aparece ao lado do botão.
 */

import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'

const post = vi.fn()
vi.mock('@/lib/api', () => ({
  api: {
    get: async () => ({ data: [{ produto: 'helper', nome: 'helper', url: 'http://helper.gestao.solar/' }] }),
    post: (...a: unknown[]) => post(...a),
  },
  mensagemDeErro: (e: unknown) => (e as Error).message,
}))

import { AbrirProduto } from './AbrirProduto'

function aba() {
  return { opener: {} as unknown, location: { replace: vi.fn() }, close: vi.fn() }
}

async function clicar() {
  render(
    <QueryClientProvider client={new QueryClient()}>
      <AbrirProduto />
    </QueryClientProvider>,
  )
  fireEvent.click(await screen.findByTitle('Abrir o helper já conectado'))
}

afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
  post.mockReset()
})

describe('AbrirProduto', () => {
  it('abre a aba no clique e só depois a manda ao sistema, sem o opener', async () => {
    const nova = aba()
    let responder: (v: unknown) => void = () => {}
    post.mockReturnValue(new Promise((r) => { responder = r }))
    const abrir = vi.spyOn(window, 'open').mockReturnValue(nova as unknown as Window)
    await clicar()
    expect(abrir).toHaveBeenCalledWith('', '_blank')        // antes de o GS responder
    expect(nova.location.replace).not.toHaveBeenCalled()
    responder({ data: { url: 'http://helper.gestao.solar/#assercao=x' } })
    await waitFor(() => expect(nova.location.replace).toHaveBeenCalledWith('http://helper.gestao.solar/#assercao=x'))
    expect(nova.opener).toBeNull()
    expect(abrir).toHaveBeenCalledTimes(1)
  })

  it('com a recusa do GS, fecha a aba e diz o motivo', async () => {
    const nova = aba()
    post.mockRejectedValue(new Error('O helper não está liberado para você.'))
    vi.spyOn(window, 'open').mockReturnValue(nova as unknown as Window)
    await clicar()
    await waitFor(() => expect(nova.close).toHaveBeenCalled())
    expect(await screen.findByText('O helper não está liberado para você.')).toBeTruthy()
    expect(nova.location.replace).not.toHaveBeenCalled()
  })
})
