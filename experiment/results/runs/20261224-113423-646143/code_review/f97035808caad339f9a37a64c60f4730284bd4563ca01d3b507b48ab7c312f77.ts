export function lru(
  cap: number,
  ops: ['get', string][] | ['put', string, number][],
): (number | null)[] {
  const cache = new Map<string, number>();
  const order: string[] = [];
  const results: (number | null)[] = [];

  for (const opEntry of ops) {
    const [op, ...args] = opEntry;
    if (op === 'get') {
      const key = args[0] as string;
      if (cache.has(key)) {
        const val = cache.get(key)!;
        const index = order.indexOf(key);
        order.splice(index, 1);
        order.push(key);
        results.push(val);
      } else {
        results.push(null);
      }
    } else if (op === 'put') {
      const key = args[0] as string;
      const val = args[1] as number;
      if (cache.has(key)) {
        cache.set(key, val);
        const index = order.indexOf(key);
        order.splice(index, 1);
        order.push(key);
      } else {
        if (cache.size >= cap && cap > 0) {
          const oldest = order.shift();
          if (oldest !== undefined) {
            cache.delete(oldest);
          }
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