/**
 * adm-gs › Origem da IA: qual ponte Claude (de qual conta) atende os sistemas.
 *
 * Ver é a área `ia`; trocar pede `ia.trocar` e gerir pede `ia.gerir` (linhas explícitas: o administrador não as tem
 * por perfil). Toda frase de estado vem pronta da API (`/api/painel/ia`); a tela só desenha. A saúde é a que o
 * bot-filtro contou: verde e vermelho só com notícia de até 45 s; sem ela, cinza.
 */

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'

import { Aviso, Carregando, Cartao, Erro, Modal, Pagina, Seletor, Selo, Vazio, type Tom } from '@/components/base'
import { api, mensagemDeErro } from '@/lib/api'

type Perfil = {
  id: number
  nome: string
  endereco: string
  descricao: string | null
  arquivado: boolean
  ativo: boolean
  saude: 'verde' | 'vermelho' | 'cinza'
  saude_frase: string
}

type Troca = {
  versao: number
  quando: string
  quem: string
  origem: string
  de: string | null
  para: string | null
  motivo: string | null
  avisos: string[]
}

type Estado = {
  versao: number
  ativo_id: number | null
  topo: string
  aplicada: string | null
  perfis: Perfil[]
  config: {
    fallback_ligado: boolean
    perfil_reserva_id: number | null
    vermelho_por_s: number
    trava_min: number
    frase: string
    avisados_frase: string
  }
  consumidores: {
    id: number
    nome: string
    prefixo: string
    revogado: boolean
    ultima_leitura: string
    versao_lida: number | null
    ultima_noticia: string
    versao_aplicada: number | null
  }[]
  trocas: Troca[]
  eventos: { quando: string; perfil: string | null; de: string | null; para: string; erro: string | null }[]
  pode_trocar: boolean
  pode_gerir: boolean
  sem_trocar_frase: string
}

const TOM: Record<Perfil['saude'], Tom> = { verde: 'ok', vermelho: 'parado', cinza: 'sem-dados' }
const ROTULO: Record<Perfil['saude'], string> = { verde: 'no ar', vermelho: 'fora do ar', cinza: 'sem notícia' }

export function OrigemDaIa() {
  const qc = useQueryClient()
  const { data, isLoading, error } = useQuery({
    queryKey: ['ia-origem'],
    queryFn: async () => (await api.get<Estado>('/ia')).data,
    refetchInterval: 10_000,
  })
  const [para, setPara] = useState('')
  const [motivo, setMotivo] = useState('')
  const [confirmar, setConfirmar] = useState(false)
  const [novoPerfil, setNovoPerfil] = useState(false)
  const [chaveNova, setChaveNova] = useState<string | null>(null)
  const [erro, setErro] = useState('')
  const recarregar = () => qc.invalidateQueries({ queryKey: ['ia-origem'] })

  const assumir = useMutation({
    mutationFn: async () =>
      (await api.post('/ia/escolhas', { para_perfil_id: Number(para), versao_vista: data?.versao ?? 0, motivo }))
        .data,
    onSuccess: () => {
      setConfirmar(false)
      setPara('')
      setMotivo('')
      setErro('')
      recarregar()
    },
    onError: (e) => {
      setConfirmar(false)
      setErro(mensagemDeErro(e))
    },
  })
  const config = useMutation({
    mutationFn: async (corpo: Record<string, unknown>) => (await api.put('/ia/config', corpo)).data,
    onSuccess: recarregar,
    onError: (e) => setErro(mensagemDeErro(e)),
  })
  const consumidor = useMutation({
    mutationFn: async (nome: string) => (await api.post('/ia/consumidores', { nome })).data,
    onSuccess: (r) => {
      setChaveNova(r.chave)
      recarregar()
    },
    onError: (e) => setErro(mensagemDeErro(e)),
  })
  const revogar = useMutation({
    mutationFn: async (id: number) => (await api.post(`/ia/consumidores/${id}/revogar`, { motivo: '' })).data,
    onSuccess: recarregar,
    onError: (e) => setErro(mensagemDeErro(e)),
  })

  if (isLoading) return <Carregando />
  if (error || !data)
    return (
      <Pagina titulo="Origem da IA">
        <Erro>{mensagemDeErro(error)}</Erro>
      </Pagina>
    )

  const vivos = data.perfis.filter((p) => !p.arquivado)
  const alvo = vivos.find((p) => String(p.id) === para)

  return (
    <Pagina
      titulo="Origem da IA"
      apoio="Qual ponte Claude atende o bot, o meuPlano e o TermoVision. O GS só guarda a escolha: nenhum token Claude nem chave de ponte mora aqui."
    >
      {erro ? <Erro className="mb-4">{erro}</Erro> : null}
      <Cartao className="mb-4">
        <div className="p-5 space-y-1">
          <p className="text-forte font-semibold break-words">{data.topo}</p>
          {data.aplicada ? <p className="text-sm text-rotulo break-words">{data.aplicada}</p> : null}
        </div>
      </Cartao>

      <Cartao
        titulo="Pontes"
        className="mb-4"
        acao={
          data.pode_gerir ? (
            <button className="btn-fantasma" onClick={() => setNovoPerfil(true)}>
              Novo perfil
            </button>
          ) : null
        }
      >
        {data.perfis.length === 0 ? (
          <Vazio titulo="Nenhum perfil" descricao="Cadastre as pontes (nome e endereço visto pelo bot-filtro)." />
        ) : (
          <ul className="divide-y divide-borda">
            {data.perfis.map((p) => (
              <li key={p.id} className="px-5 py-3 flex flex-wrap items-center gap-3">
                <div className="min-w-0">
                  <p className="text-forte font-semibold break-words">
                    {p.nome} {p.ativo ? <span className="text-ambar text-xs">· ATIVA</span> : null}
                    {p.arquivado ? <span className="text-fraco text-xs"> · arquivado</span> : null}
                  </p>
                  <p className="text-xs text-fraco mono break-all">{p.endereco}</p>
                </div>
                <div className="ml-auto text-right">
                  <Selo tom={TOM[p.saude]}>{ROTULO[p.saude]}</Selo>
                  <p className="text-xs text-rotulo mt-1 break-words">{p.saude_frase}</p>
                </div>
              </li>
            ))}
          </ul>
        )}
      </Cartao>

      <Cartao titulo="Assumir" className="mb-4">
        <div className="p-5 grid gap-3 sm:grid-cols-[1fr_1fr_auto] items-end">
          <Seletor
            rotulo="Passar a gastar a conta de"
            value={para}
            onChange={(e) => setPara(e.target.value)}
            disabled={!data.pode_trocar}
          >
            <option value="">—</option>
            {vivos
              .filter((p) => p.id !== data.ativo_id)
              .map((p) => (
                <option key={p.id} value={p.id}>
                  {p.nome}
                </option>
              ))}
          </Seletor>
          <div>
            <label className="rotulo-campo" htmlFor="ia-motivo">
              Motivo (opcional)
            </label>
            <input
              id="ia-motivo"
              className="campo"
              value={motivo}
              maxLength={500}
              onChange={(e) => setMotivo(e.target.value)}
              disabled={!data.pode_trocar}
            />
          </div>
          <button className="btn-primario" disabled={!data.pode_trocar || !alvo} onClick={() => setConfirmar(true)}>
            Trocar
          </button>
        </div>
        {!data.pode_trocar ? <p className="px-5 pb-4 text-xs text-fraco">{data.sem_trocar_frase}</p> : null}
      </Cartao>

      <Cartao titulo="Fallback" className="mb-4">
        <div className="p-5 space-y-3">
          <p className="text-sm text-corpo break-words">{data.config.frase}</p>
          <p className="text-xs text-rotulo break-words">{data.config.avisados_frase}</p>
          {data.pode_gerir ? (
            <div className="grid gap-3 sm:grid-cols-2 items-end">
              <Seletor
                rotulo="Reserva"
                value={data.config.perfil_reserva_id ?? ''}
                onChange={(e) =>
                  config.mutate({ perfil_reserva_id: e.target.value ? Number(e.target.value) : null })
                }
              >
                <option value="">—</option>
                {vivos.map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.nome}
                  </option>
                ))}
              </Seletor>
              <Seletor
                rotulo="Fallback automático"
                value={data.config.fallback_ligado ? 'sim' : 'nao'}
                onChange={(e) => config.mutate({ fallback_ligado: e.target.value === 'sim' })}
              >
                <option value="nao">Desligado</option>
                <option value="sim">Ligado</option>
              </Seletor>
            </div>
          ) : null}
        </div>
      </Cartao>

      <Cartao
        titulo="Consumidores"
        className="mb-4"
        acao={
          data.pode_gerir ? (
            <button
              className="btn-fantasma"
              onClick={() => {
                const nome = window.prompt('Nome do consumidor (ex.: bot-filtro-srvclaude)')
                if (nome) consumidor.mutate(nome)
              }}
            >
              Criar
            </button>
          ) : null
        }
      >
        {data.consumidores.length === 0 ? (
          <Vazio titulo="Nenhum consumidor" descricao="Sem consumidor, ninguém lê a escolha." />
        ) : (
          <ul className="divide-y divide-borda">
            {data.consumidores.map((c) => (
              <li key={c.id} className="px-5 py-3 flex flex-wrap items-center gap-3 text-sm">
                <div className="min-w-0">
                  <p className="text-forte font-semibold break-words">
                    {c.nome} <span className="mono text-xs text-fraco">{c.prefixo}…</span>
                    {c.revogado ? <span className="text-parado text-xs"> · revogado</span> : null}
                  </p>
                  <p className="text-xs text-rotulo break-words">
                    Última leitura {c.ultima_leitura} (versão {c.versao_lida ?? '—'}) · última notícia{' '}
                    {c.ultima_noticia} · aplicada {c.versao_aplicada ?? '—'}
                  </p>
                </div>
                {data.pode_gerir && !c.revogado ? (
                  <button
                    className="btn-fantasma ml-auto"
                    onClick={() => window.confirm(`Revogar a chave de ${c.nome}?`) && revogar.mutate(c.id)}
                  >
                    Revogar
                  </button>
                ) : null}
              </li>
            ))}
          </ul>
        )}
      </Cartao>

      <Cartao titulo="Histórico das trocas" className="mb-4">
        {data.trocas.length === 0 ? (
          <Vazio titulo="Nenhuma troca" />
        ) : (
          <ul className="divide-y divide-borda">
            {data.trocas.map((t) => (
              <li key={t.versao} className="px-5 py-3 text-sm">
                <p className="text-forte break-words">
                  v{t.versao} · {t.quando} · {t.de ?? '—'} → {t.para ?? '—'} · {t.quem}
                </p>
                {t.motivo ? <p className="text-xs text-rotulo break-words">Motivo: {t.motivo}</p> : null}
                {t.avisos.map((a, i) => (
                  <p key={i} className="text-xs text-fraco break-words">
                    {a}
                  </p>
                ))}
              </li>
            ))}
          </ul>
        )}
      </Cartao>

      <Cartao titulo="Saúde: mudanças de estado">
        {data.eventos.length === 0 ? (
          <Vazio titulo="Nenhuma notícia do bot-filtro ainda" />
        ) : (
          <ul className="divide-y divide-borda">
            {data.eventos.map((v, i) => (
              <li key={i} className="px-5 py-2 text-xs text-corpo break-words">
                {v.quando} · {v.perfil ?? '—'}: {v.de ?? '—'} → {v.para}
                {v.erro ? ` (${v.erro})` : ''}
              </li>
            ))}
          </ul>
        )}
      </Cartao>

      {confirmar && alvo ? (
        <Modal titulo="Confirmar a troca" aoFechar={() => setConfirmar(false)}>
          <p className="text-forte">
            A partir de agora a IA gasta a conta de <strong>{alvo.nome}</strong>. Confirma?
          </p>
          {alvo.saude === 'vermelho' ? (
            <div className="mt-3">
              <Aviso>A ponte de {alvo.nome} está VERMELHA agora.</Aviso>
            </div>
          ) : null}
          <div className="mt-5 flex gap-2 justify-end">
            <button className="btn-secundario" onClick={() => setConfirmar(false)}>
              Cancelar
            </button>
            <button className="btn-primario" disabled={assumir.isPending} onClick={() => assumir.mutate()}>
              Confirmo
            </button>
          </div>
        </Modal>
      ) : null}

      {novoPerfil ? (
        <NovoPerfil
          aoFechar={() => setNovoPerfil(false)}
          aoCriar={() => {
            setNovoPerfil(false)
            recarregar()
          }}
        />
      ) : null}

      {chaveNova ? (
        <Modal titulo="Chave do consumidor" aoFechar={() => setChaveNova(null)}>
          <Aviso>A chave aparece só agora. Guarde no cofre (gestaosolar-ia-origem-bot-filtro); o GS guarda só o hash.</Aviso>
          <p className="mono text-xs text-forte break-all mt-3 select-all">{chaveNova}</p>
        </Modal>
      ) : null}
    </Pagina>
  )
}

function NovoPerfil({ aoFechar, aoCriar }: { aoFechar: () => void; aoCriar: () => void }) {
  const [nome, setNome] = useState('')
  const [endereco, setEndereco] = useState('')
  const [erro, setErro] = useState('')
  const criar = useMutation({
    mutationFn: async () => (await api.post('/ia/perfis', { nome, endereco })).data,
    onSuccess: aoCriar,
    onError: (e) => setErro(mensagemDeErro(e)),
  })
  return (
    <Modal titulo="Novo perfil" aoFechar={aoFechar}>
      <div className="space-y-3">
        {erro ? <Erro>{erro}</Erro> : null}
        <div>
          <label className="rotulo-campo" htmlFor="ia-nome">
            Nome
          </label>
          <input id="ia-nome" className="campo" value={nome} onChange={(e) => setNome(e.target.value)} />
        </div>
        <div>
          <label className="rotulo-campo" htmlFor="ia-endereco">
            Endereço da ponte (visto pelo bot-filtro)
          </label>
          <input
            id="ia-endereco"
            className="campo"
            placeholder="http://10.200.20.34:18091"
            value={endereco}
            onChange={(e) => setEndereco(e.target.value)}
          />
        </div>
        <div className="flex justify-end">
          <button className="btn-primario" disabled={!nome || !endereco || criar.isPending} onClick={() => criar.mutate()}>
            Criar
          </button>
        </div>
      </div>
    </Modal>
  )
}
