// TICO BOX - limpieza del portapapeles (el service worker no tiene acceso a él)
chrome.runtime.onMessage.addListener((msg, sender, sendResponse) => {
  if (msg.type !== 'offscreenClearClipboard') return;
  const buffer = document.getElementById('buffer');
  buffer.value = '';
  buffer.focus();
  document.execCommand('paste');
  // Solo se borra lo que copió la extensión, no algo copiado después.
  const own = buffer.value === msg.text;
  if (own) {
    // Un espacio: execCommand no copia una selección vacía.
    buffer.value = ' ';
    buffer.select();
    document.execCommand('copy');
  }
  buffer.value = '';
  sendResponse({ ok: true, cleared: own });
});
