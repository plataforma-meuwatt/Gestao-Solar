/**
 * Central de notificações — os gatilhos por horário da empresa (o primeiro: "Status das usinas", às 08:00, 12:00,
 * 15:00 e 17:00). Plano: docs/planos/2026-12-10-central-de-notificacoes.md.
 *
 * Ver é de todo gerente; editar só de quem o administrador da plataforma deixou (adm-gs › Empresas › a pessoa). Toda
 * mudança pede o motivo e vira uma versão nova (nunca se reescreve uma); o histórico de cada envio diz o que saiu, por
 * qual canal, com que atraso e por que não saiu. Os canais são dado do servidor: o desligado aparece com o motivo.
 * Escolha de canal, pessoa, dia e usina é lista pesquisável, nunca fileira de botões.
 */

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useMemo, useState } from 'react'
import { Link } from 'react-router-dom'

import { Aviso, Cartao, Erro, Modal, Pagina, Selo, Vazio } from '@/components/base'
import {
  arquivarGatilho,
  auditoriaDaCentral,
  criarGatilho,
  desligarTelegram,
  enviosDoGatilho,
  estadoDaCentral,
  linkDoTelegram,
  previaDoGatilho,
  reenviarEnvio,
  salvarGatilho,
  testarGatilho,
  versoesDoGatilho,
  type ConfigDaCentral,
  type EstadoDaCentral,
  type GatilhoDaCentral,
  type MudancaDaCentral,
} from '@/features/api'
import { mensagemDeErro } from '@/lib/api'

const CHAVE = ['empresa', 'central']
const FUSO = 'America/Sao_Paulo'

const diaHora = (iso: string | null) =>
  iso
    ? new Date(iso).toLocaleString('pt-BR', {
        day: '2-digit',
        month: '2-digit',
        hour: '2-digit',
        minute: '2-digit',
        timeZone: FUSO,
      })
    : '—'

/* ------------------------------------------------------------ lista pesquisável de várias opções */

type Opcao = { valor: string; rotulo: string; nota?: string; desligada?: boolean }

/** Lista suspensa pesquisável com marcação múltipla (a regra da casa: nada de fileira de botõezinhos). */
function MultiPesquisavel({
  rotulo,
  opcoes,
  marcados,
  aoMudar,
  vazio = 'Nenhuma escolhida',
}: {
  rotulo: string
  opcoes: Opcao[]
  marcados: string[]
  aoMudar: (v: string[]) => void
  vazio?: string
}) {
  const [aberto, setAberto] = useState(false)
  const [busca, setBusca] = useState('')
  const visiveis = opcoes.filter((o) => o.rotulo.toLowerCase().includes(busca.trim().toLowerCase()))
  const resumo = opcoes.filter((o) => marcados.includes(o.valor)).map((o) => o.rotulo)
  return (
    <div className="relative">
      <span className="rotulo-campo">{rotulo}</span>
      <button type="button" className="campo text-left" onClick={() => setAberto((v) => !v)} aria-expanded={aberto}>
        {resumo.length ? resumo.join(', ') : <span className="text-fraco">{vazio}</span>}
      </button>
      {aberto ? (
        <div className="absolute z-20 mt-1 w-full rounded-campo border border-borda bg-[#090E26] p-2 shadow-lg">
          <input
            className="campo mb-2"
            placeholder="Pesquisar…"
            value={busca}
            onChange={(e) => setBusca(e.target.value)}
            autoFocus
          />
          <ul className="max-h-60 overflow-y-auto">
            {visiveis.map((o) => (
              <li key={o.valor}>
                <label
                  className={`flex items-start gap-2 px-2 py-1.5 text-sm ${o.desligada ? 'text-fraco' : 'text-forte'}`}
                >
                  <input
                    type="checkbox"
                    disabled={o.desligada && !marcados.includes(o.valor)}
                    checked={marcados.includes(o.valor)}
                    onChange={(e) =>
                      aoMudar(e.target.checked ? [...marcados, o.valor] : marcados.filter((x) => x !== o.valor))
                    }
                  />
                  <span>
                    {o.rotulo}
                    {o.nota ? <span className="block text-xs text-fraco">{o.nota}</span> : null}
                  </span>
                </label>
              </li>
            ))}
            {!visiveis.length ? <li className="px-2 py-1.5 text-sm text-fraco">Nada com esse nome.</li> : null}
          </ul>
          <button type="button" className="btn-fantasma mt-2" onClick={() => setAberto(false)}>
            Fechar
          </button>
        </div>
      ) : null}
    </div>
  )
}

/* ------------------------------------------------------------------------------------ a página */

export function CentralDaEmpresa() {
  const q = useQuery({ queryKey: CHAVE, queryFn: estadoDaCentral, refetchInterval: 60_000 })
  const [editando, setEditando] = useState<GatilhoDaCentral | 'novo' | null>(null)
  const [historico, setHistorico] = useState<GatilhoDaCentral | null>(null)
  const [testando, setTestando] = useState<GatilhoDaCentral | null>(null)

  if (q.isLoading)
    return (
      <Pagina titulo="Central de notificações">
        <div role="status" className="grid animate-pulse">
          <span className="sr-only">Carregando…</span>
          {[0, 1, 2].map((i) => (
            <div key={i} className={`grid gap-2 py-4 ${i ? 'border-t border-borda' : ''}`}>
              <div className="h-4 w-2/5 rounded bg-superficie-alta" />
              <div className="h-3 w-3/5 rounded bg-superficie-alta" />
            </div>
          ))}
        </div>
      </Pagina>
    )
  if (q.error || !q.data)
    return (
      <Pagina titulo="Central de notificações">
        <Erro>{mensagemDeErro(q.error)}</Erro>
      </Pagina>
    )
  const d = q.data
  return (
    <Pagina
      titulo="Central de notificações"
      apoio="Mensagens por horário com o status das usinas. Toda mudança pede o motivo e vira uma versão nova."
      acao={
        d.pode_editar ? (
          <button className="btn-primario" onClick={() => setEditando('novo')}>
            Novo gatilho
          </button>
        ) : null
      }
    >
      <div className="space-y-4">
        {d.motor.sem_tabelas ? <Erro>{d.motor.sem_tabelas}</Erro> : null}
        {!d.motor.ligado ? <Aviso>A volta da Central está desligada neste servidor: nada sai por horário.</Aviso> : null}
        {d.usinas_a_confirmar_aviso ? (
          <p className="text-xs text-rotulo">
            {d.usinas_a_confirmar_aviso}{' '}
            <Link className="underline" to={d.usinas_a_confirmar_link}>
              Ver a fila de confirmação
            </Link>
          </p>
        ) : null}
        {!d.pode_editar ? (
          <p className="text-xs text-fraco">
            Você vê a Central; editar é concedido pelo administrador da plataforma.
          </p>
        ) : null}

        <Cartao titulo="Gatilhos">
          {d.gatilhos.length ? (
            d.gatilhos.map((g, i) => (
              <div key={g.id} className={`px-5 py-4 ${i ? 'border-t border-borda' : ''}`}>
                <div className="flex flex-wrap items-start gap-3">
                  <div className="min-w-0">
                    <p className="text-forte font-semibold">
                      {g.config?.nome ?? '—'} <span className="text-xs text-fraco font-normal">versão {g.versao}</span>
                    </p>
                    <p className="text-sm text-rotulo">{g.quando}</p>
                    <p className="text-xs text-fraco mt-1">
                      Próximo: {diaHora(g.proxima_em)} · última volta: {diaHora(g.ultima_volta_em)}
                    </p>
                    <ul className="text-xs text-rotulo mt-1.5">
                      {g.destinatarios_rotulo.map((x) => (
                        <li key={x.user_id}>
                          {x.nome}:{' '}
                          {x.canais
                            .map((c) => (c.desligado ? `${c.nome} (desligado: não sai)` : c.nome))
                            .join(', ')}
                        </li>
                      ))}
                      {!g.destinatarios_rotulo.length ? <li>Sem destinatários.</li> : null}
                    </ul>
                    {g.ultimo_erro ? <Erro className="mt-2">{g.ultimo_erro}</Erro> : null}
                  </div>
                  <div className="ml-auto flex flex-wrap items-center gap-2">
                    {g.arquivado_em ? (
                      <Selo tom="sem-dados">Arquivado</Selo>
                    ) : (
                      <Selo tom={g.ligado ? 'ok' : 'sem-dados'}>{g.ligado ? 'Ligado' : 'Desligado'}</Selo>
                    )}
                    <button className="btn-fantasma" onClick={() => setHistorico(g)}>
                      Histórico
                    </button>
                    {d.pode_editar && !g.arquivado_em ? (
                      <>
                        <button className="btn-fantasma" onClick={() => setTestando(g)}>
                          Prévia e teste
                        </button>
                        <button className="btn-fantasma" onClick={() => setEditando(g)}>
                          Editar
                        </button>
                      </>
                    ) : null}
                  </div>
                </div>
              </div>
            ))
          ) : (
            <Vazio
              titulo="Nenhum gatilho"
              descricao="O primeiro nasce desligado e sem destinatários: escolha quem recebe, veja a prévia e ligue."
            />
          )}
        </Cartao>

        <Pessoas d={d} />

        <Cartao titulo="Canais">
          <ul className="px-5 pb-4 text-sm space-y-1.5">
            {d.canais.map((c) => (
              <li key={c.chave} className="flex flex-wrap items-center gap-2">
                <span className="text-forte">{c.nome}</span>
                <Selo tom={c.habilitado ? 'ok' : 'sem-dados'}>{c.situacao}</Selo>
                {c.motivo ? <span className="text-xs text-fraco">{c.motivo}</span> : null}
              </li>
            ))}
          </ul>
        </Cartao>

        <Auditoria />
      </div>

      {editando ? (
        <Editor d={d} gatilho={editando === 'novo' ? null : editando} aoFechar={() => setEditando(null)} />
      ) : null}
      {historico ? <Historico gatilho={historico} podeEditar={d.pode_editar} aoFechar={() => setHistorico(null)} /> : null}
      {testando ? <Teste d={d} gatilho={testando} aoFechar={() => setTestando(null)} /> : null}
    </Pagina>
  )
}

/* -------------------------------------------------------------------------------- as pessoas */

function Pessoas({ d }: { d: EstadoDaCentral }) {
  const qc = useQueryClient()
  const [link, setLink] = useState<{ nome: string; link: string; vale_ate: string } | null>(null)
  const gerar = useMutation({
    mutationFn: (p: { id: number; nome: string }) => linkDoTelegram(p.id).then((r) => ({ ...r, nome: p.nome })),
    onSuccess: (r) => {
      setLink(r)
      qc.invalidateQueries({ queryKey: CHAVE })
    },
  })
  const desligar = useMutation({
    mutationFn: (id: number) => desligarTelegram(id),
    onSuccess: () => qc.invalidateQueries({ queryKey: CHAVE }),
  })
  return (
    <Cartao titulo="Telegram de cada pessoa">
      <div className="px-5 pb-4 space-y-2">
        {d.pessoas.map((p) => (
          <div key={p.id} className="flex flex-wrap items-center gap-2 text-sm">
            <span className="text-forte">{p.nome}</span>
            <span className="mono text-xs text-fraco">{p.apelido}</span>
            <Selo tom={p.telegram.ligado ? 'ok' : 'sem-dados'}>{p.telegram.rotulo}</Selo>
            <span className="ml-auto flex gap-2">
              <button className="btn-fantasma" disabled={gerar.isPending} onClick={() => gerar.mutate(p)}>
                {p.telegram.ligado ? 'Ligar de novo' : 'Ligar o Telegram'}
              </button>
              {p.telegram.ligado ? (
                <button
                  className="btn-fantasma"
                  disabled={desligar.isPending}
                  onClick={() => window.confirm(`Desligar o Telegram de ${p.nome}?`) && desligar.mutate(p.id)}
                >
                  Desligar
                </button>
              ) : null}
            </span>
          </div>
        ))}
        {link ? (
          <Aviso>
            Link de {link.nome} (uma vez só, até {diaHora(link.vale_ate)}): <span className="mono break-all">{link.link}</span>.
            A pessoa abre no celular e toca em Começar; o Telegram dela fica ligado.
          </Aviso>
        ) : null}
        {gerar.error ? <Erro>{mensagemDeErro(gerar.error)}</Erro> : null}
        {desligar.error ? <Erro>{mensagemDeErro(desligar.error)}</Erro> : null}
      </div>
    </Cartao>
  )
}

/* -------------------------------------------------------------------------------- o editor */

function Editor({ d, gatilho, aoFechar }: { d: EstadoDaCentral; gatilho: GatilhoDaCentral | null; aoFechar: () => void }) {
  const qc = useQueryClient()
  const inicial: ConfigDaCentral = gatilho?.config ?? d.rascunho
  const [cfg, setCfg] = useState<ConfigDaCentral>(inicial)
  const [horarios, setHorarios] = useState(inicial.horarios.join(', '))
  const [motivo, setMotivo] = useState('')
  const [modeloTexto, setModeloTexto] = useState(JSON.stringify(inicial.modelo, null, 2))
  const canaisLigados = useMemo(() => new Set(d.canais.filter((c) => c.habilitado).map((c) => c.chave)), [d.canais])

  const salvar = useMutation({
    mutationFn: () => {
      let modelo: Record<string, unknown>
      try {
        modelo = JSON.parse(modeloTexto) as Record<string, unknown>
      } catch {
        throw new Error('O modelo do texto não é um JSON válido.')
      }
      const final: ConfigDaCentral = {
        ...cfg,
        modelo,
        horarios: horarios
          .split(/[,;\s]+/)
          .map((h) => h.trim())
          .filter(Boolean),
      }
      return gatilho ? salvarGatilho(gatilho.id, final, motivo, gatilho.versao) : criarGatilho(final, motivo)
    },
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: CHAVE })
      aoFechar()
    },
  })
  const arquivar = useMutation({
    mutationFn: () => arquivarGatilho(gatilho!.id, motivo),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: CHAVE })
      aoFechar()
    },
  })

  const destIds = cfg.destinatarios.map((x) => String(x.user_id))
  const todas = cfg.escopo.todas !== false && !cfg.escopo.usinas
  const setDest = (ids: string[]) =>
    setCfg({
      ...cfg,
      destinatarios: ids.map((id) => {
        const ja = cfg.destinatarios.find((x) => String(x.user_id) === id)
        return ja ?? { user_id: Number(id), canais: [...canaisLigados].slice(0, 1) }
      }),
    })

  return (
    <Modal titulo={gatilho ? `Editar: ${gatilho.config?.nome}` : 'Novo gatilho'} aoFechar={aoFechar} largura="max-w-2xl">
      <div className="space-y-4">
        {!gatilho ? <Aviso>O gatilho nasce DESLIGADO. Ligue depois de ver a prévia.</Aviso> : null}
        <div>
          <label className="rotulo-campo" htmlFor="central-nome">Nome</label>
          <input id="central-nome" className="campo" value={cfg.nome} onChange={(e) => setCfg({ ...cfg, nome: e.target.value })} />
        </div>
        {gatilho ? (
          <label className="flex items-center gap-2 text-sm text-forte">
            <input type="checkbox" checked={cfg.ligado} onChange={(e) => setCfg({ ...cfg, ligado: e.target.checked })} />
            Ligado (desligar cancela o que ainda não saiu)
          </label>
        ) : null}
        <div>
          <label className="rotulo-campo" htmlFor="central-horarios">Horários (Brasília, HH:MM separados por vírgula)</label>
          <input id="central-horarios" className="campo" value={horarios} onChange={(e) => setHorarios(e.target.value)} />
        </div>
        <MultiPesquisavel
          rotulo="Dias (nenhum = todos)"
          opcoes={d.dias.map((nome, i) => ({ valor: String(i), rotulo: nome }))}
          marcados={cfg.dias.map(String)}
          aoMudar={(v) => setCfg({ ...cfg, dias: v.map(Number).sort() })}
          vazio="Todos os dias"
        />
        <div className="space-y-2">
          <label className="flex items-center gap-2 text-sm text-forte">
            <input
              type="checkbox"
              checked={todas}
              onChange={(e) =>
                setCfg({ ...cfg, escopo: e.target.checked ? { todas: true, menos: [] } : { usinas: d.usinas.map((u) => u.id) } })
              }
            />
            Todas as usinas da empresa (inclusive as que entrarem depois)
          </label>
          <MultiPesquisavel
            rotulo={todas ? 'Menos estas usinas' : 'Só estas usinas'}
            opcoes={d.usinas.map((u) => ({
              valor: String(u.id),
              rotulo: u.nome,
              nota: u.monitorada ? undefined : 'sem monitoramento: entra como uma linha',
            }))}
            marcados={(todas ? cfg.escopo.menos ?? [] : cfg.escopo.usinas ?? []).map(String)}
            aoMudar={(v) =>
              setCfg({ ...cfg, escopo: todas ? { todas: true, menos: v.map(Number) } : { usinas: v.map(Number) } })
            }
            vazio={todas ? 'Nenhuma fica de fora' : 'Escolha as usinas'}
          />
        </div>
        <MultiPesquisavel
          rotulo="Quem recebe"
          opcoes={d.pessoas.map((p) => ({ valor: String(p.id), rotulo: `${p.nome} (${p.apelido})`, nota: p.telegram.rotulo }))}
          marcados={destIds}
          aoMudar={setDest}
          vazio="Ninguém (nada sai)"
        />
        {cfg.destinatarios.map((x) => {
          const p = d.pessoas.find((y) => y.id === x.user_id)
          return (
            <MultiPesquisavel
              key={x.user_id}
              rotulo={`Canais de ${p?.nome ?? x.user_id}`}
              opcoes={d.canais.map((c) => ({
                valor: c.chave,
                rotulo: c.nome,
                nota: c.habilitado ? undefined : `${c.situacao}${c.motivo ? `: ${c.motivo}` : ''}`,
                desligada: !c.habilitado,
              }))}
              marcados={x.canais}
              aoMudar={(v) =>
                setCfg({
                  ...cfg,
                  destinatarios: cfg.destinatarios.map((y) => (y.user_id === x.user_id ? { ...y, canais: v } : y)),
                })
              }
            />
          )
        })}
        <div className="grid gap-3 sm:grid-cols-3">
          {d.parametros.map((p) => (
            <div key={p.chave}>
              <label className="rotulo-campo" htmlFor={`central-${p.chave}`}>{p.rotulo}</label>
              <input
                id={`central-${p.chave}`}
                type="number"
                className="campo"
                min={p.minimo}
                max={p.maximo}
                value={cfg.parametros[p.chave] ?? p.padrao}
                onChange={(e) => setCfg({ ...cfg, parametros: { ...cfg.parametros, [p.chave]: Number(e.target.value) } })}
              />
            </div>
          ))}
        </div>
        <details>
          <summary className="text-sm text-rotulo cursor-pointer">Modelo do texto (avançado)</summary>
          <ul className="text-xs text-fraco my-2 space-y-0.5">
            {d.modelo_blocos.map((b) => (
              <li key={b.bloco}>
                <span className="mono">{b.bloco}</span>: {b.descricao}{' '}
                {b.chaves.length ? <span className="mono">{b.chaves.map((k) => `{${k}}`).join(' ')}</span> : null}
              </li>
            ))}
          </ul>
          <textarea className="campo mono text-xs h-64" value={modeloTexto} onChange={(e) => setModeloTexto(e.target.value)} />
        </details>
        <div>
          <label className="rotulo-campo" htmlFor="central-motivo">Motivo da mudança (obrigatório)</label>
          <input id="central-motivo" className="campo" value={motivo} onChange={(e) => setMotivo(e.target.value)} />
        </div>
        {salvar.error ? <Erro>{mensagemDeErro(salvar.error)}</Erro> : null}
        {arquivar.error ? <Erro>{mensagemDeErro(arquivar.error)}</Erro> : null}
        <div className="flex flex-wrap gap-2">
          <button className="btn-primario" disabled={salvar.isPending} onClick={() => salvar.mutate()}>
            {gatilho ? 'Salvar versão nova' : 'Criar (desligado)'}
          </button>
          {gatilho ? (
            <button
              className="btn-secundario"
              disabled={arquivar.isPending}
              onClick={() => window.confirm('Arquivar este gatilho? Ele não volta.') && arquivar.mutate()}
            >
              Arquivar
            </button>
          ) : null}
        </div>
      </div>
    </Modal>
  )
}

/* ---------------------------------------------------------------------- prévia e teste */

function Teste({ d, gatilho, aoFechar }: { d: EstadoDaCentral; gatilho: GatilhoDaCentral; aoFechar: () => void }) {
  const qc = useQueryClient()
  const [pessoa, setPessoa] = useState<string[]>([])
  const [canal, setCanal] = useState<string[]>(d.canais.filter((c) => c.habilitado).slice(0, 1).map((c) => c.chave))
  const [motivo, setMotivo] = useState('')
  const previa = useMutation({ mutationFn: () => previaDoGatilho(gatilho.id, Number(pessoa[0]), motivo) })
  const testar = useMutation({
    mutationFn: () => testarGatilho(gatilho.id, Number(pessoa[0]), canal[0], motivo),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['central-envios', gatilho.id] }),
  })
  return (
    <Modal titulo={`Prévia e teste: ${gatilho.config?.nome}`} aoFechar={aoFechar} largura="max-w-2xl">
      <div className="space-y-3">
        <MultiPesquisavel
          rotulo="Para quem"
          opcoes={d.pessoas.map((p) => ({ valor: String(p.id), rotulo: `${p.nome} (${p.apelido})` }))}
          marcados={pessoa}
          aoMudar={(v) => setPessoa(v.slice(-1))}
          vazio="Escolha uma pessoa"
        />
        <MultiPesquisavel
          rotulo="Canal do teste"
          opcoes={d.canais.map((c) => ({ valor: c.chave, rotulo: c.nome, desligada: !c.habilitado, nota: c.habilitado ? undefined : c.situacao }))}
          marcados={canal}
          aoMudar={(v) => setCanal(v.slice(-1))}
        />
        <div>
          <label className="rotulo-campo" htmlFor="central-teste-motivo">Motivo (obrigatório)</label>
          <input id="central-teste-motivo" className="campo" value={motivo} onChange={(e) => setMotivo(e.target.value)} />
        </div>
        <div className="flex gap-2">
          <button className="btn-secundario" disabled={!pessoa.length || previa.isPending} onClick={() => previa.mutate()}>
            Ver a prévia (não manda)
          </button>
          <button
            className="btn-primario"
            disabled={!pessoa.length || !canal.length || testar.isPending}
            onClick={() => window.confirm('Mandar AGORA uma mensagem de teste para esta pessoa?') && testar.mutate()}
          >
            Mandar teste agora
          </button>
        </div>
        {previa.data ? (
          <pre className="whitespace-pre-wrap text-sm text-forte cartao p-3">{previa.data.texto ?? previa.data.aviso}</pre>
        ) : null}
        {testar.data ? (
          <p className="text-sm text-rotulo">
            Teste: {testar.data.estado_rotulo}
            {testar.data.erro ? ` · ${testar.data.erro}` : ''}
          </p>
        ) : null}
        {previa.error ? <Erro>{mensagemDeErro(previa.error)}</Erro> : null}
        {testar.error ? <Erro>{mensagemDeErro(testar.error)}</Erro> : null}
      </div>
    </Modal>
  )
}

/* ---------------------------------------------------------------------- histórico e versões */

function Historico({ gatilho, podeEditar, aoFechar }: { gatilho: GatilhoDaCentral; podeEditar: boolean; aoFechar: () => void }) {
  const qc = useQueryClient()
  const envios = useQuery({ queryKey: ['central-envios', gatilho.id], queryFn: () => enviosDoGatilho(gatilho.id), refetchInterval: 30_000 })
  const vers = useQuery({ queryKey: ['central-versoes', gatilho.id], queryFn: () => versoesDoGatilho(gatilho.id) })
  const reenviar = useMutation({
    mutationFn: (p: { id: number; motivo: string }) => reenviarEnvio(p.id, p.motivo),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['central-envios', gatilho.id] }),
  })
  const tom = (e: { estado: string; final: boolean }) =>
    ['enviado', 'entregue', 'lido', 'entregue_na_conversa'].includes(e.estado)
      ? 'ok'
      : ['falhou', 'perdido', 'venceu', 'incerto', 'sem_canal'].includes(e.estado)
        ? 'parado'
        : e.final
          ? 'sem-dados'
          : 'alerta'
  return (
    <Modal titulo={`Histórico: ${gatilho.config?.nome}`} aoFechar={aoFechar} largura="max-w-3xl">
      <h3 className="rotulo-secao mb-2">Envios (7 dias)</h3>
      {envios.error ? <Erro>{mensagemDeErro(envios.error)}</Erro> : null}
      {reenviar.error ? <Erro>{mensagemDeErro(reenviar.error)}</Erro> : null}
      <ul className="space-y-2 mb-6">
        {(envios.data ?? []).map((e) => (
          <li key={e.id} className="border-b border-borda pb-2 text-sm">
            <div className="flex flex-wrap items-center gap-2">
              <span className="text-forte">{diaHora(e.agendado_para)}</span>
              <span className="text-rotulo">
                {e.destinatario} · {e.canal}
              </span>
              <Selo tom={tom(e)}>{e.estado_rotulo}</Selo>
              {e.atrasado ? <span className="text-xs text-alerta">atrasou {e.atraso_min} min</span> : null}
              {e.teste ? <span className="text-xs text-fraco">teste</span> : null}
              {podeEditar && e.pode_reenviar ? (
                <button
                  className="btn-fantasma ml-auto"
                  disabled={reenviar.isPending}
                  onClick={() => {
                    const motivo = window.prompt(
                      e.estado === 'incerto'
                        ? 'PODE ter saído: reenviar pode mandar duas vezes. Motivo:'
                        : 'Reenviar agora. Motivo:',
                    )
                    if (motivo && motivo.trim().length >= 5) reenviar.mutate({ id: e.id, motivo: motivo.trim() })
                  }}
                >
                  Reenviar
                </button>
              ) : null}
            </div>
            {e.erro ? <p className="text-xs text-parado mt-1">{e.erro}</p> : null}
            {e.tentativas_detalhe.length ? (
              <p className="text-xs text-fraco mt-1">
                {e.tentativas_detalhe
                  .filter((t) => t.fase === 'desfecho')
                  .map((t) => `#${t.n} ${t.canal} ${diaHora(t.em)}: ${t.resultado ?? '—'}${t.erro ? ` (${t.erro})` : ''}`)
                  .join(' · ')}
              </p>
            ) : null}
            {e.texto ? (
              <details>
                <summary className="text-xs text-rotulo cursor-pointer">Texto que saiu</summary>
                <pre className="whitespace-pre-wrap text-xs text-forte mt-1">{e.texto}</pre>
              </details>
            ) : null}
          </li>
        ))}
        {envios.data && !envios.data.length ? <li className="text-sm text-fraco">Nenhum envio nestes dias.</li> : null}
      </ul>
      <h3 className="rotulo-secao mb-2">Versões</h3>
      <ul className="space-y-1.5 text-sm">
        {(vers.data ?? []).map((v) => (
          <li key={v.numero}>
            <span className="text-forte">v{v.numero}</span> · {diaHora(v.criada_em)} · {v.criada_por} · {v.quando}{' '}
            {v.config.ligado ? '(ligado)' : '(desligado)'} — <span className="text-rotulo">{v.motivo}</span>
            <Mudancas lista={v.mudancas} />
          </li>
        ))}
      </ul>
    </Modal>
  )
}

/** "campo: antes → depois", uma linha por mudança, com o texto inteiro (quebra linha, nunca corta). */
function Mudancas({ lista }: { lista: MudancaDaCentral[] }) {
  if (!lista.length) return null
  return (
    <ul className="mt-1 ml-3 space-y-0.5 text-xs">
      {lista.map((m, i) => (
        <li key={i} className="break-words whitespace-pre-wrap">
          <span className="text-rotulo">{m.campo}:</span> <span className="text-fraco">{m.antes}</span>{' '}
          → <span className="text-forte">{m.depois}</span>
        </li>
      ))}
    </ul>
  )
}

function Auditoria() {
  const q = useQuery({ queryKey: ['central-auditoria'], queryFn: auditoriaDaCentral })
  if (!q.data) return q.error ? <Erro>{mensagemDeErro(q.error)}</Erro> : null
  const i = q.data.integridade
  return (
    <Cartao titulo="Auditoria (só de acréscimo)">
      <div className="px-5 pb-4">
        {i.integra ? (
          <p className="text-xs text-ok mb-2">Cadeia íntegra: {i.linhas} linha(s) conferidas.</p>
        ) : (
          <Erro className="mb-2">A cadeia da auditoria não confere na linha {i.quebra_id}: {i.motivo}</Erro>
        )}
        <ul className="space-y-1 text-xs text-rotulo max-h-72 overflow-y-auto">
          {q.data.linhas.map((a) => (
            <li key={a.id}>
              {diaHora(a.em)} · <span className="text-forte">{a.acao_rotulo}</span> · {a.por ?? '—'} · {a.motivo}
              <Mudancas lista={a.mudancas} />
            </li>
          ))}
        </ul>
      </div>
    </Cartao>
  )
}
