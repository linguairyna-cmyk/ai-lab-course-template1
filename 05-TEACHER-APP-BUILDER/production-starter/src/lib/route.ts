export type Route =
  | { name: "courses" }
  | { name: "course"; id: string }
  | { name: "lesson"; id: string }
  | { name: "not-found" };

export function parseRoute(hash: string): Route {
  const path = hash.replace(/^#\/?/, "");
  if (path === "" || path === "courses") return { name: "courses" };
  const [kind, id, ...rest] = path.split("/");
  if (!id || rest.length) return { name: "not-found" };
  if (kind === "course") return { name: "course", id: decodeURIComponent(id) };
  if (kind === "lesson") return { name: "lesson", id: decodeURIComponent(id) };
  return { name: "not-found" };
}
