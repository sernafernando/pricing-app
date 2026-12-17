import { useEffect, useRef, useState } from 'react';
import { EditorContent, Mark, mergeAttributes, useEditor, useEditorState } from '@tiptap/react';
import StarterKit from '@tiptap/starter-kit';
import { Bold, Italic, Link2, Underline } from 'lucide-react';
import styles from './Firma.module.css';

// A plain text color, the one style the server keeps on a signature (app/services/mail/firmas.py).
const Color = Mark.create({
  name: 'color',
  addAttributes() {
    return {
      color: {
        default: null,
        parseHTML: (el) => el.style.color || null,
        renderHTML: (attrs) => (attrs.color ? { style: `color: ${attrs.color}` } : {}),
      },
    };
  },
  parseHTML() {
    return [{ tag: 'span', getAttrs: (el) => (el.style.color ? {} : false) }];
  },
  renderHTML({ HTMLAttributes }) {
    return ['span', mergeAttributes(HTMLAttributes), 0];
  },
});

// Only what a signature uses (S5): paragraphs, bold, italics, underline, links and color.
const EXTENSIONES = [
  StarterKit.configure({
    heading: false,
    blockquote: false,
    bulletList: false,
    orderedList: false,
    listItem: false,
    listKeymap: false,
    code: false,
    codeBlock: false,
    horizontalRule: false,
    link: { openOnClick: false, autolink: true, HTMLAttributes: { rel: null, target: null } },
  }),
  Color,
];

const LINK = /^(https?:\/\/|mailto:|tel:)/i;

/**
 * The signature as it goes out: the logo, a grey divider and the text, which is edited in place (TipTap). The text
 * is sanitized again by the server on save and on send; this editor only offers what the server keeps.
 * Remount it (`key`) to load other content.
 *
 * @param {object} props
 * @param {{logo_url: ?string, contenido: string}} props.valor
 * @param {(contenido: string) => void} props.onTexto Called with the text's HTML on every edit.
 * @param {string} [props.etiqueta] The editor's accessible name.
 */
export default function EditorFirma({ valor, onTexto, etiqueta = 'Texto de la firma' }) {
  // The editor keeps the callback it was created with: read the current one through a ref.
  const avisar = useRef(onTexto);
  useEffect(() => {
    avisar.current = onTexto;
  }, [onTexto]);
  const [link, setLink] = useState(null); // the URL being typed, when the link box is open
  const editor = useEditor({
    extensions: EXTENSIONES,
    content: valor.contenido || '',
    editorProps: { attributes: { 'aria-label': etiqueta, role: 'textbox', 'aria-multiline': 'true' } },
    onUpdate: ({ editor: e }) => avisar.current(e.getHTML()),
  });
  const activo = useEditorState({
    editor,
    selector: (ctx) => ({
      bold: ctx.editor?.isActive('bold') ?? false,
      italic: ctx.editor?.isActive('italic') ?? false,
      underline: ctx.editor?.isActive('underline') ?? false,
      link: ctx.editor?.isActive('link') ?? false,
    }),
  });

  const aplicarLink = () => {
    const url = (link || '').trim();
    const cadena = editor.chain().focus().extendMarkRange('link');
    if (!url) cadena.unsetLink().run();
    else if (LINK.test(url)) cadena.setLink({ href: url }).run();
    else cadena.setLink({ href: `https://${url}` }).run();
    setLink(null);
  };

  const boton = (nombre, Icono, accion, presionado) => (
    <button
      type="button"
      className={`${styles.herramienta} ${presionado ? styles.herramientaActiva : ''}`}
      aria-label={nombre}
      aria-pressed={presionado}
      onMouseDown={(e) => e.preventDefault()}
      onClick={accion}
    >
      <Icono size={14} aria-hidden="true" />
    </button>
  );

  return (
    <div className={styles.editor}>
      <div className={styles.herramientas} role="toolbar" aria-label="Formato de la firma">
        {boton('Negrita', Bold, () => editor.chain().focus().toggleBold().run(), activo?.bold)}
        {boton('Cursiva', Italic, () => editor.chain().focus().toggleItalic().run(), activo?.italic)}
        {boton('Subrayado', Underline, () => editor.chain().focus().toggleUnderline().run(), activo?.underline)}
        {boton('Link', Link2, () => setLink(editor.getAttributes('link').href || ''), activo?.link)}
        <label className={styles.color}>
          <span className={styles.oculto}>Color del texto</span>
          <input
            type="color"
            aria-label="Color del texto"
            className={styles.colorInput}
            onChange={(e) => editor.chain().focus().setMark('color', { color: e.target.value }).run()}
          />
        </label>
        {link !== null && (
          <span className={styles.linkCaja}>
            <input
              aria-label="Dirección del link"
              className={styles.linkInput}
              placeholder="https://"
              value={link}
              onChange={(e) => setLink(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter') {
                  e.preventDefault();
                  aplicarLink();
                }
              }}
            />
            <button type="button" className={styles.linkBoton} onClick={aplicarLink}>
              Aplicar
            </button>
          </span>
        )}
      </div>
      <div className={styles.lienzo}>
        {valor.logo_url && (
          <>
            <img className={styles.logo} src={valor.logo_url} alt="Logo de la firma" width={90} />
            <span className={styles.divisor} aria-hidden="true" />
          </>
        )}
        <EditorContent editor={editor} className={styles.texto} />
      </div>
    </div>
  );
}
