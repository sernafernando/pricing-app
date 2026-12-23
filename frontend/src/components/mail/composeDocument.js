import { interpolateText } from '../../hooks/usePlaceholders';

// The compose message as a TipTap document: from plain text, to plain text, and with a template's fields filled in.

// Plain text in, one paragraph per line, built as nodes: the text is never parsed as HTML.
export const toDocument = (text) => ({
  type: 'doc',
  content: (text || '').replace(/\r\n?/g, '\n').split('\n').map((line) => ({
    type: 'paragraph',
    ...(line ? { content: [{ type: 'text', text: line }] } : {}),
  })),
});

// A paragraph's text; a linked text is followed by its address, so it can be read in the plain text.
const paragraphText = (paragraph) => {
  let output = '';
  let link = null;
  let linkedText = '';
  const flushLink = () => {
    if (link && linkedText !== link) output += ` (${link})`;
    linkedText = '';
  };
  for (const node of paragraph.content || []) {
    const href = node.marks?.find((m) => m.type === 'link')?.attrs?.href ?? null;
    if (href !== link) flushLink();
    link = href;
    const text = node.type === 'hardBreak' ? '\n' : node.text || '';
    output += text;
    if (href) linkedText += text;
  }
  flushLink();
  return output;
};

// One line per paragraph (as the textarea it replaces), "- " / "1. " per list item, nested items indented.
const serializeLines = (nodes, indent = '') =>
  nodes.flatMap((node) => {
    if (node.type === 'paragraph') return [indent + paragraphText(node).replaceAll('\n', `\n${indent}`)];
    if (node.type !== 'bulletList' && node.type !== 'orderedList') return [];
    const start = node.attrs?.start ?? 1;
    return (node.content || []).flatMap((item, i) => {
      const marker = node.type === 'bulletList' ? '- ' : `${start + i}. `;
      const innerIndent = indent + ' '.repeat(marker.length);
      const [first = innerIndent, ...remaining] = serializeLines(item.content || [], innerIndent);
      return [indent + marker + first.slice(innerIndent.length), ...remaining];
    });
  });

export const plainText = (doc) => serializeLines(doc.content || []).join('\n');

export const hasFormatting = (node) =>
  node.type === 'bulletList' ||
  node.type === 'orderedList' ||
  (node.marks?.length ?? 0) > 0 ||
  (node.content || []).some(hasFormatting);

// The document with each {field} that has a value replaced by it, as text; the formatting stays.
export const fillDocument = (node, values) => ({
  ...node,
  ...(node.text ? { text: interpolateText(node.text, values) } : {}),
  ...(node.content ? { content: node.content.map((child) => fillDocument(child, values)) } : {}),
});
