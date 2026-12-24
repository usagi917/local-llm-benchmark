type Event<T> =
  | { kind: "ok"; value: T }
  | { kind: "skip" }
  | { kind: "err"; reason: string };

export function collect<T>(rows: readonly Event<T>[], fallback: T): T[] {
  return rows.map((r) => {
    switch (r.kind) {
      case "ok":
        return r.value;
      case "skip":
        return fallback;
      case "err":
        return fallback;
    }
  });
}