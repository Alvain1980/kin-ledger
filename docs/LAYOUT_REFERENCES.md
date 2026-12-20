# Литература о раскладке графов и деревьев (генеалогия)

> **Назначение:** сборник внешних источников по слоистой (иерархической) раскладке, минимизации
> пересечений, планарности, генеалогической визуализации и маршрутизации рёбер. Собран во время
> исследования проблемы «ноль пересечений линий»; все ссылки публичные.

## 1. Фреймворк и слоистая раскладка

- Sugiyama, Tagawa, Toda (1981). *Methods for visual understanding of hierarchical system structures.* IEEE Trans. Systems, Man, and Cybernetics. — исходный 4-фазный фреймворк.
- ELK Layered (Eclipse Layout Kernel). *Layered (overview).* eclipse.dev/elk. — 5-фазная реализация Sugiyama с промежуточными слотами.
- WueCampus (Uni Würzburg). *Hierarchical Drawings — Sugiyama Framework* (lect08). — учебные слайды: фазы, one-sided crossing NP-hard, barycenter/median/greedy-switch/ILP.
- jgaa.info. *An Efficient Implementation of Sugiyama's Algorithm for Layered Graph Drawing* (Chimani et al.). — реализация, 2-layer crossing minimization, alternating layers.
- d3-dag (erikbrinkman). *Layout algorithms for DAGs.* github.com/erikbrinkman/d3-dag. — layered layout, optimal edge crossing minimization, web-реализация.

## 2. Минимизация пересечений

- Eades, Whitesides (1994). *Drawing graphs in two layers.* — one-sided crossing minimization NP-hard.
- Jünger, Mutzel. *Heuristics and meta-heuristics for 2-layer straight line crossing minimization.* Discrete Applied Math. — эвристики/метаэвристики; деградация на разреженных графах.
- Dobler (2026). *Algorithmic Aspects of Ordering Problems in Information Visualization* (TU Wien). — barycenter vs median: близкое качество.
- Pach, Soberón, others. *Thirteen Problems on Crossing Numbers* (NYU/UC Davis). — cr(G)=0 ⟺ planar; Zarankiewicz conjecture.
- arXiv 2201.09465. *The crossing number of the complete 4-partite graph.* — Zarankiewicz upper bound, straight edges.

## 3. Планарность / level planarity

- arXiv 1804.07257. *A Survey on Graph Drawing Beyond Planarity.* — crossing-free drawings, planarization.
- ETH Zurich. *Geometry: Combinatorics & Algorithms* (lecture notes 2024). — level/upward planarity NP-hard; plane embeddings.
- SoCG/DROPS LIPIcs.GD.2024.19. *Weakly Leveled Planarity with Bounded Span.* — leveled planar drawings, complete binary trees.
- arXiv 2607.19981. *On 2-Layer k-Matching-Planar Graphs.* — точная характеристика crossing-free 2-layer бипартиитных графов.
- Combinatorics.org ds21v2. *The Graph Crossing Number and its Variants: A Survey.* — independent crossings, variants.

## 4. Генеалогия / родословные

- Van Ham, Wattenberg. *Interactive Visualization of Genealogical Graphs* (InfoVis 2005, dgp.toronto.edu). — genealogy, multi-trees, graph drawing.
- Racine (2025). *Efficient Algorithms for Drawing Large Genealogy Trees* (TU Wien reposiTUm). — conventions: ancestors above; dual-tree layout.
- Stanford VDA. *Tracing Genealogical Data with TimeNets* (2010). — ancestor/pedigree charts, descendant charts.
- genealogytree (LaTeX, CTAN). — «emphasis is not the node, but the family»; auto-layout в TeX.
- Canada.ca Library and Archives. *Family tree templates.* — 6 рядов = 31 бокс; generations as rows.
- GenoPro / OSCB. *Genogram notation/symbols.* — мужчина-квадрат слева, женщина-круг справа; брачная линия; divorce/deceased.

## 5. Ортогональная маршрутизация / каналы

- Mermaid. *The Layout Maker's Guide.* mermaid.js.org/community/layout-makers-guide.html. — validateLayout hard-constraints, штраф crossing=3, bend-кривая, EPS_FINAL_APPROACH=10, EPS_SHARED_ATTACH=3, словарь jog=bend/rail=track.
- VLSI channel routing. *Left-edge algorithm.* (dokumen.pub Algorithms for VLSI Design Automation). — track assignment, жадное назначение дорожек.
- de Berg et al. *Computational Geometry.* — orthogonal grid drawings, сегментные пересечения.

## 6. React Flow

- React Flow Docs. *Custom Edges.* reactflow.dev/learn/customization/custom-edges. — BaseEdge, getBezierPath/getSmoothStepPath/getStraightPath, SVG path commands.
- React Flow Docs. *Types / BezierPathOptions.* reactflow.dev/api-reference/types. — curvature options.
- xyflow discussion #2757. *Overlapping Edges Obscures Meaning of Tree.* — «no smart edge routing» (maintainer); react-flow-smart-edge (A*), avoid-nodes-edge (libavoid WASM), ELK, multiple handles.