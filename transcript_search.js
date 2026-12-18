import fuzzysort from 'fuzzysort';
import distance from 'damerau-levenshtein';

// Embedded in each offline page. Keep offsets in the original text for highlighting.
export function words(text) {
  const tokens = /[\p{L}\p{M}\p{N}]+(?:['’][\p{L}\p{M}\p{N}]+)*/gu;
  return Array.from(text.matchAll(tokens), ({ 0: word, index }) => ({
    start: index, end: index + word.length,
    key: word.normalize('NFD').toLowerCase().replace(/[\p{M}'’]/gu, '')
  }));
}

// Search adjacent words together as well, so "gb" and "grokbot" can
// highlight "Grok Bot" without joining a speaker to their first spoken word.
export function indexField(text) {
  const tokens = words(text);
  const keys = tokens.map(token => token.key);
  for (let i = 1; i < tokens.length; i++) {
    const left = tokens[i - 1], right = tokens[i];
    const pair = left.key + ' ' + right.key;
    left.next = right.previous = pair;
    keys.push(pair);
  }
  return { text, tokens, keys };
}

function matches(key, term) {
  const boundary = key.indexOf(' ');
  if (/\p{N}/u.test(key + term)) return boundary < 0 && key.includes(term);
  const match = fuzzysort.single(term, key);
  if (boundary >= 0) {
    // Only match a pair when the query actually uses both words' initials.
    if (!match) return false;
    const positions = match.indexes;
    return positions[0] === 0 && positions.includes(boundary + 1);
  }
  if (match) return true;

  // Recover swapped, extra or mistyped letters. Bound the size of the
  // distance matrix for pasted text. Abbreviations have no length cutoff.
  if (Math.abs(key.length - term.length) > 2 || term.length > 40) return false;
  const { steps, similarity } = distance(key, term);
  return steps === 1 ? similarity >= 0.5 : steps === 2 && similarity >= 0.75;
}

export function buildQuery(vocabulary, query) {
  const terms = [...new Set(words(query).map(token => token.key).filter(Boolean))];
  // Compare each distinct word just once per term, even for repeated speaker names.
  const groups = terms.map(term => new Set(vocabulary.filter(key => matches(key, term))));
  return {
    active: terms.length > 0,
    hits: new Set(groups.flatMap(group => [...group])),
    includes: keys => groups.every(group => keys.some(key => group.has(key)))
  };
}

export function enableSearch(turns, reveal) {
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
    const fields = [button.querySelector('strong'), button.lastElementChild]
      .map(node => ({ node, ...indexField(node.textContent) }));
    return { button, fields, keys: fields.flatMap(field => field.keys) };
  });
  const vocabulary = [...new Set(lines.flatMap(line => line.keys))];

  function highlight({ node, text, tokens }, hits) {
    // Only ever insert text nodes, even for markup spoken aloud or pasted into search.
    const marked = token => hits.has(token.key) || hits.has(token.previous) || hits.has(token.next);
    if (!tokens.some(marked)) {
      if (node.childElementCount) node.textContent = text;
      return;
    }
    const fragment = document.createDocumentFragment();
    let offset = 0;
    for (const token of tokens) {
      if (!marked(token)) continue;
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
