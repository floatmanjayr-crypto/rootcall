/* Renders the plain-text legal documents served by /api/legal/documents/{key}.
   Everything is inserted as text, never as HTML. */
(function () {
  function inline(parent, text) {
    const parts = text.split(/(\*\*[^*]+\*\*)/);
    parts.forEach(function (part) {
      if (!part) return;
      if (part.startsWith('**') && part.endsWith('**')) {
        const strong = document.createElement('strong');
        strong.textContent = part.slice(2, -2);
        parent.appendChild(strong);
      } else {
        parent.appendChild(document.createTextNode(part));
      }
    });
  }

  function render(container, markdown) {
    container.textContent = '';
    let list = null;
    let paragraph = null;
    markdown.split('\n').forEach(function (raw) {
      const line = raw.replace(/\s+$/, '');
      const hardBreak = / {2}$/.test(raw);
      if (!line.trim()) { list = null; paragraph = null; return; }
      if (line.startsWith('# ')) { return; }
      if (line.startsWith('### ')) {
        const h = document.createElement('h3');
        h.textContent = line.slice(4);
        container.appendChild(h); list = null; paragraph = null; return;
      }
      if (line.startsWith('- ')) {
        if (!list) { list = document.createElement('ul'); container.appendChild(list); }
        const li = document.createElement('li');
        inline(li, line.slice(2));
        list.appendChild(li); paragraph = null; return;
      }
      list = null;
      if (paragraph) {
        inline(paragraph, ' ');
        paragraph.appendChild(document.createElement('br'));
      } else {
        paragraph = document.createElement('p');
        container.appendChild(paragraph);
      }
      inline(paragraph, line.trim());
      if (!hardBreak && paragraph.lastChild && paragraph.lastChild.tagName === 'BR') paragraph.lastChild.remove();
    });
  }

  async function load(key) {
    const response = await fetch('/api/legal/documents/' + encodeURIComponent(key));
    if (!response.ok) throw new Error('Document unavailable');
    return response.json();
  }

  window.RootCallerLegal = { render: render, load: load };
})();
