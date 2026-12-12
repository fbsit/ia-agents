"use client";

import { type CSSProperties, type DragEvent, type PointerEvent as ReactPointerEvent, useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import "./flow-provider.css";
import {
  NODE_H,
  NODE_W,
  STATUS_LABEL,
  type FlowEdge,
  type FlowGraph,
  type FlowNode,
  type NodeRunStatus,
  edgePath,
  formatMs,
  hasInput,
  hasOutputs,
  inputPort,
  metaFor,
  newId,
  outputPort,
  reaches,
  snap,
} from "./flow-model";

export type CanvasSelection = { kind: "node" | "edge"; id: string } | null;

export type NodeVisualState = {
  status: NodeRunStatus;
  durationMs?: number;
  attempts?: number;
  pinned?: boolean;
};

type View = { x: number; y: number; k: number };

type Interaction =
  | { mode: "pan"; startX: number; startY: number; viewX: number; viewY: number }
  | { mode: "drag"; nodeId: string; offsetX: number; offsetY: number; moved: boolean }
  | { mode: "connect"; source: string; handle?: "true" | "false" }
  | null;

type Props = {
  graph: FlowGraph;
  onGraphChange: (graph: FlowGraph) => void;
  selection: CanvasSelection;
  onSelect: (selection: CanvasSelection) => void;
  onDelete: (selection: NonNullable<CanvasSelection>) => void;
  onDropItem: (payload: string, position: { x: number; y: number }) => void;
  describeNode: (node: FlowNode) => string;
  nodeStates: Record<string, NodeVisualState>;
  takenEdgeIds: Set<string>;
  cursorNodeId: string | null;
  readOnly: boolean;
  fitKey: number;
  onNotice: (message: string) => void;
  /** Fase 25: color del proveedor de tienda de un flujo de compra (acento sutil en los nodos commerce.stage). */
  providerColor?: string | null;
};

const MIN_ZOOM = 0.3;
const MAX_ZOOM = 2;

function clampZoom(value: number): number {
  return Math.min(MAX_ZOOM, Math.max(MIN_ZOOM, value));
}

export function FlowCanvas({
  graph,
  onGraphChange,
  selection,
  onSelect,
  onDelete,
  onDropItem,
  describeNode,
  nodeStates,
  takenEdgeIds,
  cursorNodeId,
  readOnly,
  fitKey,
  onNotice,
  providerColor,
}: Props) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const [view, setView] = useState<View>({ x: 40, y: 40, k: 1 });
  const [interaction, setInteraction] = useState<Interaction>(null);
  const [pointer, setPointer] = useState<{ x: number; y: number } | null>(null);
  const viewRef = useRef(view);
  const graphRef = useRef(graph);
  useLayoutEffect(() => {
    viewRef.current = view;
    graphRef.current = graph;
  });

  const toWorld = useCallback((clientX: number, clientY: number) => {
    const rect = containerRef.current?.getBoundingClientRect();
    const current = viewRef.current;
    if (!rect) {
      return { x: 0, y: 0 };
    }
    return { x: (clientX - rect.left - current.x) / current.k, y: (clientY - rect.top - current.y) / current.k };
  }, []);

  const fitToView = useCallback(() => {
    const element = containerRef.current;
    const nodes = graphRef.current.nodes;
    if (!element) {
      return;
    }
    const width = element.clientWidth;
    const height = element.clientHeight;
    if (nodes.length === 0) {
      setView({ x: 40, y: 40, k: 1 });
      return;
    }
    const minX = Math.min(...nodes.map((node) => node.position.x));
    const minY = Math.min(...nodes.map((node) => node.position.y));
    const maxX = Math.max(...nodes.map((node) => node.position.x + NODE_W));
    const maxY = Math.max(...nodes.map((node) => node.position.y + NODE_H));
    const pad = 40;
    const k = clampZoom(Math.min(1.1, (width - pad * 2) / Math.max(1, maxX - minX), (height - pad * 2 - 40) / Math.max(1, maxY - minY)));
    setView({
      k,
      x: (width - (maxX - minX) * k) / 2 - minX * k,
      y: (height - 40 - (maxY - minY) * k) / 2 - minY * k,
    });
  }, []);

  useEffect(() => {
    const frame = window.requestAnimationFrame(fitToView);
    return () => window.cancelAnimationFrame(frame);
  }, [fitKey, fitToView]);

  // Zoom con la rueda (listener no pasivo para poder evitar el scroll de la pagina).
  useEffect(() => {
    const element = containerRef.current;
    if (!element) {
      return undefined;
    }
    const handleWheel = (event: WheelEvent) => {
      event.preventDefault();
      const rect = element.getBoundingClientRect();
      const current = viewRef.current;
      const factor = Math.exp(-event.deltaY * 0.0015);
      const k = clampZoom(current.k * factor);
      const px = event.clientX - rect.left;
      const py = event.clientY - rect.top;
      setView({ k, x: px - ((px - current.x) / current.k) * k, y: py - ((py - current.y) / current.k) * k });
    };
    element.addEventListener("wheel", handleWheel, { passive: false });
    return () => element.removeEventListener("wheel", handleWheel);
  }, []);

  // Tecla Supr / Retroceso borra la seleccion (fuera de campos de texto).
  useEffect(() => {
    if (readOnly) {
      return undefined;
    }
    const handleKey = (event: KeyboardEvent) => {
      if (event.key !== "Delete" && event.key !== "Backspace") {
        return;
      }
      const target = event.target as HTMLElement | null;
      if (target && (target.closest("input, textarea, select, [contenteditable='true']") || target.isContentEditable)) {
        return;
      }
      if (selection) {
        event.preventDefault();
        onDelete(selection);
      }
    };
    window.addEventListener("keydown", handleKey);
    return () => window.removeEventListener("keydown", handleKey);
  }, [onDelete, readOnly, selection]);

  const zoomBy = (factor: number) => {
    const element = containerRef.current;
    const current = viewRef.current;
    const width = element?.clientWidth ?? 0;
    const height = element?.clientHeight ?? 0;
    const k = clampZoom(current.k * factor);
    const cx = width / 2;
    const cy = height / 2;
    setView({ k, x: cx - ((cx - current.x) / current.k) * k, y: cy - ((cy - current.y) / current.k) * k });
  };

  const resetZoom = () => {
    const element = containerRef.current;
    const current = viewRef.current;
    const cx = (element?.clientWidth ?? 0) / 2;
    const cy = (element?.clientHeight ?? 0) / 2;
    setView({ k: 1, x: cx - ((cx - current.x) / current.k), y: cy - ((cy - current.y) / current.k) });
  };

  /* ---------------- Interacciones con puntero ---------------- */

  const handleBackgroundDown = (event: ReactPointerEvent<HTMLDivElement>) => {
    if (event.button !== 0) {
      return;
    }
    const target = event.target as HTMLElement;
    if (target.closest(".fl-node, .fl-canvas-controls, .fl-canvas-bar, .fl-edge-hit")) {
      return;
    }
    containerRef.current?.setPointerCapture(event.pointerId);
    setInteraction({ mode: "pan", startX: event.clientX, startY: event.clientY, viewX: view.x, viewY: view.y });
    onSelect(null);
  };

  const handleNodeDown = (event: ReactPointerEvent<HTMLDivElement>, node: FlowNode) => {
    if (event.button !== 0) {
      return;
    }
    event.stopPropagation();
    onSelect({ kind: "node", id: node.id });
    if (readOnly) {
      return;
    }
    const world = toWorld(event.clientX, event.clientY);
    containerRef.current?.setPointerCapture(event.pointerId);
    setInteraction({ mode: "drag", nodeId: node.id, offsetX: world.x - node.position.x, offsetY: world.y - node.position.y, moved: false });
  };

  const handlePortDown = (event: ReactPointerEvent<HTMLSpanElement>, node: FlowNode, handle?: "true" | "false") => {
    if (event.button !== 0 || readOnly) {
      return;
    }
    event.stopPropagation();
    containerRef.current?.setPointerCapture(event.pointerId);
    setPointer(toWorld(event.clientX, event.clientY));
    setInteraction({ mode: "connect", source: node.id, handle });
  };

  const handleMove = (event: ReactPointerEvent<HTMLDivElement>) => {
    const world = toWorld(event.clientX, event.clientY);
    setPointer(world);
    if (!interaction) {
      return;
    }
    if (interaction.mode === "pan") {
      setView((current) => ({ ...current, x: interaction.viewX + event.clientX - interaction.startX, y: interaction.viewY + event.clientY - interaction.startY }));
      return;
    }
    if (interaction.mode === "drag") {
      const x = snap(world.x - interaction.offsetX);
      const y = snap(world.y - interaction.offsetY);
      const node = graph.nodes.find((item) => item.id === interaction.nodeId);
      if (node && (node.position.x !== x || node.position.y !== y)) {
        if (!interaction.moved) {
          setInteraction({ ...interaction, moved: true });
        }
        onGraphChange({
          ...graph,
          nodes: graph.nodes.map((item) => (item.id === interaction.nodeId ? { ...item, position: { x, y } } : item)),
        });
      }
    }
  };

  const tryConnect = (source: string, target: string, handle?: "true" | "false") => {
    const sourceNode = graph.nodes.find((node) => node.id === source);
    const targetNode = graph.nodes.find((node) => node.id === target);
    if (!sourceNode || !targetNode || source === target) {
      return;
    }
    if (!hasInput(targetNode.type)) {
      onNotice("Un disparador no puede recibir conexiones.");
      return;
    }
    if (graph.edges.some((edge) => edge.source === source && edge.target === target && (edge.sourceHandle ?? null) === (handle ?? null))) {
      return;
    }
    if (reaches(graph.edges, target, source)) {
      onNotice("Esa conexión crearía un ciclo; el motor solo ejecuta grafos acíclicos.");
      return;
    }
    const edge: FlowEdge = { id: newId("e"), source, target, ...(handle ? { sourceHandle: handle } : {}) };
    onGraphChange({ ...graph, edges: [...graph.edges, edge] });
    onSelect({ kind: "edge", id: edge.id });
  };

  const handleUp = (event: ReactPointerEvent<HTMLDivElement>) => {
    if (containerRef.current?.hasPointerCapture(event.pointerId)) {
      containerRef.current.releasePointerCapture(event.pointerId);
    }
    if (interaction?.mode === "connect") {
      const element = document.elementFromPoint(event.clientX, event.clientY) as HTMLElement | null;
      const nodeElement = element?.closest("[data-node-id]") as HTMLElement | null;
      const target = nodeElement?.dataset.nodeId;
      if (target) {
        tryConnect(interaction.source, target, interaction.handle);
      }
    }
    setInteraction(null);
  };

  /* ---------------- Drop desde la paleta ---------------- */

  const handleDragOver = (event: DragEvent<HTMLDivElement>) => {
    if (readOnly) {
      return;
    }
    if (event.dataTransfer.types.includes("application/x-flow-item")) {
      event.preventDefault();
      event.dataTransfer.dropEffect = "copy";
    }
  };

  const handleDrop = (event: DragEvent<HTMLDivElement>) => {
    if (readOnly) {
      return;
    }
    const payload = event.dataTransfer.getData("application/x-flow-item");
    if (!payload) {
      return;
    }
    event.preventDefault();
    const world = toWorld(event.clientX, event.clientY);
    onDropItem(payload, { x: snap(world.x - NODE_W / 2), y: snap(world.y - NODE_H / 2) });
  };

  /* ---------------- Render ---------------- */

  const nodesById = new Map(graph.nodes.map((node) => [node.id, node]));
  const connectFrom =
    interaction?.mode === "connect" && pointer
      ? (() => {
          const node = nodesById.get(interaction.source);
          return node ? outputPort(node, interaction.handle) : null;
        })()
      : null;

  const gridSize = 20 * view.k;
  const selectedNode = selection?.kind === "node" ? nodesById.get(selection.id) : undefined;
  const shownPosition = pointer ?? selectedNode?.position ?? null;

  return (
    <div
      ref={containerRef}
      className={`fl-canvas${interaction?.mode === "pan" ? " is-panning" : ""}${interaction?.mode === "connect" ? " is-connecting" : ""}${readOnly ? " is-readonly" : ""}`}
      style={{ backgroundSize: `${gridSize}px ${gridSize}px`, backgroundPosition: `${view.x}px ${view.y}px` }}
      onPointerDown={handleBackgroundDown}
      onPointerMove={handleMove}
      onPointerUp={handleUp}
      onPointerLeave={() => setPointer(null)}
      onDragOver={handleDragOver}
      onDrop={handleDrop}
      role="application"
      aria-label="Lienzo del flujo"
      data-testid="flow-canvas"
    >
      <div className="fl-world" style={{ transform: `translate(${view.x}px, ${view.y}px) scale(${view.k})` }}>
        <svg className="fl-edges" width="1" height="1" aria-hidden="true">
          {graph.edges.map((edge) => {
            const source = nodesById.get(edge.source);
            const target = nodesById.get(edge.target);
            if (!source || !target) {
              return null;
            }
            const d = edgePath(outputPort(source, edge.sourceHandle), inputPort(target));
            const selected = selection?.kind === "edge" && selection.id === edge.id;
            const taken = takenEdgeIds.has(edge.id);
            return (
              <g key={edge.id} className={`fl-edge${selected ? " is-selected" : ""}${taken ? " is-taken" : ""}${edge.sourceHandle ? ` fl-edge--${edge.sourceHandle}` : ""}`}>
                <path className="fl-edge-line" d={d} />
                {taken ? <path className="fl-edge-flow" d={d} /> : null}
                <path
                  className="fl-edge-hit"
                  d={d}
                  data-edge-id={edge.id}
                  onPointerDown={(event) => {
                    event.stopPropagation();
                    onSelect({ kind: "edge", id: edge.id });
                  }}
                />
              </g>
            );
          })}
          {connectFrom && pointer ? <path className="fl-edge-draft" d={edgePath(connectFrom, pointer)} /> : null}
        </svg>

        {graph.nodes.map((node) => {
          const meta = metaFor(node.type);
          const state = nodeStates[node.id];
          const selected = selection?.kind === "node" && selection.id === node.id;
          const classes = [
            "fl-node",
            `fl-node--${meta.tone}`,
            state ? `is-${state.status}` : "",
            selected ? "is-selected" : "",
            cursorNodeId === node.id ? "is-cursor" : "",
            providerColor && node.type === "commerce.stage" ? "fl-node--provider" : "",
          ]
            .filter(Boolean)
            .join(" ");
          return (
            <div
              key={node.id}
              className={classes}
              style={{ left: node.position.x, top: node.position.y, width: NODE_W, height: NODE_H,
                ...(providerColor && node.type === "commerce.stage" ? ({ "--pv-color": providerColor } as CSSProperties) : {}) }}
              data-node-id={node.id}
              data-node-name={node.name}
              onPointerDown={(event) => handleNodeDown(event, node)}
            >
              {hasInput(node.type) ? (
                <span className="fl-port fl-port--in" data-port="in" aria-hidden="true" />
              ) : null}
              <div className="fl-node-head">
                <span className="fl-node-icon" aria-hidden="true">
                  <i className={`pi ${meta.icon}`} />
                </span>
                <div className="fl-node-titles">
                  <strong title={node.name}>{node.name}</strong>
                  <span title={describeNode(node)}>{describeNode(node)}</span>
                </div>
              </div>
              <div className="fl-node-foot">
                <span className="fl-node-type">{meta.label}</span>
                {state && state.status !== "pending" ? (
                  <span className={`fl-node-badge fl-node-badge--${state.status}`}>
                    {state.status === "running" ? <i className="pi pi-spin pi-spinner" aria-hidden="true" /> : null}
                    {STATUS_LABEL[state.status] ?? state.status}
                    {state.durationMs !== undefined && state.status !== "skipped" && state.status !== "running"
                      ? ` · ${state.pinned ? "fijado" : formatMs(state.durationMs)}`
                      : ""}
                    {state.attempts && state.attempts > 1 ? ` · ${state.attempts} intentos` : ""}
                  </span>
                ) : null}
              </div>
              {node.type === "logic.if" ? (
                <>
                  <span className="fl-port-label fl-port-label--true">Verdadero</span>
                  <span className="fl-port-label fl-port-label--false">Falso</span>
                  <span
                    className="fl-port fl-port--out fl-port--true"
                    data-port="out"
                    data-handle="true"
                    title="Salida verdadero"
                    onPointerDown={(event) => handlePortDown(event, node, "true")}
                  />
                  <span
                    className="fl-port fl-port--out fl-port--false"
                    data-port="out"
                    data-handle="false"
                    title="Salida falso"
                    onPointerDown={(event) => handlePortDown(event, node, "false")}
                  />
                </>
              ) : hasOutputs(node.type) ? (
                <span className="fl-port fl-port--out" data-port="out" title="Arrastra para conectar" onPointerDown={(event) => handlePortDown(event, node)} />
              ) : null}
            </div>
          );
        })}
      </div>

      {graph.nodes.length === 0 ? (
        <div className="fl-canvas-empty">
          <i className="pi pi-sitemap" aria-hidden="true" />
          <p>{readOnly ? "Este flujo no tiene nodos." : "Arrastra un disparador desde la paleta o haz clic en un elemento para añadirlo."}</p>
        </div>
      ) : null}

      <div className="fl-canvas-controls" role="toolbar" aria-label="Zoom del lienzo">
        <button type="button" className="fl-icon-btn" onClick={() => zoomBy(1 / 1.2)} aria-label="Alejar">
          <i className="pi pi-minus" aria-hidden="true" />
        </button>
        <button type="button" className="fl-zoom-value" onClick={resetZoom} title="Restablecer al 100%">
          {Math.round(view.k * 100)}%
        </button>
        <button type="button" className="fl-icon-btn" onClick={() => zoomBy(1.2)} aria-label="Acercar">
          <i className="pi pi-plus" aria-hidden="true" />
        </button>
        <span className="fl-controls-sep" aria-hidden="true" />
        <button type="button" className="fl-icon-btn" onClick={fitToView} aria-label="Ajustar a la vista" title="Ajustar a la vista">
          <i className="pi pi-arrows-alt" aria-hidden="true" />
        </button>
      </div>

      <div className="fl-canvas-bar">
        <span className="fl-bar-item">
          <span className="ds-label">Posición</span>
          <span className="ds-mono">
            {shownPosition ? `X: ${Math.round(shownPosition.x)}  Y: ${Math.round(shownPosition.y)}` : "—"}
          </span>
        </span>
        <span className="fl-bar-sep" aria-hidden="true" />
        <span className="fl-bar-item ds-mono">
          {graph.nodes.length} nodos · {graph.edges.length} conexiones
        </span>
        <span className="fl-bar-sep" aria-hidden="true" />
        <button type="button" className="fl-link-btn" onClick={fitToView}>
          <i className="pi pi-compass" aria-hidden="true" />
          Recentrar lienzo
        </button>
      </div>
    </div>
  );
}
