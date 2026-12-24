type Event<T> = { kind: "ok"; value: T } | { kind: "skip" } | { kind: "err"; reason: string };

export function collect<T>(rows: readonly Event<T>[], fallback: T): T[] {
  const result: T[] = [];
  for (const row of rows) {
    if (row.kind === "ok") {
      result.push(row.value);
    } else if (row.kind === "err") {
      result.push(fallback);
    }
  }
  return result;
}