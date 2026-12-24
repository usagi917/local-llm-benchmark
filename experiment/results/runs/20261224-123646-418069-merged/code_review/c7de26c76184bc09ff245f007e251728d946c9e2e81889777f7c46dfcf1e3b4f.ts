type Event<T> = {kind:"ok",value:T}|{kind:"skip"}|{kind:"err",reason:string};

export function collect<T>(rows: readonly Event<T>[], fallback: T): T[] {
  const result: T[] = [];
  for (const row of rows) {
    switch (row.kind) {
      case "ok":
        result.push(row.value);
        break;
      case "err":
        result.push(fallback);
        break;
      case "skip":
        break;
    }
  }
  return result;
}