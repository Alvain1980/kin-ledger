import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'

// Стили графа (React Flow) удалены вместе с RF (замена на mermaid,
// 15.12.2026) — mermaid рендерит self-contained svg со своей темой.
import './styles/app.css'

// mermaid в setupToolTips на mouseout с узла вызывает selection.transition. Баррель d3
// (sideEffects:false) вырезается бандлером (vite/rolldown), и патч прототипа selection
// из d3-transition не выполняется → pageerror «t.transition is not a function»
// (найдено QA 19.12.2026). У d3-transition sideEffects:true, поэтому bare-import
// сохраняется бандлером и патч прототипа применяется.
import 'd3-transition'

import App from './App'

const rootEl = document.getElementById('root')
if (!rootEl) {
  throw new Error('Root element #root not found in index.html')
}

createRoot(rootEl).render(
  <StrictMode>
    <App />
  </StrictMode>,
)
