import { describe, expect, it } from 'vitest'

import { focoDe } from './Pagina'
import type { ObjetoDoMapa } from './api'

describe('focoDe', () => {
  it('é o centro do polígono (GeoJSON [lon, lat]) e o nome da string', () => {
    const o = {
      id: 1, tipo: 'string', nome: '4S3',
      geometria: { type: 'Polygon', coordinates: [[[-48.76, -21.74], [-48.762, -21.74], [-48.762, -21.744], [-48.76, -21.744]]] },
    } as unknown as ObjetoDoMapa
    expect(focoDe(o)).toEqual({ lat: -21.742, lng: -48.761, r: 22, rotulo: '4S3', tipo: 'string' })
  })

  it('sem geometria não há foco (a foto fica no satélite daqui)', () => {
    expect(focoDe({ id: 2, tipo: 'inversor', nome: 'Inv 4', geometria: null } as unknown as ObjetoDoMapa)).toBeNull()
  })
})
