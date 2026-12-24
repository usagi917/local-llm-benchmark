type LruOp = ['get', string] | ['put', string, number];

function isGet(op: LruOp): op is ['get', string] {
  return op[0] === 'get';
}

export function lru(
  cap: number,
  ops: (['get', string] | ['put', string, number])[]
): (number | null)[] {
  const limit: number =
    typeof cap === 'number' && Number.isFinite(cap) && cap > 0
      ? Math.floor(cap)
      : 0;

  const cache = new Map<string, number>();
  const results: (number | null)[] = [];

  for (const op of ops) {
    if (isGet(op)) {
      const key: string = op[1];
      const value: number | undefined = cache.get(key);

      if (value === undefined) {
        results.push(null);
        continue;
      }

      cache.delete(key);
      cache.set(key, value);
      results.push(value);
      continue;
    }

    const key: string = op[1];
    const value: number = op[2];

    if (limit === 0) {
      cache.delete(key);
      continue;
    }

    cache.delete(key);
    cache.set(key, value);

    while (cache.size > limit) {
      const oldest = cache.keys().next();
      if (oldest.done) {
        break;
      }
      cache.delete(oldest.value);
    }
  }

  return results;
}