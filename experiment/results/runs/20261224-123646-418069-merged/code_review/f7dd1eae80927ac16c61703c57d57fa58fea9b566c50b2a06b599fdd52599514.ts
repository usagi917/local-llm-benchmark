export function lru(cap: number, ops: (['get', string] | ['put', string, number])[]): (number | null)[] {
  const cache = new Map<string, number>();
  const results: (number | null)[] = [];

  for (const op of ops) {
    if (op[0] === 'get') {
      const value = cache.get(op[1]);
      if (value === undefined) {
        results.push(null);
      } else {
        cache.delete(op[1]);
        cache.set(op[1], value);
        results.push(value);
      }
    } else {
      cache.delete(op[1]);
      cache.set(op[1], op[2]);
      if (cache.size > cap) {
        const oldest = cache.keys().next().value;
        if (oldest !== undefined) {
          cache.delete(oldest);
        }
      }
    }
  }

  return results;
}