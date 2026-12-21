import type { StepId, ViewId } from "./types";

const HASH_TO_VIEW: Record<string, ViewId> = {
  "chat": "chat", "im": "im", "skills": "skills", "mcp": "mcp",
  "scheduler": "scheduler", "memory": "memory", "status": "status",
  "token-stats": "token_stats", "identity": "identity",
  "dashboard": "dashboard", "org-editor": "org_editor",
  "pixel-office": "pixel_office",
  "agent-manager": "agent_manager", "agent-store": "agent_store",
  "skill-store": "skill_store", "wizard": "wizard", "docs": "docs",
  "security": "security", "plugins": "plugins", "my_feedback": "my_feedback",
  "knowledge-base": "knowledge_base", "evolution": "evolution",
};

const VIEW_TO_HASH: Record<string, string> = Object.fromEntries(
  Object.entries(HASH_TO_VIEW).map(([k, v]) => [v, k]),
);

const HASH_TO_STEP: Record<string, StepId> = {
  "llm": "llm", "im": "im", "tools": "tools", "agent": "agent", "advanced": "advanced",
};

export function parseHashRoute(hash: string): { view: ViewId; stepId?: StepId } | null {
  const path = hash.replace(/^#\/?/, "");
  if (!path) return null;
  if (HASH_TO_VIEW[path]) return { view: HASH_TO_VIEW[path] };
  if (path.startsWith("config/")) {
    const step = path.slice(7);
    if (HASH_TO_STEP[step]) return { view: "wizard", stepId: HASH_TO_STEP[step] };
  }
  if (path.startsWith("app/")) {
    const pluginId = path.slice(4);
    if (pluginId) return { view: `plugin_app:${pluginId}` as ViewId };
  }
  return null;
}

export function viewToHash(view: string, stepId?: string): string {
  if (view === "wizard" && stepId) {
    return `#/config/${stepId}`;
  }
  if (view.startsWith("plugin_app:")) {
    return `#/app/${view.slice("plugin_app:".length)}`;
  }
  return VIEW_TO_HASH[view] ? `#/${VIEW_TO_HASH[view]}` : "";
}
