/** Self-hosted miniature railway scenes composed from the approved 3D renders. */
export const ART = {
  hero: "/art/title-hero.webp",
  map: "/art/route-map.webp",
  intro: "/art/meadow.webp",
  basic: "/art/village.webp",
  full: "/art/mountains.webp",
  ear: "/art/night-tunnel.webp",
  mixed: "/art/sea-bridge.webp",
} as const;

/** Cropped transparent sprites retain the model render and embedded materials. */
export const REMASTER_SPRITES = {
  popoDefault: "/art/3d/popo-default.webp",
  popoHappy: "/art/3d/popo-happy.webp",
  popoCurious: "/art/3d/popo-curious.webp",
  popoCounting: "/art/3d/popo-counting.webp",
  locomotive: "/art/3d/steam-locomotive.webp",
  centralStation: "/art/3d/station-central.webp",
  naturalStation: "/art/3d/station-natural.webp",
  tunnel: "/art/3d/tunnel.webp",
  flag: "/art/3d/destination-pennant.webp",
  buffer: "/art/3d/rail-buffer-stop.webp",
  routeIntro: "/art/3d/route-intro.webp",
  routeBasic: "/art/3d/route-basic.webp",
  routeFull: "/art/3d/route-full.webp",
  routeEar: "/art/3d/route-ear.webp",
  routeMixed: "/art/3d/route-mixed.webp",
  ticketDegree: "/art/3d/ticket-degree.webp",
  ticketRead: "/art/3d/ticket-read.webp",
  ticketMake: "/art/3d/ticket-make.webp",
  ticketEar: "/art/3d/ticket-ear.webp",
  ticketSemitone: "/art/3d/ticket-semitone.webp",
  notebook: "/art/3d/notebook.webp",
  ruler: "/art/3d/ruler.webp",
  stampFull: "/art/3d/stamp-full.webp",
  stampHalf: "/art/3d/stamp-half.webp",
} as const;

export const OFFLINE_ART = [...Object.values(ART), ...Object.values(REMASTER_SPRITES)];
