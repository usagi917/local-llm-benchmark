```typescript
export function collect<T>(rows: readonly Event<T>[], fallback: T): T[] {
  return rows.map((r) => {
    switch (r.kind) {
      case "ok":
        return r.value as T;
      case "skip":
        return fallback;
      case "err":
        return fallback;
    }
  });
}
```

※TypeScriptの型システムにおいて、`r.value`が`T`であることの証明を`any`や`!`を使わずに表現する場合、`switch`文による型ガード（Discriminated Unions）を利用するのが標準的な実装です。