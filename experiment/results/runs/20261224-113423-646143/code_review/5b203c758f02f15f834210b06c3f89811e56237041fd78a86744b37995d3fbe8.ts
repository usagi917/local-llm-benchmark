type Event<T> =
  | { kind: "ok"; value: T }
  | { kind: "skip" }
  | { kind: "err"; reason: string };

export function collect<T>(rows: readonly Event<T>[], fallback: T): T[] {
  return rows.map((r) => {
    if (r.kind === "ok") {
      return r.value;
    }
    return fallback;
  });
}