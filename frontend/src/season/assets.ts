/**
 * Die lokalen Event-Assets. Sie liegen in `frontend/public/season` und damit
 * in allen drei Builds (Web, Pontis, MSS). Die Standard-Logos bleiben
 * unangetastet; diese Dateien kommen nur zum Zug, wenn `data-season` aktiv ist.
 */
export const SEASON_ASSETS = {
  birthday: {
    logoMsm: '/season/birthday-logo-msm.png',
    logoPontis: '/season/birthday-logo-pontis.png',
    logoSingra: '/season/birthday-logo-singra.png',
    hintergrund: '/season/birthday-hintergrund.png',
  },
  halloween: {
    logoMsm: '/season/halloween-logo-msm.png',
    logoPontis: '/season/halloween-logo-pontis.png',
    logoSingra: '/season/halloween-logo-singra.png',
    hintergrund: '/season/halloween-hintergrund.png',
  },
  christmas: {
    logoMsm: '/season/christmas-logo-msm.png',
    logoPontis: '/season/christmas-logo-pontis.png',
    logoSingra: '/season/christmas-logo-singra.png',
    hintergrund: '/season/christmas-hintergrund.png',
  },
} as const
