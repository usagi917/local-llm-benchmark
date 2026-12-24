export function lru(cap: number, ops: (['get', string] | ['put', string, number])[]): (number | null)[] {
  const cache = new Map<string, number>();
  const result: (number | null)[] = [];

  for (const op of ops) {
    if (op[0] === 'get') {
      const key = op[1];
      const value = cache.get(key);
      if (value === undefined) {
        result.push(null);
      } else {
        cache.delete(key);
        cache.set(key, value);
        result.push(value);
      }
    } else {
      const key = op[1];
      const value = op[2];
      if (cache.has(key)) {
        cache.delete(key);
      }
      cache.set(key, value);
      if (cache.size > cap) {
        const oldest = cache.keys().next().value;
        if (oldest !== undefined) {
          cache.delete(oldest);
        }
      }
    }
  }

  return result;
}