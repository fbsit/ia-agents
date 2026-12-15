import type { AgentIndexMapChunk, AgentIndexMapCluster, AgentIndexMapEdge, AgentIndexMapPayload } from "@/lib/platform-api";
import type { MemoryItem } from "@/lib/memory-api";

/*
  Convierte los recuerdos de una persona al formato del mapa de conocimiento (components/knowledge-map.tsx),
  para verlos como grafo por topico. Topico = primer tramo de la ruta ("familia/amigos" -> "familia").
  Enlaces: mismo topico completo (fuerte), mismo topico raiz (medio) y recuerdos que nombran a la misma persona.
*/

const STOP_NAMES = new Set(["El", "La", "Los", "Las", "Al", "Un", "Una", "Usuario", "Es", "Le", "Su", "Sus", "Hoy", "Ya"]);

function names(content: string): Set<string> {
  const found = content.match(/\b[A-ZÁÉÍÓÚÑ][a-záéíóúñ]{2,}\b/g) ?? [];
  return new Set(found.filter((word) => !STOP_NAMES.has(word)));
}

export function memoryToMap(items: MemoryItem[]): AgentIndexMapPayload {
  const active = items.filter((item) => item.status === "active");
  const roots = [...new Set(active.map((item) => (item.topic.split("/")[0] || item.topic || "general").toLowerCase()))].sort();
  const clusterOf = new Map(roots.map((root, index) => [root, index]));
  const clusters: AgentIndexMapCluster[] = roots.map((root, index) => {
    const members = active.filter((item) => (item.topic.split("/")[0] || "general").toLowerCase() === root);
    return { id: index, label: root, terms: [...new Set(members.map((item) => item.topic))].slice(0, 6), size: members.length };
  });

  const chunks: AgentIndexMapChunk[] = active.map((item, index) => {
    const root = (item.topic.split("/")[0] || "general").toLowerCase();
    const cluster = clusterOf.get(root) ?? 0;
    // Posicion estable: cada topico en su sector del circulo, los recuerdos repartidos dentro; z = importancia.
    const angle = (2 * Math.PI * cluster) / Math.max(1, roots.length) + (index % 7) * 0.12;
    const radius = 0.6 + (index % 5) * 0.08;
    return {
      id: item.id, source: item.topic, position: index, preview: item.content,
      x: Math.cos(angle) * radius, y: Math.sin(angle) * radius, z: (item.importance - 3) / 4,
      cluster, terms: [item.type, item.topic],
    };
  });

  const edges: AgentIndexMapEdge[] = [];
  const named = active.map((item) => names(item.content));
  for (let i = 0; i < active.length; i += 1) {
    for (let j = i + 1; j < active.length; j += 1) {
      const a = active[i];
      const b = active[j];
      const shared = [...named[i]].some((name) => named[j].has(name));
      const similarity = a.topic === b.topic ? 0.9 : shared ? 0.75 : chunks[i].cluster === chunks[j].cluster ? 0.6 : 0;
      if (similarity > 0) edges.push({ source: a.id, target: b.id, similarity });
    }
  }
  return { backend: null, total_chunks: chunks.length, dimensions: 0, projection: "memoria", chunks, clusters, edges: edges.slice(0, 400) };
}
