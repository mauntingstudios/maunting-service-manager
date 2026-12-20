import type { AddonScope, ShopAddonCategory } from '@/api/shop'

/**
 * Der Umfang folgt der Kategorie. Dieselbe Zuordnung setzt das Backend in
 * `backend/services/shop_addon_service.py` durch (`_SERVER_CATEGORIES`,
 * `_ACCOUNT_CATEGORIES`, `_LEGACY_CATEGORIES`); ein anderer Umfang wird dort
 * abgelehnt.
 *
 * Servergebundene Extras (Slots, Backups, Platte) gelten fuer genau einen
 * Server. Rolle, KI-Kontingent und Tresor haengen am Konto. Die alte Kategorie
 * 'storage' hat keinen Umfang und steht auf der Legacy-Liste.
 */
const UMFANG: Record<ShopAddonCategory, AddonScope | null> = {
  role: 'account',
  ai_quota: 'account',
  vault: 'account',
  monitoring: 'account',
  slots: 'server',
  backups: 'server',
  disk: 'server',
  storage: null,
}

const KATEGORIE_LABEL_KEY: Record<ShopAddonCategory, string> = {
  ai_quota: 'settings.shop.addons.katAiQuota',
  slots: 'settings.shop.addons.katSlots',
  backups: 'settings.shop.addons.katBackups',
  disk: 'settings.shop.addons.katDisk',
  vault: 'settings.shop.addons.katVault',
  monitoring: 'settings.shop.addons.katMonitoring',
  storage: 'settings.shop.addons.katStorage',
  role: 'settings.shop.addons.katRole',
}

export function addonKategorieLabelKey(category: ShopAddonCategory): string {
  return KATEGORIE_LABEL_KEY[category] ?? 'settings.shop.addons.katRole'
}

export function umfangFuerKategorie(category: ShopAddonCategory): AddonScope | null {
  return UMFANG[category]
}

export function istServerKategorie(category: ShopAddonCategory): boolean {
  return UMFANG[category] === 'server'
}

/**
 * Meldet bestehende Add-ons, deren gespeicherter Umfang nicht zur Kategorie
 * passt (oder die als Server-Add-on eine Rolle tragen). Solche Zeilen werden
 * nur angezeigt und beim naechsten Speichern angepasst, nie geloescht.
 */
export function addonUmfangPasst(addon: {
  category: ShopAddonCategory
  scope: AddonScope | null
  role_id: number | null
}): boolean {
  const erwartet = UMFANG[addon.category]
  if (erwartet === null) return true
  if (addon.scope !== erwartet) return false
  if (erwartet === 'server' && addon.role_id !== null) return false
  return true
}
