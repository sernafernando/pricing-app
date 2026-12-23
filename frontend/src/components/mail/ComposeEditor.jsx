import { useEffect, useRef, useState } from 'react';
import { EditorContent, useEditor, useEditorState } from '@tiptap/react';
import StarterKit from '@tiptap/starter-kit';
import { Bold, Italic, Link2, List, ListOrdered } from 'lucide-react';
import { hasFormatting, plainText, toDocument } from './composeDocument';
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

const bodyOf = (editor, byHand) => {
  const doc = editor.getJSON();
  return { text: plainText(doc), html: hasFormatting(doc) ? editor.getHTML() : null, doc, byHand };
};

/**
 * The compose/reply message (TipTap): bold, italics, lists and links. The server sanitizes the HTML again on send.
 *
 * @param {object} props
 * @param {string} [props.initialText] The plain text it starts with (a draft's or a reply's); loaded as text only.
 * @param {{doc: object}} [props.replacement] Each new object replaces the whole message (undo brings it back).
 * @param {(body: {text: string, html: ?string, doc: object, byHand: boolean}) => void} props.onChange Called on every
 *   edit with the plain text, the document and, only when there is formatting, the HTML. `byHand`: not a replacement.
 */
export default function ComposeEditor({ initialText = '', replacement = null, onChange }) {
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
    onUpdate: ({ editor: e }) => notify.current(bodyOf(e, true)),
  });
  useEffect(() => {
    if (!editor || !replacement) return;
    editor.commands.setContent(replacement.doc, { emitUpdate: false });
    notify.current(bodyOf(editor, false));
  }, [editor, replacement]);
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
