// Toasts.tsx — тосты внизу экрана. Паритет legacy frontend/js/modal.js
// showToast (info 3000 мс / error 4500 мс, выход 260 мс) + CSS .toast*.
// Модуль-стор + <ToastStack/> (рендерится один раз в App); showToast можно
// вызывать из любого обработчика без контекста (глобальный стек, как в legacy).

import { useEffect, useState } from 'react'

export type ToastType = 'info' | 'error'

interface ToastItem {
  id: number
  message: string
  type: ToastType
  leaving: boolean
}

const EXIT_MS = 260

let items: ToastItem[] = []
let nextId = 1
const listeners = new Set<(items: ToastItem[]) => void>()

function emit(): void {
  const snapshot = [...items]
  listeners.forEach((l) => l(snapshot))
}

function errMessage(e: unknown): string {
  return e instanceof Error ? e.message : String(e)
}

/** Показать тост (type: 'info' по умолчанию). */
export function showToast(message: string, type: ToastType = 'info'): void {
  const id = nextId++
  items = [...items, { id, message, type, leaving: false }]
  emit()
  const lifetime = type === 'error' ? 4500 : 3000
  window.setTimeout(() => {
    items = items.map((t) => (t.id === id ? { ...t, leaving: true } : t))
    emit()
    window.setTimeout(() => {
      items = items.filter((t) => t.id !== id)
      emit()
    }, EXIT_MS)
  }, lifetime)
}

function Toast({ t }: { t: ToastItem }) {
  // вход: один rAF до класса .toast-show (то же, что rAF в legacy)
  const [shown, setShown] = useState(false)
  useEffect(() => {
    const raf = requestAnimationFrame(() => setShown(true))
    return () => cancelAnimationFrame(raf)
  }, [])
  const cls = [
    'toast',
    t.type === 'error' ? 'toast-error' : '',
    t.leaving ? 'toast-leave' : shown ? 'toast-show' : '',
  ]
    .filter(Boolean)
    .join(' ')
  return <div className={cls}>{t.message}</div>
}

/** Стек тостов; рендерить один раз (в App). */
export function ToastStack() {
  const [list, setList] = useState<ToastItem[]>(items)
  useEffect(() => {
    listeners.add(setList)
    return () => {
      listeners.delete(setList)
    }
  }, [])
  return (
    <div className="toast-stack" aria-live="polite">
      {list.map((t) => (
        <Toast key={t.id} t={t} />
      ))}
    </div>
  )
}

export { errMessage }
