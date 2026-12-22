import createClient, { type Middleware } from "openapi-fetch";
import type { paths } from "./schema";

const csrf: Middleware = {
  onRequest({ request }) {
    if (request.method !== "GET" && request.method !== "HEAD") {
      request.headers.set("X-Cogmory-CSRF", "1");
    }
    return request;
  },
};

// Absolute origin (same as "" in a browser) because Request rejects relative URLs under jsdom;
// fetch is resolved per call so tests can stub it.
export const api = createClient<paths>({
  baseUrl: globalThis.location.origin,
  credentials: "include",
  fetch: (request) => globalThis.fetch(request),
});
api.use(csrf);
