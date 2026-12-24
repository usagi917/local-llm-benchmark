export function lru(
  cap: number,
  ops: ['get', string] | ['put', string, number][]
): (number | null)[] {
  const cache = new Map<string, number>();
  const order: string[] = [];
  const results: (number | null)[] = [];

  for (const [op, ...args] of ops) {
    if (op === 'get') {
      const key = args[0];
      if (cache.has(key)) {
        const val = cache.get(key)!;
        // Move to front (most recent)
        const index = order.indexOf(key);
        order.splice(index, 1);
        order.push(key);
        results.push(val);
      } else {
        results.push(null);
      }
    } else if (op === 'put') {
      const [key, val] = args as [string, number];
      if (cache.has(key)) {
        // Update value and move to front
        cache.set(key, val);
        const index = order.indexOf(key);
        order.splice(index, 1);
        order.push(key);
      } else {
        if (cache.size >= cap && cap > 0) {
          const oldest = order.shift()!;
          cache.delete(oldest);
        }
        if (cap > 0) {
          cache.set(key, val);
          order.push(key);
        }
      }
    }
  }

  return results;
}