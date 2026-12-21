import { describe, expect, it } from "vitest";

import { parseHashRoute, viewToHash } from "./routing";

describe("routing", () => {
  it("parses known view hashes", () => {
    expect(parseHashRoute("#/chat")).toEqual({ view: "chat" });
    expect(parseHashRoute("#/knowledge-base")).toEqual({ view: "knowledge_base" });
  });

  it("parses wizard config steps", () => {
    expect(parseHashRoute("#/config/llm")).toEqual({ view: "wizard", stepId: "llm" });
  });

  it("parses plugin app hashes", () => {
    expect(parseHashRoute("#/app/demo")).toEqual({ view: "plugin_app:demo" });
  });

  it("returns null for empty or unknown routes", () => {
    expect(parseHashRoute("")).toBeNull();
    expect(parseHashRoute("#/nope")).toBeNull();
  });

  it("builds hashes symmetrically", () => {
    expect(viewToHash("chat")).toBe("#/chat");
    expect(viewToHash("wizard", "im")).toBe("#/config/im");
    expect(viewToHash("plugin_app:demo")).toBe("#/app/demo");
    expect(viewToHash("unknown")).toBe("");
  });
});
