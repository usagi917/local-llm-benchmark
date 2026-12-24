```ts
type LruOp = ['get', string] | ['put', string, number];

function isGet(op: LruOp): op is ['get', string] {
  return op[0] === 'get';
}

export function lru(
  cap: number,
  ops: (['get', string] | ['put', string, number])[]
): (number | null)