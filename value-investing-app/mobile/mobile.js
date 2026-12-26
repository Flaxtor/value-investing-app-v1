const connectButton = document.querySelector('#connect-button');
const session = document.querySelector('#session');
const frame = document.querySelector('#desktop-frame');
const fullscreenButton = document.querySelector('#fullscreen-button');
const installButton = document.querySelector('#install-button');
const desktopUrl = new URL('../vnc.html?autoconnect=1&resize=scale', window.location.href);
let installPrompt;

function openSession() {
  frame.src = desktopUrl.href;
  session.hidden = false;
  document.body.classList.add('session-open');
  session.scrollIntoView({ block: 'start' });
}

connectButton.addEventListener('click', openSession);
document.querySelector('#reload-button').addEventListener('click', () => {
  frame.src = 'about:blank';
  window.setTimeout(() => { frame.src = desktopUrl.href; }, 50);
});
document.querySelector('#open-window').href = desktopUrl.href;

fullscreenButton.addEventListener('click', async () => {
  try {
    if (!document.fullscreenElement) {
      await session.requestFullscreen();
      fullscreenButton.textContent = 'Exit fullscreen';
      fullscreenButton.setAttribute('aria-label', 'Exit fullscreen');
    } else {
      await document.exitFullscreen();
    }
  } catch (error) {
    console.error('Fullscreen could not be enabled:', error);
  }
});
document.addEventListener('fullscreenchange', () => {
  if (!document.fullscreenElement) {
    fullscreenButton.textContent = 'Fullscreen';
    fullscreenButton.setAttribute('aria-label', 'Enter fullscreen');
  }
});

document.querySelector('#connection-origin').textContent = window.location.host || 'This device';

window.addEventListener('beforeinstallprompt', (event) => {
  event.preventDefault();
  installPrompt = event;
  installButton.hidden = false;
});
installButton.addEventListener('click', async () => {
  if (!installPrompt) return;
  await installPrompt.prompt();
  installPrompt = null;
  installButton.hidden = true;
});
window.addEventListener('appinstalled', () => { installButton.hidden = true; });

if ('serviceWorker' in navigator && window.isSecureContext) {
  navigator.serviceWorker.register('./service-worker.js').catch((error) => {
    console.error('AIVA offline shell could not be registered:', error);
  });
}
