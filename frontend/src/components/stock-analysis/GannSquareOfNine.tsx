import { useMemo, useState } from 'react'

// 真九方螺旋网格（方案 §5.1）：锚点价居中，沿方螺旋每步 45°排布，
// 价位与后端现代根式九方投影同源——(√锚价 + 累计角度/180)²，第一圈整圈价位
// 与 square_of_nine 的上方投影逐项一致。十字（cardinal）与对角（ordinal）价位高亮。
const formatPrice = (price: number) => price.toLocaleString('zh-CN', { maximumFractionDigits: 4 })
const cellText = (price: number) => price >= 100 ? price.toFixed(0) : price >= 10 ? price.toFixed(1) : price.toFixed(2)

type Cell = { step: number; x: number; y: number }

function spiralCells(size = 9): Cell[] {
  const cells: Cell[] = [{ step: 0, x: 0, y: 0 }]
  const dirs = [[1, 0], [0, -1], [-1, 0], [0, 1]] as const // 东、北、西、南，逆时针
  let x = 0, y = 0, step = 0, dir = 0, run = 1
  while (cells.length < size * size) {
    for (let rep = 0; rep < 2 && cells.length < size * size; rep++) {
      for (let i = 0; i < run && cells.length < size * size; i++) {
        x += dirs[dir][0]; y += dirs[dir][1]; step++
        cells.push({ step, x, y })
      }
      dir = (dir + 1) % 4
    }
    run++
  }
  return cells
}

const compassNames: Record<number, string> = {
  0: '正东 0°', 45: '东北 45°', 90: '正北 90°', 135: '西北 135°',
  180: '正西 180°', 225: '西南 225°', 270: '正南 270°', 315: '东南 315°',
}

export function GannSquareOfNine({ anchorPrice }: { anchorPrice: number }) {
  const cells = useMemo(spiralCells, [])
  const [selected, setSelected] = useState(0)
  const root = Math.sqrt(anchorPrice)
  const priceAt = (step: number) => (root + step / 4) ** 2
  const cell = cells[selected]
  const angle = cell.step * 45
  const polar = ((Math.atan2(-cell.y, cell.x) * 180 / Math.PI) + 360) % 360
  const isCardinal = cell.x === 0 || cell.y === 0
  const isOrdinal = Math.abs(cell.x) === Math.abs(cell.y) && cell.step > 0
  const half = 4, unit = 36, gap = 2, span = 9 * (unit + gap)
  return <div className="space-y-2">
    <svg viewBox={`0 0 ${span} ${span}`} className="w-full max-w-[342px]" role="group" aria-label="江恩九方螺旋网格">
      {cells.map(c => {
        const cx = (c.x + half) * (unit + gap), cy = (c.y + half) * (unit + gap)
        const cardinal = c.x === 0 || c.y === 0
        const ordinal = Math.abs(c.x) === Math.abs(c.y) && c.step > 0
        const fill = c.step === 0 ? '#f59e0b' : c.step === selected ? '#2563eb'
          : cardinal ? 'rgba(245,158,11,0.28)' : ordinal ? 'rgba(148,163,184,0.20)' : 'rgba(148,163,184,0.07)'
        return <g key={c.step} className="cursor-pointer" tabIndex={0} role="button"
          aria-label={`九方格第 ${c.step} 步 价位 ${formatPrice(priceAt(c.step))}`}
          onClick={() => setSelected(c.step)}
          onKeyDown={e => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); setSelected(c.step) } }}>
          <rect x={cx} y={cy} width={unit} height={unit} rx={4} fill={fill}
            stroke={c.step === selected ? '#93c5fd' : 'rgba(148,163,184,0.25)'} />
          <text x={cx + unit / 2} y={cy + unit / 2 + 3} textAnchor="middle" fontSize={8.5}
            fill={c.step === 0 ? '#111827' : '#e2e8f0'}>{cellText(priceAt(c.step))}</text>
        </g>
      })}
    </svg>
    <p className="text-xs">
      {cell.step === 0
        ? <>锚点价 {formatPrice(anchorPrice)} 居中 · 沿螺旋点选任意格查看价位与角度</>
        : <>价位 {formatPrice(priceAt(cell.step))} · 累计角度 {angle}°（{(angle / 360).toFixed(2)} 圈） · 方位 {compassNames[polar] ?? '非轴向'}
          {isCardinal && ' · 十字轴价位（cardinal）'}{isOrdinal && ' · 对角价位（ordinal）'}
          {angle > 0 && angle <= 360 && ` · 与现代根式九方投影 ${angle}° 上方价位一致`}</>}
    </p>
    <p className="text-xs text-muted">螺旋每步 45°，价位按 (√锚价 + 累计角度/180)² 计算，与根式九方投影同源；中心向外为上方价位，下方价位见投影表。</p>
  </div>
}
