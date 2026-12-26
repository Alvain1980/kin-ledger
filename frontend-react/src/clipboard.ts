// clipboard.ts — DOM-хелпер копирования в буфер обмена. drawerState.ts
// намеренно чистый (покрывается node-тестами без DOM), поэтому DOM-часть
// живёт здесь. Используется бейджем person_id (components/PersonIdBadge.tsx)
// в PersonDrawer и PersonFeed.

/**
 * Копирует текст в буфер обмена: navigator.clipboard.writeText, фолбэк —
 * скрытый textarea + document.execCommand('copy') (secure context недоступен
 * / старый WebView). true — текст в буфере; false — оба пути не сработали.
 */
export async function copyText(text: string): Promise<boolean> {
  try {
    if (navigator.clipboard && typeof navigator.clipboard.writeText === 'function') {
      await navigator.clipboard.writeText(text)
      return true
    }
  } catch {
    // clipboard недоступен/запрещён (политика permissions, скрытое окно) —
    // падаем в textarea-фолбэк.
  }
  try {
    const ta = document.createElement('textarea')
    ta.value = text
    ta.setAttribute('readonly', '')
    ta.style.position = 'fixed'
    ta.style.top = '0'
    ta.style.opacity = '0'
    ta.style.pointerEvents = 'none'
    document.body.appendChild(ta)
    ta.select()
    const ok = document.execCommand('copy')
    ta.remove()
    return ok
  } catch {
    return false
  }
}