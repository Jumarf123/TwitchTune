const MAX_PROJECTION_MS = 1050;
const STALE_DRIFT_MS = 520;
const CORRECTION_MS = 650;

export function playbackPosition(anchor, time) {
  const elapsed = anchor.playing ? Math.min(MAX_PROJECTION_MS, Math.max(0, time - anchor.at)) : 0;
  const correction = anchor.correction * Math.max(0, 1 - elapsed / CORRECTION_MS);
  return Math.max(0, Math.min(anchor.duration, anchor.position + elapsed + correction));
}

export function playbackAnchor(previous, player, time) {
  const samePlay = previous && previous.playing && player.playing &&
    previous.transportRevision === player.transportRevision;
  const drift = samePlay ? playbackPosition(previous, time) - player.position : 0;
  return {
    position: player.position, duration: player.duration, playing: player.playing,
    transportRevision: player.transportRevision, at: time,
    correction: Math.abs(drift) <= STALE_DRIFT_MS ? drift : 0,
  };
}
