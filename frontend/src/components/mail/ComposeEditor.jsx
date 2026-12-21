import { useEffect, useRef, useState } from 'react';
import { EditorContent, useEditor, useEditorState } from '@tiptap/react';
import StarterKit from '@tiptap/starter-kit';
import { Bold, Italic, Link2, List, ListOrdered } from 'lucide-react';
import styles from './ComposeEditor.module.css';

// Only absolute http/https links: the server keeps no other (app/services/mail/compose_body.py).
const isSafeLink = (url) => {
  if (!/^https?:\/\/[^\s/]/i.test(url || '')) return false;
  try {
    return ['http:', 'https:'].includes(new URL(url).protocol);
  } catch {
    return false;
  }
};

// What the mail's formatting uses (S3): paragraphs, bold, italics, both lists and links.
const EXTENSIONS = [
  StarterKit.configure({
    heading: false,
    blockquote: false,
    code: false,
    codeBlock: false,
    horizontalRule: false,
    strike: false,
    underline: false,
    trailingNode: false, // it would add an empty line after a final list to the plain text
    link: {
      openOnClick: false,
      autolink: true,
      defaultProtocol: 'https',
      HTMLAttributes: { rel: null, target: null },
      isAllowedUri: isSafeLink,
    },
  }),
];

// Plain text in, one paragraph per line, built as nodes: the text is never parsed as HTML.
const toDocument = (text) => ({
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

const plainText = (doc) => serializeLines(doc.content || []).join('\n');

const hasFormatting = (node) =>
  node.type === 'bulletList' ||
  node.type === 'orderedList' ||
  (node.marks?.length ?? 0) > 0 ||
  (node.content || []).some(hasFormatting);

/**
 * The compose/reply message (TipTap): bold, italics, lists and links. The server sanitizes the HTML again on send.
 *
 * @param {object} props
 * @param {string} [props.initialText] The plain text it starts with (a draft's or a reply's); loaded as text only.
 * @param {(body: {text: string, html: ?string}) => void} props.onChange Called on every edit with the plain text
 *   and, only when there is formatting, the HTML.
 */
export default function ComposeEditor({ initialText = '', onChange }) {
  const notify = useRef(onChange);
  useEffect(() => {
    notify.current = onChange;
  }, [onChange]);
  const [link, setLink] = useState(null); // the URL being typed, when the link box is open
  const [errorLink, setErrorLink] = useState(null);
  const editor = useEditor({
    extensions: EXTENSIONS,
    content: toDocument(initialText),
    editorProps: { attributes: { 'aria-label': 'Mensaje', role: 'textbox', 'aria-multiline': 'true' } },
    onUpdate: ({ editor: e }) => {
      const json = e.getJSON();
      notify.current({ text: plainText(json), html: hasFormatting(json) ? e.getHTML() : null });
    },
  });
  const active = useEditorState({
    editor,
    selector: (ctx) => ({
      bold: ctx.editor?.isActive('bold') ?? false,
      italic: ctx.editor?.isActive('italic') ?? false,
      bulletList: ctx.editor?.isActive('bulletList') ?? false,
      orderedList: ctx.editor?.isActive('orderedList') ?? false,
      link: ctx.editor?.isActive('link') ?? false,
    }),
  });

  const closeLink = () => {
    setLink(null);
    setErrorLink(null);
  };

  const applyLink = () => {
    const value = (link || '').trim();
    if (!value) {
      editor.chain().focus().extendMarkRange('link').unsetLink().run();
      closeLink();
      return;
    }
    // "example.org" is taken as https; anything with another scheme is refused, never rewritten.
    const url = /^[a-z][a-z0-9+.-]*:(?!\d)/i.test(value) ? value : `https://${value}`;
    if (!isSafeLink(url)) {
      setErrorLink('El link tiene que empezar con http:// o https://');
      return;
    }
    if (editor.state.selection.empty && !editor.isActive('link')) {
      editor.chain().focus().insertContent({ type: 'text', text: url, marks: [{ type: 'link', attrs: { href: url } }] }).run();
    } else {
      editor.chain().focus().extendMarkRange('link').setLink({ href: url }).run();
    }
    closeLink();
  };

  const button = (label, Icon, action, pressed) => (
    <button
      type="button"
      className={`${styles.herramienta} ${pressed ? styles.herramientaActiva : ''}`}
      aria-label={label}
      aria-pressed={Boolean(pressed)}
      onMouseDown={(e) => e.preventDefault()}
      onClick={action}
    >
      <Icon size={14} aria-hidden="true" />
    </button>
  );

  return (
    <div className={styles.editor}>
      <div className={styles.herramientas} role="toolbar" aria-label="Formato del mensaje">
        {button('Negrita', Bold, () => editor.chain().focus().toggleBold().run(), active?.bold)}
        {button('Cursiva', Italic, () => editor.chain().focus().toggleItalic().run(), active?.italic)}
        {button('Lista con viñetas', List, () => editor.chain().focus().toggleBulletList().run(), active?.bulletList)}
        {button('Lista numerada', ListOrdered, () => editor.chain().focus().toggleOrderedList().run(), active?.orderedList)}
        {button('Link', Link2, () => setLink(editor.getAttributes('link').href || ''), active?.link)}
        {link !== null && (
          <span className={styles.linkCaja}>
            <input
              aria-label="Dirección del link"
              className={styles.linkInput}
              placeholder="https://"
              value={link}
              aria-invalid={Boolean(errorLink)}
              onChange={(e) => {
                setLink(e.target.value);
                setErrorLink(null);
              }}
              onKeyDown={(e) => {
                if (e.key === 'Enter') {
                  e.preventDefault();
                  applyLink();
                } else if (e.key === 'Escape') {
                  e.preventDefault();
                  closeLink();
                  editor.commands.focus();
                }
              }}
            />
            <button type="button" className={styles.linkBoton} onClick={applyLink}>
              Aplicar
            </button>
            {errorLink && (
              <span role="alert" className={styles.linkError}>
                {errorLink}
              </span>
            )}
          </span>
        )}
      </div>
      <EditorContent editor={editor} className={styles.lienzo} />
    </div>
  );
}
