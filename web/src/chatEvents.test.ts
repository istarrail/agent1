import { describe, expect, it } from "vitest";
import { readChatEvents } from "./chatEvents";

const clarification = { status: "clarification", message: "需要日期", data: { missing_fields: ["出发日期"] } };
const event = (name: string, data = {}) =>
  `event: ${name}\r\ndata: ${JSON.stringify({ version: 1, ...data })}\r\n\r\n`;

function reader(text: string) {
  const bytes = new TextEncoder().encode(text);
  return new ReadableStream<Uint8Array>({
    start(controller) {
      for (const byte of bytes) controller.enqueue(Uint8Array.of(byte));
      controller.close();
    },
  }).getReader();
}

describe("chat event stream", () => {
  it("reads structured clarification across UTF-8 and SSE frame boundaries", async () => {
    const stages: string[] = [];
    const wire = event("start") + event("stage", { stage: "slots" }) +
      ": keep-alive\r\n\r\n" + event("result", { result: clarification }) + event("done");
    await expect(readChatEvents(reader(wire), (stage) => stages.push(stage))).resolves.toEqual(clarification);
    expect(stages).toEqual(["slots"]);
  });

  it("treats a disconnected stream as incomplete even after a result frame", async () => {
    const wire = event("start") + event("result", { result: clarification });
    await expect(readChatEvents(reader(wire))).rejects.toThrow("未收到完整执行结果");
  });
});
