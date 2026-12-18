// Embedded in each offline page. Keep offsets in the original text for highlighting.
function words(text) {
  const tokens = /[\p{L}\p{M}\p{N}]+(?:['’][\p{L}\p{M}\p{N}]+)*/gu;
  return Array.from(text.matchAll(tokens), ({ 0: word, index }) => ({
    start: index, end: index + word.length,
    key: word.normalize('NFD').toLowerCase().replace(/[\p{M}'’]/gu, '')
  }));
}

// Bounded edit distance with adjacent swaps. Keep short words and numbers literal.
function matches(word, term) {
  if (word.includes(term)) return true;
  const limit = term.length >= 8 ? 2 : 1;
  if (term.length < 4 || term.length > 40 || Math.abs(word.length - term.length) > limit ||
      /\p{N}/u.test(word + term)) return false;

  let older;
  let previous = Array.from({ length: term.length + 1 }, (_, i) => i);
  for (let i = 1; i <= word.length; i++) {
    const row = [i];
    let best = i;
    for (let j = 1; j <= term.length; j++) {
      const cost = word[i - 1] === term[j - 1] ? 0 : 1;
      row[j] = Math.min(previous[j] + 1, row[j - 1] + 1, previous[j - 1] + cost);
      if (i > 1 && j > 1 && word[i - 1] === term[j - 2] && word[i - 2] === term[j - 1]) {
        row[j] = Math.min(row[j], older[j - 2] + 1);
      }
      best = Math.min(best, row[j]);
    }
    if (best > limit) return false;
    older = previous;
    previous = row;
  }
  return previous[term.length] <= limit;
}

function buildQuery(vocabulary, query) {
  const terms = [...new Set(words(query).map(token => token.key).filter(Boolean))];
  // Compare each distinct word just once per term, even for repeated speaker names.
  const groups = terms.map(term => new Set(vocabulary.filter(key => matches(key, term))));
  return {
    active: terms.length > 0,
    hits: new Set(groups.flatMap(group => [...group])),
    includes: keys => groups.every(group => keys.some(key => group.has(key)))
  };
}

function enableSearch(turns, reveal) {
  const input = document.getElementById('search');
  const clear = document.getElementById('clear');
  const count = document.getElementById('count');
  const empty = document.getElementById('empty');
  const shortcut = document.querySelector('kbd');
  if (!turns.length) {
    input.parentElement.hidden = true;
    return;
  }
  const lines = turns.map(({ button }) => {
    const fields = [button.querySelector('strong'), button.lastElementChild].map(node => {
      const text = node.textContent;
      return { node, text, tokens: words(text) };
    });
    return { button, fields, keys: fields.flatMap(field => field.tokens.map(token => token.key)) };
  });
  const vocabulary = [...new Set(lines.flatMap(line => line.keys))];

  function highlight({ node, text, tokens }, hits) {
    // Only ever insert text nodes, even for markup spoken aloud or pasted into search.
    if (!tokens.some(token => hits.has(token.key))) {
      if (node.childElementCount) node.textContent = text;
      return;
    }
    const fragment = document.createDocumentFragment();
    let offset = 0;
    for (const token of tokens) {
      if (!hits.has(token.key)) continue;
      const mark = document.createElement('mark');
      mark.textContent = text.slice(token.start, token.end);
      fragment.append(text.slice(offset, token.start), mark);
      offset = token.end;
    }
    fragment.append(text.slice(offset));
    node.replaceChildren(fragment);
  }

  function filter() {
    const query = buildQuery(vocabulary, input.value);
    let first, total = 0;
    for (const line of lines) {
      line.button.hidden = !query.includes(line.keys);
      if (line.button.hidden) continue;
      first ??= line.button;
      total++;
      for (const field of line.fields) highlight(field, query.hits);
    }

    clear.hidden = !input.value;
    shortcut.hidden = !clear.hidden;
    empty.hidden = total !== 0;
    count.textContent = !query.active ? '' : total === 0 ? 'No matches' :
      total === 1 ? '1 match' : total + ' matches';
    if (query.active) reveal(first || empty);
    else {
      const current = turns.find(turn => turn.active);
      if (current) reveal(current.button);
    }
  }

  function reset() {
    input.value = '';
    filter();
    input.focus();
  }

  input.addEventListener('input', filter);
  clear.addEventListener('click', reset);
  document.addEventListener('keydown', event => {
    if (event.isComposing || event.metaKey || event.ctrlKey || event.altKey) return;
    if (event.key === '/' && event.target !== input) {
      event.preventDefault();
      input.focus();
      input.select();
    } else if (event.key === 'Escape' && input.value) {
      event.preventDefault();
      reset();
    } else if (event.target === input && (event.key === 'Enter' || event.key === 'ArrowDown')) {
      event.preventDefault();
      document.querySelector('.turn:not([hidden])')?.focus();
    }
  });
  if (input.value) filter();
}
