// resolveMediaUrl — перенос из ../frontend/js/api.js (логика без изменений).
// Медиа хранится как относительный путь ("/media/…", "media/…") либо полный
// http(s) URL; приводим к виду, пригодному для <img>.

/**
 * @param url - Person.photo или Media.url из API.
 * @returns URL для <img>/<a> либо null, если медиа нет.
 */
export function resolveMediaUrl(url: string | null | undefined): string | null {
  if (!url) return null
  if (/^(https?:)?\/\//i.test(url)) return url
  if (url.startsWith('data:') || url.startsWith('/')) return url
  return '/' + url
}

/**
 * Инлайн-просмотр PDF в <iframe>: только локальный same-origin файл (/media/…).
 * Внешний http(s)-PDF НЕ фреймим — сервер может слать X-Frame-Options и фрейм
 * будет пустым; для него оставляем «Открыть ссылку».
 */
export function isInlinePdf(url: string | null | undefined): boolean {
  if (!url) return false
  if (/^(https?:)?\/\//i.test(url)) return false // внешний URL — не инлайн
  return /\.pdf(?:[?#]|$)/i.test(url)
}

/**
 * Документ (kind=doc), который является КАРТИНКОЙ (скан свидетельства и т.п.):
 * такие медиа показываются в сетке как фото-превью и открываются в просмотрщике,
 * а не скачиваются файлом (иначе сканы выглядели «ссылками»).
 */
export function isImageDoc(m: { kind: string; url?: string | null }): boolean {
  if (m.kind !== 'doc' || !m.url) return false
  return /\.(png|jpe?g|gif|webp|bmp|avif|svg)(?:[?#]|$)/i.test(m.url)
}
