import { describe, expect, it } from "vitest";

import { joinPath, nextEnvKeyName, slugify, suggestEndpointName, toFileUrl } from "./utils";

describe("utils", () => {
  it("slugify normalizes names", () => {
    expect(slugify("  My Provider!  ")).toBe("my-provider");
  });

  it("joinPath handles separators", () => {
    expect(joinPath("C:\\data", "file.txt")).toBe("C:\\data\\file.txt");
    expect(joinPath("/data/", "/file.txt")).toBe("/data/file.txt");
  });

  it("toFileUrl builds file urls", () => {
    expect(toFileUrl("C:\\tmp\\a.txt")).toBe("file:///C:/tmp/a.txt");
    expect(toFileUrl("/tmp/a.txt")).toBe("file:///tmp/a.txt");
  });

  it("nextEnvKeyName avoids collisions", () => {
    expect(nextEnvKeyName("FOO_API_KEY", new Set())).toBe("FOO_API_KEY");
    expect(nextEnvKeyName("FOO_API_KEY", new Set(["FOO_API_KEY"]))).toBe("FOO_API_KEY_2");
  });

  it("suggestEndpointName truncates and cleans", () => {
    expect(suggestEndpointName("openai", "gpt/4o")).toBe("openai-gpt-4o");
    expect(suggestEndpointName("", "")).toBe("provider-primary");
  });
});
