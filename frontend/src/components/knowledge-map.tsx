"use client";

import {
  type PointerEvent as ReactPointerEvent,
  type ReactNode,
  useEffect,
  useMemo,
  useRef,
  useState,
  useSyncExternalStore,
} from "react";
import type { AgentIndexMapChunk, AgentIndexMapCluster, AgentIndexMapPayload } from "@/lib/platform-api";

/* =====================================================================
   Mapa de conocimiento del indice RAG de un agente.
   - "Grafo por topico": grafo de fuerzas (SVG) con hubs de topico,
     fragmentos, documentos y enlaces de similitud coseno.
   - "Vista 3D": nube de puntos (canvas) con la proyeccion SVD real.
   Sin dependencias externas.
   ===================================================================== */

export const KM_CLUSTER_COLORS = ["#00f0ff", "#8b5cf6", "#10b981", "#f59e0b", "#f87171", "#60a5fa"];

export function clusterColor(cluster: number): string {
  return KM_CLUSTER_COLORS[((cluster % KM_CLUSTER_COLORS.length) + KM_CLUSTER_COLORS.length) % KM_CLUSTER_COLORS.length];
}

export function sourceKey(source: string | null | undefined): string {
  return (source ?? "").split("/").pop()?.trim().toLowerCase() ?? "";
}

const BACKEND_NAMES: Record<string, string> = {
  tfidf: "TF-IDF",
  dense: "Dense",
  hybrid: "Híbrido",
};

const nf = new Intl.NumberFormat("es-CL");

/* ---------- prefers-reduced-motion ---------- */

function subscribeReducedMotion(callback: () => void): () => void {
  const query = window.matchMedia("(prefers-reduced-motion: reduce)");
  query.addEventListener("change", callback);
  return () => query.removeEventListener("change", callback);
}

function useReducedMotion(): boolean {
  return useSyncExternalStore(
    subscribeReducedMotion,
    () => window.matchMedia("(prefers-reduced-motion: reduce)").matches,
    () => false
  );
}

/* ---------- Tamano del contenedor ---------- */

function useElementSize<T extends HTMLElement>() {
  const [element, setElement] = useState<T | null>(null);
  const [size, setSize] = useState({ width: 0, height: 0 });
  useEffect(() => {
    if (!element) {
      return;
    }
    const observer = new ResizeObserver((entries) => {
      const rect = entries[0]?.contentRect;
      if (rect) {
        setSize({ width: Math.round(rect.width), height: Math.round(rect.height) });
      }
    });
    observer.observe(element);
    return () => observer.disconnect();
  }, [element]);
  return { ref: setElement, element, size };
}

/* ---------- Tooltip ---------- */

type TooltipContent =
  | { kind: "chunk"; chunk: AgentIndexMapChunk; cluster?: AgentIndexMapCluster }
  | { kind: "hub"; cluster: AgentIndexMapCluster }
  | { kind: "doc"; source: string; chunks: number; clusters: number }
  | { kind: "edge"; a: AgentIndexMapChunk; b: AgentIndexMapChunk; similarity: number };

type TooltipState = { x: number; y: number; content: TooltipContent } | null;

function TooltipCard({ tip, width, height }: { tip: NonNullable<TooltipState>; width: number; height: number }) {
  const offset = 14;
  const maxW = 300;
  const left = tip.x + offset + maxW > width ? Math.max(4, tip.x - offset - maxW) : tip.x + offset;
  const top = Math.min(Math.max(4, tip.y + offset), Math.max(4, height - 150));
  const { content } = tip;
  let body: ReactNode = null;
  if (content.kind === "chunk") {
    body = (
      <>
        <div className="km-tip-head">
          <span className="km-swatch" style={{ background: clusterColor(content.chunk.cluster) }} aria-hidden="true" />
          <strong>{content.chunk.source}</strong>
          <span>· fragmento #{content.chunk.position + 1}</span>
        </div>
        <p className="km-tip-body">{content.chunk.preview}</p>
        {content.chunk.terms.length > 0 ? (
          <div className="km-tip-terms">
            {content.chunk.terms.map((term) => (
              <span className="km-term" key={term}>
                {term}
              </span>
            ))}
          </div>
        ) : null}
        {content.cluster ? <p className="km-tip-head" style={{ marginTop: 8, marginBottom: 0 }}>Tópico: {content.cluster.label}</p> : null}
      </>
    );
  } else if (content.kind === "hub") {
    body = (
      <>
        <div className="km-tip-head">
          <span className="km-swatch km-swatch--hub" style={{ background: clusterColor(content.cluster.id) }} aria-hidden="true" />
          <strong>Tópico {content.cluster.id + 1}</strong>
          <span>· {content.cluster.size} fragmento{content.cluster.size === 1 ? "" : "s"}</span>
        </div>
        <p className="km-tip-body">{content.cluster.label}</p>
        <div className="km-tip-terms">
          {content.cluster.terms.map((term) => (
            <span className="km-term" key={term}>
              {term}
            </span>
          ))}
        </div>
      </>
    );
  } else if (content.kind === "doc") {
    body = (
      <>
        <div className="km-tip-head">
          <span className="km-swatch km-swatch--doc" aria-hidden="true" />
          <strong>{content.source}</strong>
        </div>
        <p className="km-tip-body">
          {content.chunks} fragmento{content.chunks === 1 ? "" : "s"} en {content.clusters} tópico{content.clusters === 1 ? "" : "s"}.
          Haz clic para resaltarlo en la lista.
        </p>
      </>
    );
  } else {
    body = (
      <>
        <div className="km-tip-head">
          <i className="pi pi-arrows-h" aria-hidden="true" />
          <strong>Similitud coseno {content.similarity.toFixed(3)}</strong>
        </div>
        <p className="km-tip-body">
          {content.a.source} #{content.a.position + 1} ↔ {content.b.source} #{content.b.position + 1}
        </p>
      </>
    );
  }
  return (
    <div className="km-tooltip" style={{ left, top, maxWidth: maxW }} role="tooltip">
      {body}
    </div>
  );
}

/* =====================================================================
   Grafo por topico
   ===================================================================== */

type NodeKind = "hub" | "chunk" | "doc";

type GraphNode = {
  id: string;
  kind: NodeKind;
  cluster: number;
  source: string;
  label: string;
  radius: number;
  charge: number;
  chunk?: AgentIndexMapChunk;
  clusterMeta?: AgentIndexMapCluster;
};

type GraphLink = {
  a: number;
  b: number;
  kind: "hub" | "doc" | "sim";
  similarity: number;
  length: number;
  strength: number;
};

type Graph = {
  nodes: GraphNode[];
  links: GraphLink[];
  neighbors: Set<number>[];
  indexById: Map<string, number>;
  chunkById: Map<string, AgentIndexMapChunk>;
};

function buildGraph(data: AgentIndexMapPayload): Graph {
  const nodes: GraphNode[] = [];
  const links: GraphLink[] = [];
  const indexById = new Map<string, number>();
  const chunkById = new Map<string, AgentIndexMapChunk>();

  for (const cluster of data.clusters) {
    indexById.set(`hub:${cluster.id}`, nodes.length);
    nodes.push({
      id: `hub:${cluster.id}`,
      kind: "hub",
      cluster: cluster.id,
      source: "",
      label: cluster.label,
      radius: 9 + Math.min(10, Math.sqrt(cluster.size) * 2.2),
      charge: 4.5,
      clusterMeta: cluster,
    });
  }

  const sources: string[] = [];
  for (const chunk of data.chunks) {
    if (!sources.includes(chunk.source)) {
      sources.push(chunk.source);
    }
  }
  for (const source of sources) {
    indexById.set(`doc:${source}`, nodes.length);
    nodes.push({ id: `doc:${source}`, kind: "doc", cluster: -1, source, label: source, radius: 9, charge: 2 });
  }

  for (const chunk of data.chunks) {
    chunkById.set(chunk.id, chunk);
    const idx = nodes.length;
    indexById.set(`chunk:${chunk.id}`, idx);
    nodes.push({
      id: `chunk:${chunk.id}`,
      kind: "chunk",
      cluster: chunk.cluster,
      source: chunk.source,
      label: chunk.source,
      radius: 4.5,
      charge: 1,
      chunk,
    });
    const hub = indexById.get(`hub:${chunk.cluster}`);
    if (hub !== undefined) {
      links.push({ a: hub, b: idx, kind: "hub", similarity: 0, length: 78, strength: 0.5 });
    }
    const doc = indexById.get(`doc:${chunk.source}`);
    if (doc !== undefined) {
      links.push({ a: doc, b: idx, kind: "doc", similarity: 0, length: 120, strength: 0.12 });
    }
  }

  for (const edge of data.edges) {
    const a = indexById.get(`chunk:${edge.source}`);
    const b = indexById.get(`chunk:${edge.target}`);
    if (a === undefined || b === undefined) {
      continue;
    }
    links.push({ a, b, kind: "sim", similarity: edge.similarity, length: 100, strength: 0.03 + edge.similarity * 0.12 });
  }

  const neighbors = nodes.map(() => new Set<number>());
  for (const link of links) {
    neighbors[link.a].add(link.b);
    neighbors[link.b].add(link.a);
  }
  return { nodes, links, neighbors, indexById, chunkById };
}

type Layout = { xs: Float64Array; ys: Float64Array };

function initialLayout(graph: Graph): Layout {
  const n = graph.nodes.length;
  const xs = new Float64Array(n);
  const ys = new Float64Array(n);
  const hubs = graph.nodes.filter((node) => node.kind === "hub");
  const hubRadius = hubs.length > 1 ? 220 : 0;
  const golden = Math.PI * (3 - Math.sqrt(5));
  const hubPos = new Map<number, [number, number]>();
  hubs.forEach((hub, i) => {
    const angle = (i / Math.max(1, hubs.length)) * Math.PI * 2 - Math.PI / 2;
    hubPos.set(hub.cluster, [Math.cos(angle) * hubRadius, Math.sin(angle) * hubRadius]);
  });
  graph.nodes.forEach((node, i) => {
    if (node.kind === "hub") {
      const [x, y] = hubPos.get(node.cluster) ?? [0, 0];
      xs[i] = x;
      ys[i] = y;
    } else if (node.kind === "chunk") {
      const [hx, hy] = hubPos.get(node.cluster) ?? [0, 0];
      const r = 30 + (i % 5) * 8;
      xs[i] = hx + Math.cos(i * golden) * r;
      ys[i] = hy + Math.sin(i * golden) * r;
    }
  });
  // Documentos: hacia afuera del centroide de sus fragmentos.
  graph.nodes.forEach((node, i) => {
    if (node.kind !== "doc") {
      return;
    }
    let cx = 0;
    let cy = 0;
    let count = 0;
    for (const j of graph.neighbors[i]) {
      cx += xs[j];
      cy += ys[j];
      count += 1;
    }
    cx = count ? cx / count : 0;
    cy = count ? cy / count : 0;
    const len = Math.hypot(cx, cy);
    const push = 90;
    const angle = len > 1 ? Math.atan2(cy, cx) : i * golden;
    xs[i] = cx + Math.cos(angle) * push;
    ys[i] = cy + Math.sin(angle) * push;
  });
  return { xs, ys };
}

/** Un paso de la simulacion de fuerzas (repulsion + resortes + gravedad). */
function simulationStep(graph: Graph, xs: Float64Array, ys: Float64Array, vx: Float64Array, vy: Float64Array, alpha: number) {
  const n = graph.nodes.length;
  const repulsion = 2600;
  for (let i = 0; i < n; i += 1) {
    const qi = graph.nodes[i].charge;
    for (let j = i + 1; j < n; j += 1) {
      let dx = xs[j] - xs[i];
      let dy = ys[j] - ys[i];
      let d2 = dx * dx + dy * dy;
      if (d2 < 1e-6) {
        dx = ((i * 7 + j * 13) % 11) - 5 || 1;
        dy = ((i * 11 + j * 3) % 7) - 3 || 1;
        d2 = dx * dx + dy * dy;
      }
      const minDist = graph.nodes[i].radius + graph.nodes[j].radius + 6;
      const d = Math.sqrt(d2);
      let force = (repulsion * qi * graph.nodes[j].charge) / Math.max(d2, 36);
      if (d < minDist) {
        force += (minDist - d) * 0.6;
      }
      force *= alpha;
      const fx = (dx / d) * force;
      const fy = (dy / d) * force;
      vx[i] -= fx;
      vy[i] -= fy;
      vx[j] += fx;
      vy[j] += fy;
    }
  }
  for (const link of graph.links) {
    const dx = xs[link.b] - xs[link.a];
    const dy = ys[link.b] - ys[link.a];
    const d = Math.max(1e-3, Math.hypot(dx, dy));
    const delta = ((d - link.length) / d) * link.strength * alpha;
    const fx = dx * delta * 0.5;
    const fy = dy * delta * 0.5;
    vx[link.a] += fx;
    vy[link.a] += fy;
    vx[link.b] -= fx;
    vy[link.b] -= fy;
  }
  for (let i = 0; i < n; i += 1) {
    const gravity = graph.nodes[i].kind === "hub" ? 0.03 : 0.012;
    vx[i] -= xs[i] * gravity * alpha;
    vy[i] -= ys[i] * gravity * alpha;
    vx[i] *= 0.62;
    vy[i] *= 0.62;
    xs[i] += vx[i];
    ys[i] += vy[i];
  }
}

const SIM_TICKS = 320;
const SIM_TICKS_PER_FRAME = 3;

function useForceLayout(graph: Graph | null, reducedMotion: boolean): Layout | null {
  const [layout, setLayout] = useState<Layout | null>(null);
  useEffect(() => {
    if (!graph || graph.nodes.length === 0) {
      return;
    }
    const start = initialLayout(graph);
    const xs = Float64Array.from(start.xs);
    const ys = Float64Array.from(start.ys);
    const vx = new Float64Array(xs.length);
    const vy = new Float64Array(xs.length);
    let tick = 0;
    let frame = 0;
    const alphaAt = (t: number) => Math.max(0.02, Math.pow(1 - t / SIM_TICKS, 1.6));

    if (reducedMotion) {
      for (; tick < SIM_TICKS; tick += 1) {
        simulationStep(graph, xs, ys, vx, vy, alphaAt(tick));
      }
      frame = requestAnimationFrame(() => setLayout({ xs, ys }));
      return () => cancelAnimationFrame(frame);
    }

    const run = () => {
      for (let k = 0; k < SIM_TICKS_PER_FRAME && tick < SIM_TICKS; k += 1, tick += 1) {
        simulationStep(graph, xs, ys, vx, vy, alphaAt(tick));
      }
      setLayout({ xs: Float64Array.from(xs), ys: Float64Array.from(ys) });
      if (tick < SIM_TICKS) {
        frame = requestAnimationFrame(run);
      }
    };
    frame = requestAnimationFrame(run);
    return () => cancelAnimationFrame(frame);
  }, [graph, reducedMotion]);
  return layout;
}

type View = { k: number; tx: number; ty: number };

function fitView(layout: Layout, graph: Graph, width: number, height: number): View {
  if (!width || !height || layout.xs.length === 0) {
    return { k: 1, tx: 0, ty: 0 };
  }
  let minX = Infinity;
  let maxX = -Infinity;
  let minY = Infinity;
  let maxY = -Infinity;
  graph.nodes.forEach((node, i) => {
    const pad = node.radius + (node.kind === "chunk" ? 4 : 22);
    minX = Math.min(minX, layout.xs[i] - pad);
    maxX = Math.max(maxX, layout.xs[i] + pad);
    minY = Math.min(minY, layout.ys[i] - pad);
    maxY = Math.max(maxY, layout.ys[i] + pad);
  });
  const w = Math.max(1, maxX - minX);
  const h = Math.max(1, maxY - minY);
  // Margen horizontal en pantalla para etiquetas (tamano constante, no escalan con el zoom).
  const labelMargin = width < 520 ? width * 0.22 : Math.min(200, width * 0.32);
  const k = Math.min(2, Math.max(0.2, Math.min((width - labelMargin) / w, (height - 72) / h)));
  return { k, tx: -((minX + maxX) / 2) * k, ty: -((minY + maxY) / 2) * k };
}

type GraphViewProps = {
  data: AgentIndexMapPayload;
  highlightSource: string | null;
  highlightCluster: number | null;
  onFocusSource: (source: string | null) => void;
  reducedMotion: boolean;
};

function TopicGraph({ data, highlightSource, highlightCluster, onFocusSource, reducedMotion }: GraphViewProps) {
  const graph = useMemo(() => buildGraph(data), [data]);
  const layout = useForceLayout(graph, reducedMotion);
  const { ref: stageRef, element: stageEl, size } = useElementSize<HTMLDivElement>();
  const [userView, setUserView] = useState<View | null>(null);
  const [selected, setSelected] = useState<number | null>(null);
  const [hovered, setHovered] = useState<number | null>(null);
  const [tip, setTip] = useState<TooltipState>(null);
  const [panning, setPanning] = useState(false);
  const panRef = useRef<{ x: number; y: number; view: View; moved: boolean; node: number | null } | null>(null);
  const viewRef = useRef<View>({ k: 1, tx: 0, ty: 0 });
  const [prevGraph, setPrevGraph] = useState(graph);

  // Datos nuevos (p. ej. tras reconstruir): reinicia seleccion y encuadre.
  if (prevGraph !== graph) {
    setPrevGraph(graph);
    setSelected(null);
    setUserView(null);
    setTip(null);
  }

  const autoView = useMemo(
    () => (layout ? fitView(layout, graph, size.width, size.height) : { k: 1, tx: 0, ty: 0 }),
    [layout, graph, size.width, size.height]
  );
  const view = userView ?? autoView;

  useEffect(() => {
    viewRef.current = view;
  }, [view]);

  // Zoom con rueda (listener no pasivo para evitar el scroll de la pagina).
  useEffect(() => {
    if (!stageEl) {
      return;
    }
    const onWheel = (event: WheelEvent) => {
      event.preventDefault();
      const rect = stageEl.getBoundingClientRect();
      const px = event.clientX - rect.left - rect.width / 2;
      const py = event.clientY - rect.top - rect.height / 2;
      const current = viewRef.current;
      const factor = Math.exp(-event.deltaY * 0.0015);
      const k = Math.min(6, Math.max(0.2, current.k * factor));
      const ratio = k / current.k;
      setUserView({ k, tx: px - (px - current.tx) * ratio, ty: py - (py - current.ty) * ratio });
    };
    stageEl.addEventListener("wheel", onWheel, { passive: false });
    return () => stageEl.removeEventListener("wheel", onWheel);
  }, [stageEl]);

  const zoomBy = (factor: number) => {
    const current = viewRef.current;
    const k = Math.min(6, Math.max(0.2, current.k * factor));
    const ratio = k / current.k;
    setUserView({ k, tx: current.tx * ratio, ty: current.ty * ratio });
  };

  const localPoint = (event: { clientX: number; clientY: number }) => {
    const rect = stageEl?.getBoundingClientRect();
    return rect ? { x: event.clientX - rect.left, y: event.clientY - rect.top } : { x: 0, y: 0 };
  };

  const onStagePointerDown = (event: ReactPointerEvent<HTMLDivElement>) => {
    if (event.button !== 0) {
      return;
    }
    // El nodo se resuelve antes de capturar el puntero (luego el target es el escenario).
    const nodeEl = (event.target as Element).closest?.("[data-node]");
    const node = nodeEl ? Number(nodeEl.getAttribute("data-node")) : null;
    event.currentTarget.setPointerCapture(event.pointerId);
    panRef.current = { x: event.clientX, y: event.clientY, view: viewRef.current, moved: false, node };
  };

  const onStagePointerMove = (event: ReactPointerEvent<HTMLDivElement>) => {
    const pan = panRef.current;
    if (!pan) {
      return;
    }
    const dx = event.clientX - pan.x;
    const dy = event.clientY - pan.y;
    if (!pan.moved && Math.hypot(dx, dy) < 3) {
      return;
    }
    if (!pan.moved) {
      pan.moved = true;
      setPanning(true);
      setTip(null);
    }
    setUserView({ k: pan.view.k, tx: pan.view.tx + dx, ty: pan.view.ty + dy });
  };

  const onStagePointerUp = () => {
    const pan = panRef.current;
    panRef.current = null;
    setPanning(false);
    if (pan && !pan.moved) {
      // Clic sin arrastre: sobre un nodo lo selecciona; sobre el fondo limpia.
      if (pan.node === null || Number.isNaN(pan.node)) {
        setSelected(null);
        onFocusSource(null);
      } else {
        const idx = pan.node;
        const node = graph.nodes[idx];
        if (node) {
          const next = selected === idx ? null : idx;
          setSelected(next);
          if (next === null || node.kind === "hub") {
            onFocusSource(null);
          } else {
            onFocusSource(node.source);
          }
        }
      }
    }
  };

  const showNodeTip = (idx: number, event: ReactPointerEvent<SVGElement>) => {
    if (panRef.current?.moved) {
      return;
    }
    const node = graph.nodes[idx];
    const point = localPoint(event);
    let content: TooltipContent;
    if (node.kind === "hub" && node.clusterMeta) {
      content = { kind: "hub", cluster: node.clusterMeta };
    } else if (node.kind === "chunk" && node.chunk) {
      content = { kind: "chunk", chunk: node.chunk, cluster: data.clusters.find((c) => c.id === node.cluster) };
    } else {
      const chunkIdx = [...graph.neighbors[idx]].filter((j) => graph.nodes[j].kind === "chunk");
      const clusters = new Set(chunkIdx.map((j) => graph.nodes[j].cluster));
      content = { kind: "doc", source: node.source, chunks: chunkIdx.length, clusters: clusters.size };
    }
    setHovered(idx);
    setTip({ x: point.x, y: point.y, content });
  };

  const showEdgeTip = (link: GraphLink, event: ReactPointerEvent<SVGElement>) => {
    if (panRef.current?.moved) {
      return;
    }
    const a = graph.nodes[link.a].chunk;
    const b = graph.nodes[link.b].chunk;
    if (!a || !b) {
      return;
    }
    const point = localPoint(event);
    setTip({ x: point.x, y: point.y, content: { kind: "edge", a, b, similarity: link.similarity } });
  };

  const hideTip = () => {
    setHovered(null);
    setTip(null);
  };

  // Conjunto activo para resaltar (hover > seleccion > documento/topico externo).
  const active = useMemo(() => {
    const focus = hovered ?? selected;
    if (focus !== null && graph.nodes[focus]) {
      return new Set<number>([focus, ...graph.neighbors[focus]]);
    }
    if (highlightCluster !== null) {
      const set = new Set<number>();
      graph.nodes.forEach((node, i) => {
        if (node.cluster === highlightCluster) {
          set.add(i);
        }
      });
      return set;
    }
    if (highlightSource) {
      const key = sourceKey(highlightSource);
      const set = new Set<number>();
      graph.nodes.forEach((node, i) => {
        if (node.kind !== "hub" && sourceKey(node.source) === key) {
          set.add(i);
          for (const j of graph.neighbors[i]) {
            if (graph.nodes[j].kind === "hub") {
              set.add(j);
            }
          }
        }
      });
      return set.size > 0 ? set : null;
    }
    return null;
  }, [hovered, selected, highlightCluster, highlightSource, graph]);

  const isOn = (i: number) => !active || active.has(i);
  // Escenario angosto (movil): etiquetas de documento solo en tooltip y texto algo menor.
  const compact = size.width > 0 && size.width < 520;
  const labelPx = compact ? 0.85 : 1;

  return (
    <div
      ref={stageRef}
      className={`km-stage km-stage-grab${panning ? " is-panning" : ""}`}
      onPointerDown={onStagePointerDown}
      onPointerMove={onStagePointerMove}
      onPointerUp={onStagePointerUp}
      onPointerCancel={() => {
        panRef.current = null;
        setPanning(false);
      }}
      data-testid="km-graph"
    >
      {layout && size.width > 0 ? (
        <svg
          viewBox={`${-size.width / 2} ${-size.height / 2} ${size.width} ${size.height}`}
          role="img"
          aria-label={`Grafo de conocimiento: ${data.clusters.length} tópicos, ${data.chunks.length} fragmentos`}
        >
          <defs>
            <radialGradient id="km-hub-glow">
              <stop offset="0%" stopColor="#ffffff" stopOpacity="0.35" />
              <stop offset="100%" stopColor="#ffffff" stopOpacity="0" />
            </radialGradient>
          </defs>
          <g transform={`translate(${view.tx} ${view.ty}) scale(${view.k})`}>
            {/* Enlaces de similitud (debajo) */}
            {graph.links.map((link, i) => {
              if (link.kind !== "sim") {
                return null;
              }
              const on = isOn(link.a) && isOn(link.b);
              return (
                <line
                  key={`s${i}`}
                  className={`km-link${on ? "" : " km-is-dim"}`}
                  x1={layout.xs[link.a]}
                  y1={layout.ys[link.a]}
                  x2={layout.xs[link.b]}
                  y2={layout.ys[link.b]}
                  stroke="#94a3b8"
                  strokeOpacity={Math.min(0.75, 0.1 + link.similarity * 0.9)}
                  strokeWidth={(0.5 + link.similarity * 2) / Math.sqrt(view.k)}
                />
              );
            })}
            {graph.links.map((link, i) => {
              if (link.kind === "sim") {
                return null;
              }
              const on = isOn(link.a) && isOn(link.b);
              const color = link.kind === "hub" ? clusterColor(graph.nodes[link.a].cluster) : "#64748b";
              return (
                <line
                  key={`l${i}`}
                  className={`km-link${on ? "" : " km-is-dim"}`}
                  x1={layout.xs[link.a]}
                  y1={layout.ys[link.a]}
                  x2={layout.xs[link.b]}
                  y2={layout.ys[link.b]}
                  stroke={color}
                  strokeOpacity={link.kind === "hub" ? 0.4 : 0.35}
                  strokeWidth={1 / Math.sqrt(view.k)}
                  strokeDasharray={link.kind === "doc" ? "3 3" : undefined}
                />
              );
            })}
            {/* Zonas de hover de los enlaces de similitud */}
            {graph.links.map((link, i) =>
              link.kind === "sim" ? (
                <line
                  key={`h${i}`}
                  className="km-edge-hit"
                  x1={layout.xs[link.a]}
                  y1={layout.ys[link.a]}
                  x2={layout.xs[link.b]}
                  y2={layout.ys[link.b]}
                  strokeWidth={8 / view.k}
                  onPointerEnter={(event) => showEdgeTip(link, event)}
                  onPointerMove={(event) => showEdgeTip(link, event)}
                  onPointerLeave={hideTip}
                />
              ) : null
            )}
            {/* Nodos */}
            {graph.nodes.map((node, i) => {
              const x = layout.xs[i];
              const y = layout.ys[i];
              const on = isOn(i);
              const isSel = selected === i;
              const common = {
                "data-node": i,
                className: `km-node${on ? "" : " km-is-dim"}`,
                onPointerEnter: (event: ReactPointerEvent<SVGGElement>) => showNodeTip(i, event),
                onPointerMove: (event: ReactPointerEvent<SVGGElement>) => showNodeTip(i, event),
                onPointerLeave: hideTip,
              };
              if (node.kind === "hub") {
                const color = clusterColor(node.cluster);
                return (
                  <g key={node.id} {...common} transform={`translate(${x} ${y})`} aria-label={`Tópico ${node.label}`}>
                    <circle r={node.radius * 2.1} fill={color} fillOpacity={0.08} />
                    <circle r={node.radius} fill={color} fillOpacity={0.9} stroke={isSel ? "#ffffff" : color} strokeWidth={isSel ? 2 : 1} />
                    <circle r={node.radius} fill="url(#km-hub-glow)" />
                    <text
                      className="km-hub-label"
                      y={node.radius + 14 / view.k}
                      textAnchor="middle"
                      fill={color}
                      fontSize={(11 * labelPx) / view.k}
                      strokeWidth={3 / view.k}
                    >
                      {node.label}
                    </text>
                  </g>
                );
              }
              if (node.kind === "doc") {
                const s = node.radius;
                const linked = highlightSource !== null && sourceKey(highlightSource) === sourceKey(node.source);
                const label = node.label.length > 26 ? `${node.label.slice(0, 24)}…` : node.label;
                return (
                  <g key={node.id} {...common} transform={`translate(${x} ${y})`} aria-label={`Documento ${node.label}`}>
                    <rect
                      x={-s}
                      y={-s}
                      width={s * 2}
                      height={s * 2}
                      rx={3}
                      fill="#070b14"
                      stroke={isSel || linked ? "#00f0ff" : "#94a3b8"}
                      strokeWidth={isSel || linked ? 2 : 1.4}
                    />
                    <path d={`M${-s / 2} ${-s / 3}h${s}M${-s / 2} 0h${s}M${-s / 2} ${s / 3}h${s * 0.6}`} stroke="#94a3b8" strokeWidth={1} />
                    {compact && !(isSel || linked) ? null : (
                      <text className="km-doc-label" y={s + 13 / view.k} textAnchor="middle" fontSize={10 / view.k} strokeWidth={3 / view.k}>
                        {label}
                      </text>
                    )}
                  </g>
                );
              }
              const color = clusterColor(node.cluster);
              return (
                <g key={node.id} {...common} transform={`translate(${x} ${y})`}>
                  <circle r={node.radius + 5} fill="transparent" />
                  <circle
                    r={isSel || hovered === i ? node.radius + 1.5 : node.radius}
                    fill={color}
                    stroke={isSel ? "#ffffff" : "#070b14"}
                    strokeWidth={isSel ? 1.6 : 1}
                  />
                </g>
              );
            })}
          </g>
        </svg>
      ) : (
        <div className="km-skeleton" aria-hidden="true">
          <span />
        </div>
      )}

      <div className="km-controls" onPointerDown={(event) => event.stopPropagation()} onPointerUp={(event) => event.stopPropagation()}>
        <button type="button" className="km-icon-btn" onClick={() => zoomBy(1.25)} aria-label="Acercar" title="Acercar">
          <i className="pi pi-plus" aria-hidden="true" />
        </button>
        <button type="button" className="km-icon-btn" onClick={() => zoomBy(0.8)} aria-label="Alejar" title="Alejar">
          <i className="pi pi-minus" aria-hidden="true" />
        </button>
        <button
          type="button"
          className="km-icon-btn"
          onClick={() => {
            setUserView(null);
            setSelected(null);
            onFocusSource(null);
          }}
          aria-label="Reencuadrar y limpiar selección"
          title="Reencuadrar"
        >
          <i className="pi pi-expand" aria-hidden="true" />
        </button>
      </div>
      <p className="km-hint">Rueda: zoom · Arrastra: mover · Clic: resaltar vecinos</p>
      {tip ? <TooltipCard tip={tip} width={size.width} height={size.height} /> : null}
    </div>
  );
}

/* =====================================================================
   Vista 3D (canvas)
   ===================================================================== */

type Projected = { x: number; y: number; depth: number; scale: number; index: number };

function hexToRgb(hex: string): [number, number, number] {
  const value = parseInt(hex.slice(1), 16);
  return [(value >> 16) & 255, (value >> 8) & 255, value & 255];
}

type CloudProps = GraphViewProps & { axisPrefix: string };

function VectorCloud({ data, highlightSource, highlightCluster, onFocusSource, reducedMotion, axisPrefix }: CloudProps) {
  const { ref: stageRef, element: stageEl, size } = useElementSize<HTMLDivElement>();
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const [tip, setTip] = useState<TooltipState>(null);
  const [dragging, setDragging] = useState(false);
  const state = useRef({
    yaw: -0.6,
    pitch: 0.35,
    hover: -1,
    inside: false,
    drag: null as null | { x: number; y: number; yaw: number; pitch: number; moved: boolean },
    projected: [] as Projected[],
    highlightSource: null as string | null,
    highlightCluster: null as number | null,
  });

  useEffect(() => {
    state.current.highlightSource = highlightSource;
    state.current.highlightCluster = highlightCluster;
  }, [highlightSource, highlightCluster]);

  const chunkIndex = useMemo(() => {
    const map = new Map<string, number>();
    data.chunks.forEach((chunk, i) => map.set(chunk.id, i));
    return map;
  }, [data]);

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas || !size.width || !size.height) {
      return;
    }
    const ctx = canvas.getContext("2d");
    if (!ctx) {
      return;
    }
    const dpr = Math.min(2, window.devicePixelRatio || 1);
    canvas.width = Math.round(size.width * dpr);
    canvas.height = Math.round(size.height * dpr);
    const colors = data.chunks.map((chunk) => hexToRgb(clusterColor(chunk.cluster)));
    const edges = data.edges
      .map((edge) => ({ a: chunkIndex.get(edge.source), b: chunkIndex.get(edge.target), s: edge.similarity }))
      .filter((edge): edge is { a: number; b: number; s: number } => edge.a !== undefined && edge.b !== undefined);
    const camera = 3.6;
    let frame = 0;

    const project = (x: number, y: number, z: number, yaw: number, pitch: number, scale: number, cx: number, cy: number) => {
      const cosY = Math.cos(yaw);
      const sinY = Math.sin(yaw);
      const x1 = x * cosY - z * sinY;
      const z1 = x * sinY + z * cosY;
      const cosP = Math.cos(pitch);
      const sinP = Math.sin(pitch);
      const y2 = y * cosP - z1 * sinP;
      const z2 = y * sinP + z1 * cosP;
      const persp = camera / (camera - z2);
      return { x: cx + x1 * scale * persp, y: cy - y2 * scale * persp, depth: z2, scale: persp };
    };

    const draw = () => {
      const s = state.current;
      if (!reducedMotion && !s.inside && !s.drag) {
        s.yaw += 0.0035;
      }
      const w = size.width;
      const h = size.height;
      const cx = w / 2;
      const cy = h / 2 + 6;
      const scale = Math.min(w, h) * 0.3;
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      ctx.clearRect(0, 0, w, h);

      // Grilla del piso
      ctx.lineWidth = 1;
      ctx.strokeStyle = "rgba(148, 163, 184, 0.09)";
      const floor = -1.2;
      for (let t = -1.2; t <= 1.2001; t += 0.4) {
        const a = project(t, floor, -1.2, s.yaw, s.pitch, scale, cx, cy);
        const b = project(t, floor, 1.2, s.yaw, s.pitch, scale, cx, cy);
        const c = project(-1.2, floor, t, s.yaw, s.pitch, scale, cx, cy);
        const d = project(1.2, floor, t, s.yaw, s.pitch, scale, cx, cy);
        ctx.beginPath();
        ctx.moveTo(a.x, a.y);
        ctx.lineTo(b.x, b.y);
        ctx.moveTo(c.x, c.y);
        ctx.lineTo(d.x, d.y);
        ctx.stroke();
      }

      // Ejes
      const origin = project(0, 0, 0, s.yaw, s.pitch, scale, cx, cy);
      const axes: Array<[number, number, number, string, string]> = [
        [1.35, 0, 0, `${axisPrefix} 1`, "rgba(0, 240, 255, 0.55)"],
        [0, 1.35, 0, `${axisPrefix} 2`, "rgba(139, 92, 246, 0.6)"],
        [0, 0, 1.35, `${axisPrefix} 3`, "rgba(16, 185, 129, 0.55)"],
      ];
      ctx.font = "10px ui-monospace, SFMono-Regular, Consolas, monospace";
      for (const [ax, ay, az, label, color] of axes) {
        const end = project(ax, ay, az, s.yaw, s.pitch, scale, cx, cy);
        ctx.strokeStyle = color;
        ctx.setLineDash([3, 4]);
        ctx.beginPath();
        ctx.moveTo(origin.x, origin.y);
        ctx.lineTo(end.x, end.y);
        ctx.stroke();
        ctx.setLineDash([]);
        ctx.fillStyle = color;
        ctx.fillText(label, end.x + 4, end.y - 4);
      }

      const projected: Projected[] = data.chunks.map((chunk, index) => ({
        ...project(chunk.x, chunk.y, chunk.z, s.yaw, s.pitch, scale, cx, cy),
        index,
      }));
      s.projected = projected;

      const key = s.highlightSource ? sourceKey(s.highlightSource) : "";
      const isActive = (i: number) => {
        if (s.hover >= 0) {
          return i === s.hover || edges.some((e) => (e.a === s.hover && e.b === i) || (e.b === s.hover && e.a === i));
        }
        if (s.highlightCluster !== null) {
          return data.chunks[i].cluster === s.highlightCluster;
        }
        if (key) {
          return sourceKey(data.chunks[i].source) === key;
        }
        return true;
      };
      const anyFocus = s.hover >= 0 || s.highlightCluster !== null || Boolean(key);

      // Enlaces de vecinos mas cercanos
      for (const edge of edges) {
        const a = projected[edge.a];
        const b = projected[edge.b];
        const on = !anyFocus || (isActive(edge.a) && isActive(edge.b));
        ctx.strokeStyle = `rgba(148, 163, 184, ${(on ? 0.08 + edge.s * 0.5 : 0.03).toFixed(3)})`;
        ctx.lineWidth = on ? 0.6 + edge.s * 1.4 : 0.5;
        ctx.beginPath();
        ctx.moveTo(a.x, a.y);
        ctx.lineTo(b.x, b.y);
        ctx.stroke();
      }

      // Puntos (de atras hacia adelante)
      const order = [...projected].sort((p, q) => p.depth - q.depth);
      for (const p of order) {
        const [r, g, b] = colors[p.index];
        const on = !anyFocus || isActive(p.index);
        const depthAlpha = 0.55 + 0.45 * Math.min(1, Math.max(0, (p.depth + 1.4) / 2.8));
        const alpha = on ? depthAlpha : 0.12;
        const radius = (p.index === s.hover ? 6.5 : on && anyFocus ? 5 : 4) * p.scale;
        if (on) {
          ctx.fillStyle = `rgba(${r}, ${g}, ${b}, ${(alpha * 0.18).toFixed(3)})`;
          ctx.beginPath();
          ctx.arc(p.x, p.y, radius * 2.4, 0, Math.PI * 2);
          ctx.fill();
        }
        ctx.fillStyle = `rgba(${r}, ${g}, ${b}, ${alpha.toFixed(3)})`;
        ctx.beginPath();
        ctx.arc(p.x, p.y, radius, 0, Math.PI * 2);
        ctx.fill();
        if (p.index === s.hover) {
          ctx.strokeStyle = "rgba(255, 255, 255, 0.9)";
          ctx.lineWidth = 1.5;
          ctx.stroke();
        }
      }

      if (!reducedMotion || s.drag || s.inside) {
        frame = requestAnimationFrame(draw);
      }
    };

    // Con movimiento reducido se dibuja bajo demanda (arrastre / hover).
    const kick = () => {
      cancelAnimationFrame(frame);
      frame = requestAnimationFrame(draw);
    };
    canvas.addEventListener("km-redraw", kick);
    frame = requestAnimationFrame(draw);
    return () => {
      cancelAnimationFrame(frame);
      canvas.removeEventListener("km-redraw", kick);
    };
  }, [data, chunkIndex, size.width, size.height, reducedMotion, axisPrefix]);

  // Redibuja si cambia el resaltado externo con movimiento reducido.
  useEffect(() => {
    canvasRef.current?.dispatchEvent(new Event("km-redraw"));
  }, [highlightSource, highlightCluster]);

  const hitTest = (x: number, y: number): number => {
    let best = -1;
    let bestDist = 14;
    for (const p of state.current.projected) {
      const d = Math.hypot(p.x - x, p.y - y);
      if (d < bestDist) {
        bestDist = d;
        best = p.index;
      }
    }
    return best;
  };

  const local = (event: ReactPointerEvent<HTMLElement>) => {
    const rect = stageEl?.getBoundingClientRect();
    return rect ? { x: event.clientX - rect.left, y: event.clientY - rect.top } : { x: 0, y: 0 };
  };

  const onPointerDown = (event: ReactPointerEvent<HTMLDivElement>) => {
    if (event.button !== 0) {
      return;
    }
    event.currentTarget.setPointerCapture(event.pointerId);
    const s = state.current;
    s.drag = { x: event.clientX, y: event.clientY, yaw: s.yaw, pitch: s.pitch, moved: false };
  };

  const onPointerMove = (event: ReactPointerEvent<HTMLDivElement>) => {
    const s = state.current;
    s.inside = true;
    if (s.drag) {
      const dx = event.clientX - s.drag.x;
      const dy = event.clientY - s.drag.y;
      if (!s.drag.moved && Math.hypot(dx, dy) > 3) {
        s.drag.moved = true;
        setDragging(true);
        s.hover = -1;
        setTip(null);
      }
      if (s.drag.moved) {
        s.yaw = s.drag.yaw + dx * 0.008;
        s.pitch = Math.max(-1.3, Math.min(1.3, s.drag.pitch + dy * 0.008));
      }
      canvasRef.current?.dispatchEvent(new Event("km-redraw"));
      return;
    }
    const point = local(event);
    const hit = hitTest(point.x, point.y);
    s.hover = hit;
    canvasRef.current?.dispatchEvent(new Event("km-redraw"));
    if (hit >= 0) {
      const chunk = data.chunks[hit];
      setTip({ x: point.x, y: point.y, content: { kind: "chunk", chunk, cluster: data.clusters.find((c) => c.id === chunk.cluster) } });
    } else {
      setTip(null);
    }
  };

  const onPointerUp = (event: ReactPointerEvent<HTMLDivElement>) => {
    const s = state.current;
    const drag = s.drag;
    s.drag = null;
    setDragging(false);
    if (drag && !drag.moved) {
      const point = local(event);
      const hit = hitTest(point.x, point.y);
      onFocusSource(hit >= 0 ? data.chunks[hit].source : null);
    }
  };

  const onPointerLeave = () => {
    const s = state.current;
    s.inside = false;
    s.hover = -1;
    setTip(null);
    canvasRef.current?.dispatchEvent(new Event("km-redraw"));
  };

  return (
    <div
      ref={stageRef}
      className={`km-stage km-stage-grab${dragging ? " is-panning" : ""}`}
      onPointerDown={onPointerDown}
      onPointerMove={onPointerMove}
      onPointerUp={onPointerUp}
      onPointerLeave={onPointerLeave}
      onPointerCancel={() => {
        state.current.drag = null;
        setDragging(false);
      }}
      data-testid="km-3d"
    >
      <canvas
        ref={canvasRef}
        role="img"
        aria-label={`Nube 3D de ${data.chunks.length} fragmentos proyectados con ${axisPrefix}`}
      />
      <p className="km-hint">
        Arrastra: rotar · Hover: detalle{reducedMotion ? "" : " · Rota sola (pausa al pasar el cursor)"}
      </p>
      {tip ? <TooltipCard tip={tip} width={size.width} height={size.height} /> : null}
    </div>
  );
}

/* =====================================================================
   Tarjeta contenedora
   ===================================================================== */

export type KnowledgeMapProps = {
  data: AgentIndexMapPayload | null;
  loading: boolean;
  error: string;
  onRetry: () => void;
  highlightSource: string | null;
  onFocusSource: (source: string | null) => void;
  className?: string;
  /** Textos del encabezado: el mapa tambien dibuja la memoria del agente (sin dimensiones ni backend). */
  title?: string;
  subtitle?: string;
  itemLabel?: string;
};

/* ---------- Vista global por temas ---------- */

type TopicSummary = {
  cluster: AgentIndexMapCluster;
  share: number;
  docs: Array<{ source: string; chunks: number }>;
  example: AgentIndexMapChunk | null;
  related: Array<{ cluster: AgentIndexMapCluster; links: number }>;
};

function topicTitle(label: string): string {
  const text = label.split("·").map((part) => part.trim()).filter(Boolean).join(", ");
  return text ? text.charAt(0).toUpperCase() + text.slice(1) : label;
}

function summarizeTopics(data: AgentIndexMapPayload): TopicSummary[] {
  const total = data.chunks.length || 1;
  const byId = new Map(data.chunks.map((chunk) => [chunk.id, chunk]));
  const clusterById = new Map(data.clusters.map((cluster) => [cluster.id, cluster]));
  const links = new Map<string, number>();
  for (const edge of data.edges) {
    const a = byId.get(edge.source);
    const b = byId.get(edge.target);
    if (!a || !b || a.cluster === b.cluster) {
      continue;
    }
    const key = [Math.min(a.cluster, b.cluster), Math.max(a.cluster, b.cluster)].join(":");
    links.set(key, (links.get(key) ?? 0) + 1);
  }
  return data.clusters
    .map((cluster) => {
      const chunks = data.chunks.filter((chunk) => chunk.cluster === cluster.id).sort((a, b) => a.position - b.position);
      const docCounts = new Map<string, number>();
      for (const chunk of chunks) {
        docCounts.set(chunk.source, (docCounts.get(chunk.source) ?? 0) + 1);
      }
      const related = [...links.entries()]
        .map(([key, count]) => {
          const [a, b] = key.split(":").map(Number);
          const other = a === cluster.id ? b : b === cluster.id ? a : null;
          const otherCluster = other === null ? undefined : clusterById.get(other);
          return otherCluster ? { cluster: otherCluster, links: count } : null;
        })
        .filter((item): item is { cluster: AgentIndexMapCluster; links: number } => item !== null)
        .sort((a, b) => b.links - a.links);
      return {
        cluster,
        share: chunks.length / total,
        docs: [...docCounts.entries()].map(([source, count]) => ({ source, chunks: count })).sort((a, b) => b.chunks - a.chunks),
        example: chunks[0] ?? null,
        related,
      };
    })
    .sort((a, b) => b.share - a.share);
}

function TopicOverview({
  data,
  highlightSource,
  onFocusSource,
  onShowInGraph,
}: {
  data: AgentIndexMapPayload;
  highlightSource: string | null;
  onFocusSource: (source: string | null) => void;
  onShowInGraph: (cluster: number) => void;
}) {
  const topics = useMemo(() => summarizeTopics(data), [data]);
  const pct = (value: number) => `${Math.round(value * 100)}%`;
  const highlightKey = sourceKey(highlightSource);

  return (
    <div className="km-stage km-stage--topics">
      <div className="km-topics">
        <div className="km-topics-overview">
          <p className="km-topics-lead">
            El conocimiento del agente se reparte en <strong>{topics.length} tema{topics.length === 1 ? "" : "s"}</strong>. Cada barra es la parte del
            índice que ocupa ese tema.
          </p>
          <div className="km-share-bar" role="img" aria-label={topics.map((topic) => `${topicTitle(topic.cluster.label)}: ${pct(topic.share)}`).join("; ")}>
            {topics.map((topic) => (
              <span
                key={topic.cluster.id}
                style={{ flexGrow: Math.max(topic.share, 0.02), background: clusterColor(topic.cluster.id) }}
                title={`${topicTitle(topic.cluster.label)} · ${pct(topic.share)}`}
              />
            ))}
          </div>
        </div>

        <ol className="km-topic-list">
          {topics.map((topic) => {
            const color = clusterColor(topic.cluster.id);
            return (
              <li key={topic.cluster.id} className="km-topic" style={{ ["--km-topic-color" as string]: color }}>
                <header className="km-topic-head">
                  <span className="km-swatch km-swatch--hub" style={{ background: color }} aria-hidden="true" />
                  <h3>{topicTitle(topic.cluster.label)}</h3>
                  <span className="km-topic-share">
                    <strong>{pct(topic.share)}</strong> · {topic.cluster.size} fragmento{topic.cluster.size === 1 ? "" : "s"}
                  </span>
                </header>
                <div className="km-topic-meter" aria-hidden="true">
                  <span style={{ width: pct(topic.share), background: color }} />
                </div>

                <div className="km-topic-body">
                  <div className="km-topic-col">
                    <span className="km-topic-label">Palabras clave</span>
                    <div className="km-tip-terms">
                      {topic.cluster.terms.map((term) => (
                        <span className="km-term" key={term}>
                          {term}
                        </span>
                      ))}
                    </div>
                  </div>
                  <div className="km-topic-col">
                    <span className="km-topic-label">Sale de</span>
                    <ul className="km-topic-docs">
                      {topic.docs.map((doc) => (
                        <li key={doc.source}>
                          <button
                            type="button"
                            className={sourceKey(doc.source) === highlightKey && highlightKey ? "is-active" : undefined}
                            onClick={() => onFocusSource(sourceKey(doc.source) === highlightKey ? null : doc.source)}
                            title="Resaltar el documento en la lista"
                          >
                            <i className="pi pi-file" aria-hidden="true" />
                            <span>{doc.source}</span>
                            <em>{doc.chunks}</em>
                          </button>
                        </li>
                      ))}
                    </ul>
                  </div>
                </div>

                {topic.example ? (
                  <blockquote className="km-topic-example">
                    <span className="km-topic-label">Ejemplo</span>
                    {topic.example.preview}
                  </blockquote>
                ) : null}

                <footer className="km-topic-foot">
                  {topic.related.length > 0 ? (
                    <span className="km-topic-related">
                      Se conecta con:
                      {topic.related.slice(0, 3).map((item) => (
                        <span key={item.cluster.id} className="km-topic-chip">
                          <span className="km-swatch" style={{ background: clusterColor(item.cluster.id) }} aria-hidden="true" />
                          {topicTitle(item.cluster.label)}
                          <em>{item.links}</em>
                        </span>
                      ))}
                    </span>
                  ) : (
                    <span className="km-topic-related">Tema independiente: no comparte enlaces con otros temas.</span>
                  )}
                  <button type="button" className="ds-btn ds-btn--ghost ds-btn--sm" onClick={() => onShowInGraph(topic.cluster.id)}>
                    <i className="pi pi-share-alt" aria-hidden="true" /> Ver en el grafo
                  </button>
                </footer>
              </li>
            );
          })}
        </ol>
      </div>
    </div>
  );
}

type Mode = "topics" | "graph" | "3d";

export function KnowledgeMap({ data, loading, error, onRetry, highlightSource, onFocusSource, className, title, subtitle, itemLabel }: KnowledgeMapProps) {
  const [mode, setMode] = useState<Mode>("graph");
  const [legendCluster, setLegendCluster] = useState<number | null>(null);
  // Tema fijado desde la vista "Temas" con "Ver en el grafo"; el hover de la leyenda tiene prioridad.
  const [pinnedCluster, setPinnedCluster] = useState<number | null>(null);
  const focusCluster = legendCluster ?? pinnedCluster;
  const changeMode = (next: Mode) => {
    setPinnedCluster(null);
    setMode(next);
  };
  const reducedMotion = useReducedMotion();

  const hasData = Boolean(data && data.total_chunks > 0 && data.chunks.length > 0);
  const projectionName = data?.projection?.startsWith("pca") ? "PCA" : "SVD";
  const backendName = data?.backend ? BACKEND_NAMES[data.backend] ?? data.backend.toUpperCase() : "—";

  let stage: ReactNode;
  if (loading && !data) {
    stage = (
      <div className="km-stage" aria-busy="true">
        <div className="km-skeleton" aria-hidden="true">
          <span />
        </div>
        <p className="km-hint">Calculando el mapa del índice…</p>
      </div>
    );
  } else if (error && !data) {
    stage = (
      <div className="km-stage">
        <div className="km-state km-state--error" role="alert">
          <span className="km-state-icon" aria-hidden="true">
            <i className="pi pi-exclamation-triangle" />
          </span>
          <h3>No se pudo cargar el mapa</h3>
          <p>{error}</p>
          <button type="button" className="ds-btn ds-btn--outline ds-btn--sm" onClick={onRetry}>
            <i className="pi pi-refresh" aria-hidden="true" />
            Reintentar
          </button>
        </div>
      </div>
    );
  } else if (!hasData || !data) {
    stage = (
      <div className="km-stage">
        <div className="km-state">
          <span className="km-state-icon" aria-hidden="true">
            <i className="pi pi-share-alt" />
          </span>
          <h3>Reconstruye el índice para ver el mapa</h3>
          <p>{data?.reason || "El agente todavía no tiene fragmentos indexados. Sube documentos y reconstruye el índice."}</p>
        </div>
      </div>
    );
  } else if (mode === "topics") {
    stage = (
      <TopicOverview
        data={data}
        highlightSource={highlightSource}
        onFocusSource={onFocusSource}
        onShowInGraph={(cluster) => {
          setMode("graph");
          setPinnedCluster(cluster);
        }}
      />
    );
  } else if (mode === "graph") {
    stage = (
      <TopicGraph
        data={data}
        highlightSource={highlightSource}
        highlightCluster={focusCluster}
        onFocusSource={onFocusSource}
        reducedMotion={reducedMotion}
      />
    );
  } else {
    stage = (
      <VectorCloud
        data={data}
        highlightSource={highlightSource}
        highlightCluster={focusCluster}
        onFocusSource={onFocusSource}
        reducedMotion={reducedMotion}
        axisPrefix={projectionName}
      />
    );
  }

  return (
    <section className={`ds-panel km-card${className ? ` ${className}` : ""}`} aria-label={title ?? "Mapa de conocimiento del índice"}>
      <header className="km-head">
        <div className="km-title">
          <span className="km-title-icon" aria-hidden="true">
            <i className="pi pi-sitemap" />
          </span>
          <div>
            <h2>{title ?? "Mapa de conocimiento"}</h2>
            <p>{subtitle ?? "Lo que el agente tiene en memoria, agrupado por tópico."}</p>
          </div>
        </div>
        <div className="km-seg" role="group" aria-label="Tipo de visualización">
          <button type="button" aria-pressed={mode === "topics"} onClick={() => changeMode("topics")}>
            <i className="pi pi-th-large" aria-hidden="true" />
            Temas
          </button>
          <button type="button" aria-pressed={mode === "graph"} onClick={() => changeMode("graph")}>
            <i className="pi pi-share-alt" aria-hidden="true" />
            Grafo por tópico
          </button>
          <button type="button" aria-pressed={mode === "3d"} onClick={() => changeMode("3d")}>
            <i className="pi pi-box" aria-hidden="true" />
            Vista 3D
          </button>
        </div>
      </header>

      <ul className="km-stats" aria-label="Estadísticas del índice">
        <li className="km-stat">
          {itemLabel ?? "Fragmentos"} <strong>{data ? nf.format(data.total_chunks) : "—"}</strong>
        </li>
        <li className="km-stat">
          Tópicos <strong>{data ? nf.format(data.clusters.length) : "—"}</strong>
        </li>
        <li className="km-stat">
          Enlaces <strong>{data ? nf.format(data.edges.length) : "—"}</strong>
        </li>
        {data?.backend ? (
          <>
            <li className="km-stat">
              Dimensiones <strong>{data.dimensions ? nf.format(data.dimensions) : "—"}</strong>
            </li>
            <li className="km-stat">
              Backend <strong>{backendName}</strong>
            </li>
          </>
        ) : null}
        {loading && data ? (
          <li className="km-stat" aria-live="polite">
            <i className="pi pi-spin pi-spinner" aria-hidden="true" /> Actualizando
          </li>
        ) : null}
      </ul>

      {stage}

      {hasData && data ? (
        <div className="km-legend" aria-label="Leyenda de tópicos">
          {data.clusters.map((cluster) => (
            <button
              type="button"
              key={cluster.id}
              className="km-legend-item"
              title={cluster.terms.join(", ")}
              onPointerEnter={() => setLegendCluster(cluster.id)}
              onPointerLeave={() => setLegendCluster(null)}
              onFocus={() => setLegendCluster(cluster.id)}
              onBlur={() => setLegendCluster(null)}
            >
              <span className="km-swatch" style={{ background: clusterColor(cluster.id) }} aria-hidden="true" />
              <span>{cluster.label}</span>
              <em>{cluster.size}</em>
            </button>
          ))}
          {mode === "graph" ? (
            <span className="km-legend-kinds" aria-hidden="true">
              <span>
                <span className="km-swatch km-swatch--hub" style={{ background: "#94a3b8" }} /> Tópico
              </span>
              <span>
                <span className="km-swatch km-swatch--chunk" /> Fragmento
              </span>
              <span>
                <span className="km-swatch km-swatch--doc" /> Documento
              </span>
            </span>
          ) : null}
        </div>
      ) : null}

      <p className="km-caption">
        <i className="pi pi-info-circle" aria-hidden="true" />
        {mode === "topics"
          ? "Los temas se agrupan con KMeans sobre los vectores del índice. “Se conecta con” cuenta los enlaces de similitud entre fragmentos de temas distintos."
          : `Proyección 3D de los vectores reales del índice (${projectionName}). Los tópicos se agrupan con KMeans sobre los mismos vectores.`}
      </p>
    </section>
  );
}
