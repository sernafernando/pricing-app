/** Opens a file already read, in a tab, or downloads it with `filename`. */
export function openBlob(blob, { filename, tab }) {
  const link = document.createElement('a');
  link.href = URL.createObjectURL(blob);
  if (tab) link.target = '_blank';
  else link.download = filename;
  link.rel = 'noopener';
  document.body.appendChild(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(link.href), 60_000); // the new tab is still reading it
}
