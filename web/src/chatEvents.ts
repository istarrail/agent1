import { isChatResult } from "./itinerary";
import type { ChatResult, ChatStage } from "./types";

export async function readChatEvents(
  reader: ReadableStreamDefaultReader<Uint8Array>,
  onStage?: (stage: ChatStage) => void,
): Promise<ChatResult> {
  const decoder = new TextDecoder();
  let buffer = "";
  let result: ChatResult | undefined;
  while (true) {
    const chunk = await reader.read();
    buffer += decoder.decode(chunk.value, { stream: !chunk.done });
    for (let boundary = buffer.match(/\r?\n\r?\n/); boundary; boundary = buffer.match(/\r?\n\r?\n/)) {
      const lines = buffer.slice(0, boundary.index).split(/\r?\n/);
      buffer = buffer.slice(boundary.index! + boundary[0].length);
      const event = lines.find((line) => line.startsWith("event:"))?.slice(6).trim();
      if (!event) continue;
      const data = lines.filter((line) => line.startsWith("data:"))
        .map((line) => line.slice(5).replace(/^ /, "")).join("\n");
      const frame = JSON.parse(data);
      if (frame?.version !== 1) throw new Error("助手响应版本不受支持。");
      if (event === "stage" && ["routing", "slots", "data", "search"].includes(frame.stage))
        onStage?.(frame.stage);
      if (event === "result") {
        if (result || !isChatResult(frame.result)) throw new Error("助手返回的结果格式异常。");
        result = frame.result;
      }
      if (event === "done") {
        if (!result) throw new Error("助手未返回执行结果。");
        return result;
      }
    }
    if (chunk.done) throw new Error("连接已中断，未收到完整执行结果。");
  }
}
