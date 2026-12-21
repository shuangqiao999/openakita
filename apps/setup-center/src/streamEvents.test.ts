import { describe, expect, it } from "vitest";

import { STREAM_PROTOCOL_VERSION, StreamEventType } from "./streamEvents";

describe("streamEvents", () => {
  it("exposes protocol version", () => {
    expect(STREAM_PROTOCOL_VERSION).toBe(1);
  });

  it("has unique event values", () => {
    const values = Object.values(StreamEventType);
    expect(new Set(values).size).toBe(values.length);
  });

  it("keeps key lifecycle and UI events", () => {
    expect(StreamEventType.DONE).toBe("done");
    expect(StreamEventType.TEXT_DELTA).toBe("text_delta");
    expect(StreamEventType.TOOL_CALL_START).toBe("tool_call_start");
    expect(StreamEventType.ASK_USER).toBe("ask_user");
    expect(StreamEventType.ARTIFACT).toBe("artifact");
  });
});
