/**
 * Safe, lightweight Markdown-to-HTML renderer for Taty's Agent chat replies.
 * Always HTML-escapes raw text FIRST so untrusted HTML/script tags can never execute.
 */

function escapeHtml(raw: string): string {
  return raw
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

function formatInline(escapedLine: string): string {
  // Protect inline code spans first so asterisks/underscores inside code aren't formatted
  const codeTokens: string[] = [];
  let text = escapedLine.replace(/`([^`\n]+)`/g, (_m, code: string) => {
    const idx = codeTokens.length;
    codeTokens.push(
      `<code class="px-1 py-0.5 rounded bg-black/10 dark:bg-white/10 font-mono text-[0.74rem]">${code}</code>`,
    );
    return `\u0000CODE${idx}\u0000`;
  });

  // Safe Markdown links [label](https://...)
  text = text.replace(
    /\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g,
    '<a href="$2" target="_blank" rel="noopener noreferrer" class="underline text-primary hover:opacity-80">$1</a>',
  );

  // Bold + Italic ***text***
  text = text.replace(/\*\*\*([^*\n]+?)\*\*\*/g, '<strong><em>$1</em></strong>');

  // Bold **text** or __text__
  text = text.replace(/\*\*([^*\n]+?)\*\*/g, '<strong class="font-bold">$1</strong>');
  text = text.replace(/(^|[^\w])__([^_\n]+?)__(?=[^\w]|$)/g, '$1<strong class="font-bold">$2</strong>');

  // Italic *text* or _text_ (without breaking snake_case identifiers like caio_sampaio or tati_search_rag)
  text = text.replace(/(^|[\s([{"'—–-])\*([^*\n]+?)\*(?=[\s.,!?;:)\]}"'—–-]|$)/g, '$1<em class="italic">$2</em>');
  text = text.replace(/(^|[\s([{"'—–-])_([^_\n]+?)_(?=[\s.,!?;:)\]}"'—–-]|$)/g, '$1<em class="italic">$2</em>');

  // Strikethrough ~~text~~
  text = text.replace(/~~([^~\n]+?)~~/g, '<del class="opacity-75">$1</del>');

  // Restore inline code spans
  text = text.replace(/\u0000CODE(\d+)\u0000/g, (_m, idxStr: string) => codeTokens[Number(idxStr)] || '');

  return text;
}

export function renderAgentMarkdown(raw: string | null | undefined): string {
  const input = String(raw || '').replace(/\r\n/g, '\n').trim();
  if (!input) return '';

  // Extract fenced code blocks before line processing
  const fencedBlocks: string[] = [];
  const withPlaceholders = input.replace(/```([a-zA-Z0-9_-]*)\n?([\s\S]*?)```/g, (_m, _lang: string, code: string) => {
    const idx = fencedBlocks.length;
    fencedBlocks.push(
      `<pre class="my-2 p-2.5 rounded-xl bg-black/10 dark:bg-black/30 overflow-x-auto text-[0.72rem] font-mono leading-relaxed"><code>${escapeHtml(code.trimEnd())}</code></pre>`,
    );
    return `\n\u0000FENCE${idx}\u0000\n`;
  });

  const lines = withPlaceholders.split('\n');
  const htmlParts: string[] = [];
  let inUl = false;
  let inOl = false;

  const closeLists = () => {
    if (inUl) {
      htmlParts.push('</ul>');
      inUl = false;
    }
    if (inOl) {
      htmlParts.push('</ol>');
      inOl = false;
    }
  };

  for (const rawLine of lines) {
    const trimmed = rawLine.trim();

    if (!trimmed) {
      closeLists();
      continue;
    }

    const fenceMatch = trimmed.match(/^\u0000FENCE(\d+)\u0000$/);
    if (fenceMatch) {
      closeLists();
      htmlParts.push(fencedBlocks[Number(fenceMatch[1])] || '');
      continue;
    }

    // Horizontal rule
    if (/^(-{3,}|\*{3,}|_{3,})$/.test(trimmed)) {
      closeLists();
      htmlParts.push('<hr class="my-2 border-border/70" />');
      continue;
    }

    // Headings (#, ##, ###)
    const headingMatch = trimmed.match(/^(#{1,3})\s+(.+)$/);
    if (headingMatch) {
      closeLists();
      const level = headingMatch[1].length;
      const content = formatInline(escapeHtml(headingMatch[2].trim()));
      const sizeCls =
        level === 1 ? 'text-sm font-extrabold mt-2 mb-1' : level === 2 ? 'text-[0.82rem] font-bold mt-2 mb-1' : 'text-xs font-bold mt-1.5 mb-0.5';
      htmlParts.push(`<div class="${sizeCls}">${content}</div>`);
      continue;
    }

    // Unordered list (* item, - item, • item)
    const ulMatch = trimmed.match(/^(?:[-*•])\s+(.+)$/);
    if (ulMatch) {
      if (inOl) {
        htmlParts.push('</ol>');
        inOl = false;
      }
      if (!inUl) {
        htmlParts.push('<ul class="my-1.5 pl-4 list-disc space-y-1">');
        inUl = true;
      }
      htmlParts.push(`<li>${formatInline(escapeHtml(ulMatch[1]))}</li>`);
      continue;
    }

    // Ordered list (1. item)
    const olMatch = trimmed.match(/^\d+[.)]\s+(.+)$/);
    if (olMatch) {
      if (inUl) {
        htmlParts.push('</ul>');
        inUl = false;
      }
      if (!inOl) {
        htmlParts.push('<ol class="my-1.5 pl-4 list-decimal space-y-1">');
        inOl = true;
      }
      htmlParts.push(`<li>${formatInline(escapeHtml(olMatch[1]))}</li>`);
      continue;
    }

    // Blockquote (> quote)
    const quoteMatch = trimmed.match(/^>\s+(.+)$/);
    if (quoteMatch) {
      closeLists();
      htmlParts.push(
        `<blockquote class="my-1.5 pl-3 border-l-2 border-primary/50 italic opacity-90">${formatInline(escapeHtml(quoteMatch[1]))}</blockquote>`,
      );
      continue;
    }

    // Regular paragraph line
    closeLists();
    htmlParts.push(`<p class="my-1 leading-relaxed">${formatInline(escapeHtml(trimmed))}</p>`);
  }

  closeLists();
  return htmlParts.join('');
}
