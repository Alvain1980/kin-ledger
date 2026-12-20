import { useEffect, useLayoutEffect, useRef, useState } from 'react'

/**
 * Сцена картинки просмотрщика (drawer-модалка и лента): абсолютное центрирование,
 * ограничения вписанности с перестановкой осей при повороте 90°/270°, перетаскивание
 * мышкой (pan) и зум колесом с привязкой к курсору.
 *
 * Состояние pan/zoom живёт здесь и сбрасывается при смене медиа автоматически —
 * родитель монтирует сцену под key={media.id}.
 *
 * Почему не flex-центрирование в .modal-body: при повороте transform'ом визуальная
 * рамка не участвует в раскладке, и центрирование по flex давало уезжающую влево
 * картинку. Absolute-позиционирование привязывает центр визуальной рамки к центру
 * сцены по построению. Ограничения (max-width/max-height) меряются по размеру сцены
 * через ResizeObserver — устаревший замер прошлой версии и резал края.
 */

const MIN_ZOOM = 0.2
const MAX_ZOOM = 8
const MARGIN = 18

export function ViewerImageStage({ src, alt, rot }: { src: string; alt: string; rot: number }) {
  const stageRef = useRef<HTMLDivElement>(null)
  const imgRef = useRef<HTMLImageElement>(null)
  const [view, setView] = useState({ x: 0, y: 0, z: 1 })
  const [dragging, setDragging] = useState(false)
  const viewRef = useRef(view)
  viewRef.current = view
  const rotSteps = ((rot % 360) + 360) % 360

  // Вписанность: визуальная (повёрнутая) рамка ≤ сцена. При 90°/270° оси меняются
  // местами; пересчёт на resize сцены (разворот, изменение окна). useLayoutEffect —
  // чтобы ограничения встали до первой отрисовки (без фликера).
  useLayoutEffect(() => {
    const stage = stageRef.current
    const img = imgRef.current
    if (!stage || !img) return
    const apply = () => {
      const r = stage.getBoundingClientRect()
      const swapped = rotSteps % 180 !== 0
      const w = Math.max(0, r.width - 2 * MARGIN)
      const h = Math.max(0, r.height - 2 * MARGIN)
      img.style.maxWidth = `${swapped ? h : w}px`
      img.style.maxHeight = `${swapped ? w : h}px`
    }
    apply()
    const ro = new ResizeObserver(apply)
    ro.observe(stage)
    return () => ro.disconnect()
  }, [rotSteps])

  // Перетаскивание: window-слушатели (без pointer capture — capture перенацеливает
  // click и ломает клик по модалке). Порог 3 px отделяет клик от драга.
  useEffect(() => {
    const stage = stageRef.current
    if (!stage) return
    const onDown = (e: PointerEvent) => {
      if (e.button !== 0) return
      const sx = e.clientX
      const sy = e.clientY
      let ox = 0
      let oy = 0
      let moved = false
      const onMove = (ev: PointerEvent) => {
        const dx = ev.clientX - sx
        const dy = ev.clientY - sy
        if (!moved && Math.hypot(dx, dy) < 3) return
        moved = true
        setDragging(true)
        setView((v) => ({ ...v, x: ox + dx, y: oy + dy }))
      }
      const onUp = () => {
        window.removeEventListener('pointermove', onMove)
        window.removeEventListener('pointerup', onUp)
        setDragging(false)
      }
      // смещение на момент начала драга — из актуального состояния через ref-обёртку
      const startView = viewRef.current
      ox = startView.x
      oy = startView.y
      window.addEventListener('pointermove', onMove)
      window.addEventListener('pointerup', onUp)
    }
    stage.addEventListener('pointerdown', onDown)
    return () => stage.removeEventListener('pointerdown', onDown)
  }, [])

  // Зум колесом с привязкой к курсору: точка под курсором остаётся на месте.
  // Формула не зависит от поворота (uniform scale коммутирует с rotate).
  useEffect(() => {
    const stage = stageRef.current
    if (!stage) return
    const onWheel = (e: WheelEvent) => {
      e.preventDefault()
      const r = stage.getBoundingClientRect()
      const px = e.clientX - (r.left + r.width / 2)
      const py = e.clientY - (r.top + r.height / 2)
      const factor = e.deltaY < 0 ? 1.15 : 1 / 1.15
      setView((v) => {
        const z = Math.min(MAX_ZOOM, Math.max(MIN_ZOOM, v.z * factor))
        const k = z / v.z
        return { z, x: px - k * (px - v.x), y: py - k * (py - v.y) }
      })
    }
    stage.addEventListener('wheel', onWheel, { passive: false })
    return () => stage.removeEventListener('wheel', onWheel)
  }, [])

  return (
    <div
      ref={stageRef}
      className={`viewer-stage${dragging ? ' dragging' : ''}`}
      onDoubleClick={() => setView({ x: 0, y: 0, z: 1 })}
    >
      <img
        ref={imgRef}
        className="modal-image"
        src={src}
        alt={alt}
        style={{ transform: `translate(-50%, -50%) translate(${view.x}px, ${view.y}px) rotate(${rot}deg) scale(${view.z})` }}
        draggable={false}
      />
    </div>
  )
}