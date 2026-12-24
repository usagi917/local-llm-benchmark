// GenerationTests.test_browser_fixture で作った HTML を 375 / 768 / 1280px で開き、各幅で実行。
(async () => {
  const get = id => document.getElementById(id);
  const boxes = [...document.querySelectorAll('#models input')];
  const check = (pass, message) => { if (!pass) throw new Error(message); };
  const select = (el, value) => {
    el.value = value;
    el.dispatchEvent(new Event('change'));
  };
  const data = JSON.parse(get('data').textContent);
  check(data.runs[0].synthetic && boxes.length === 4, '合成データ4モデルが必要です');
  check(document.documentElement.scrollWidth <= innerWidth, 'ページの横はみ出し');
  check(get('tiles').children.length === 6, 'タイル数');
  const columns = () => get('columns').children;
  const stacked = columns()[0].offsetTop !== columns()[1].offsetTop;
  check(stacked === (innerWidth < 900), '回答の列配置');
  const color = () => get('columns').querySelector('article:last-child .dot').style.backgroundColor;
  const original = color();
  for (const box of boxes.slice(0,-1)) box.click();
  check(boxes.at(-1).disabled && columns().length === 1 && color() === original, 'モデル表示切替');
  for (const box of boxes.slice(0,-1)) box.click();
  select(get('category'), 'コーディング');
  check(get('question').options.length === 2, 'カテゴリの絞り込み');
  get('categories').firstElementChild.click();
  check(get('category').value === 'すべて', 'カテゴリの同期');
  const table = () => document.querySelector('#speed figure details table').textContent;
  select(get('history'), 'old');
  check(table().includes('old') && table().includes('42 tok/s'), '履歴の比較');
  select(get('history'), '');
  check(!table().includes('old'), '比較の解除');
  check(!document.querySelector('img'), '回答のエスケープ');
  return {width:innerWidth,scrollWidth:document.documentElement.scrollWidth,stacked,models:columns().length};
})()
