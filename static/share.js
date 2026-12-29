// The share button opens the system share sheet (LinkedIn, X, Mensajes…) with the
// article's title and link. Where the browser has no share sheet it copies both
// to the clipboard and says so in the notice of the page. No model writes the post.
async function shareArticle(btn) {
  const title = btn.dataset.title || '';
  const url = btn.dataset.url || '';
  if (!url) return;
  if (typeof navigator.share === 'function') {
    try {
      await navigator.share({ title, url });
      return;
    } catch (error) {
      // Closing the sheet is not an error worth reporting.
      if (error && error.name === 'AbortError') return;
    }
  }
  const notice = document.getElementById('readStatus');
  const say = (text) => { notice.textContent = text; notice.hidden = !text; };
  try {
    await navigator.clipboard.writeText(title ? title + '\n' + url : url);
    say('Enlace copiado');
  } catch {
    say('No se pudo copiar');
  }
  setTimeout(() => say(''), 2000);
}
