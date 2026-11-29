import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { getSession, request, SESSION_KEY, streamChat } from "./api";

const session = {
  user: { id: 1, username: "test", email: "test@example.com" },
  access_token: "old",
  refresh_token: "refresh",
};
beforeEach(() => {
  const entries = new Map([[SESSION_KEY, JSON.stringify(session)]]);
  vi.stubGlobal("localStorage", {
    getItem: (key: string) => entries.get(key) ?? null,
    setItem: (key: string, value: string) => entries.set(key, value),
    removeItem: (key: string) => entries.delete(key),
  });
  vi.stubGlobal("window", new EventTarget());
});
afterEach(() => vi.unstubAllGlobals());

describe("original backend compatibility", () => {
  it("decodes UTF-8 text correctly when every byte arrives in a separate chunk", async () => {
    const text = "你好，旅行者！⟦PLAN⟧{}⟦/PLAN⟧";
    const bytes = new TextEncoder().encode(text);
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(
        new Response(
          new ReadableStream({
            start(controller) {
              for (const byte of bytes)
                controller.enqueue(new Uint8Array([byte]));
              controller.close();
            },
          }),
        ),
      ),
    );
    const received: string[] = [];
    await streamChat("杭州怎么玩", new AbortController().signal, (part) =>
      received.push(part),
    );
    expect(received.at(-1)).toBe(text);
    expect(received.join("")).not.toContain("�");
  });
  it("refreshes a 403 expired access token and retries with the new token", async () => {
    const fetch = vi
      .fn()
      .mockResolvedValueOnce(
        Response.json({ detail: "Token已过期" }, { status: 403 }),
      )
      .mockResolvedValueOnce(Response.json({ access_token: "new" }))
      .mockResolvedValueOnce(Response.json({ trips: [] }));
    vi.stubGlobal("fetch", fetch);
    await request("/trips");
    expect(fetch).toHaveBeenCalledTimes(3);
    expect(fetch.mock.calls[2][1].headers.get("Authorization")).toBe(
      "Bearer new",
    );
    expect(getSession()?.access_token).toBe("new");
  });
  it("does not refresh or retry business permission errors", async () => {
    const fetch = vi
      .fn()
      .mockResolvedValue(
        Response.json({ detail: "无权访问该旅行" }, { status: 403 }),
      );
    vi.stubGlobal("fetch", fetch);
    await expect(request("/trips/2")).rejects.toThrow("无权访问该旅行");
    expect(fetch).toHaveBeenCalledTimes(1);
    expect(getSession()).not.toBeNull();
  });
  it("clears expired sessions when refresh is rejected", async () => {
    vi.stubGlobal(
      "fetch",
      vi
        .fn()
        .mockResolvedValueOnce(
          Response.json({ detail: "Token已过期" }, { status: 403 }),
        )
        .mockResolvedValueOnce(
          Response.json({ detail: "Token不可用" }, { status: 401 }),
        ),
    );
    await expect(request("/trips")).rejects.toThrow("Token不可用");
    expect(getSession()).toBeNull();
  });
});
