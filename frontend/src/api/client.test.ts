import { describe, expect, it, vi } from "vitest";
import { api } from "./client";

describe("api client", () => {
  it("adds the CSRF header to mutations only", async () => {
    const fetchMock = vi.fn().mockImplementation(
      async () =>
        new Response("{}", {
          status: 200,
          headers: { "content-type": "application/json" },
        }),
    );
    vi.stubGlobal("fetch", fetchMock);

    await api.POST("/api/v1/auth/logout" as never);
    await api.GET("/api/v1/health/live");

    expect(
      (fetchMock.mock.calls[0][0] as Request).headers.get("X-Cogmory-CSRF"),
    ).toBe("1");
    expect(
      (fetchMock.mock.calls[1][0] as Request).headers.get("X-Cogmory-CSRF"),
    ).toBeNull();
  });
});
