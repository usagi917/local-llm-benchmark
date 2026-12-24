type Event<T> = {kind:"ok",value:T}|{kind:"skip"}|{kind:"err",reason:string};

export function collect<T>(rows:readonly Event<T>[], fallback:T): T[]{
  const out:T[] = [];
  for(const r of rows){
    if(r.kind === "ok"){
      out.push(r.value);
    } else if(r.kind === "err"){
      out.push(fallback);
    }
  }
  return out;
}