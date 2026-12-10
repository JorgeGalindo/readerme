// Lock-screen title and controls for the tab's spoken summary.
(function () {
  const player = document.querySelector('.audio-player');
  if (!player || !('mediaSession' in navigator)) return;
  player.addEventListener('play', () => {
    navigator.mediaSession.metadata = new MediaMetadata({ title: player.dataset.title, artist: 'readerme' });
    const seek = (d) => () => { player.currentTime = Math.max(0, Math.min(player.duration || 0, player.currentTime + d)); };
    navigator.mediaSession.setActionHandler('play', () => player.play());
    navigator.mediaSession.setActionHandler('pause', () => player.pause());
    navigator.mediaSession.setActionHandler('seekbackward', seek(-15));
    navigator.mediaSession.setActionHandler('seekforward', seek(15));
  });
})();
