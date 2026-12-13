import type { PassQuestModule, PassQuestType } from '@/api/passes'

export type QuestCategoryId =
  | 'general'
  | 'server'
  | 'ai'
  | 'social'
  | 'docs'
  | 'notes'
  | 'calendar'
  | 'teams'
  | 'vault'
  | 'shop'
  | 'custom'

export interface QuestTypeCatalogEntry {
  questType: PassQuestType
  category: QuestCategoryId
  requiredModule: PassQuestModule | null
  supportsTargetCount: boolean
  defaultTargetCount: number
  defaultXp: number
  defaultPeriod: 'daily' | 'weekly' | 'season'
}

export const QUEST_CATEGORY_ORDER: readonly QuestCategoryId[] = [
  'general',
  'server',
  'ai',
  'social',
  'docs',
  'notes',
  'calendar',
  'teams',
  'vault',
  'shop',
  'custom',
] as const

export const QUEST_TYPE_CATALOG: readonly QuestTypeCatalogEntry[] = [
  {
    questType: 'daily_checkin',
    category: 'general',
    requiredModule: null,
    supportsTargetCount: false,
    defaultTargetCount: 1,
    defaultXp: 25,
    defaultPeriod: 'daily',
  },
  {
    questType: 'profile_update',
    category: 'general',
    requiredModule: null,
    supportsTargetCount: true,
    defaultTargetCount: 1,
    defaultXp: 50,
    defaultPeriod: 'season',
  },
  {
    questType: 'server_start',
    category: 'server',
    requiredModule: 'server',
    supportsTargetCount: true,
    defaultTargetCount: 1,
    defaultXp: 40,
    defaultPeriod: 'daily',
  },
  {
    questType: 'server_command',
    category: 'server',
    requiredModule: 'server',
    supportsTargetCount: true,
    defaultTargetCount: 5,
    defaultXp: 50,
    defaultPeriod: 'daily',
  },
  {
    questType: 'backup_action',
    category: 'server',
    requiredModule: 'server',
    supportsTargetCount: true,
    defaultTargetCount: 1,
    defaultXp: 60,
    defaultPeriod: 'daily',
  },
  {
    questType: 'mod_install',
    category: 'server',
    requiredModule: 'server',
    supportsTargetCount: true,
    defaultTargetCount: 1,
    defaultXp: 75,
    defaultPeriod: 'weekly',
  },
  {
    questType: 'ai_chat',
    category: 'ai',
    requiredModule: 'ai',
    supportsTargetCount: true,
    defaultTargetCount: 3,
    defaultXp: 50,
    defaultPeriod: 'daily',
  },
  {
    questType: 'ai_voice',
    category: 'ai',
    requiredModule: 'ai',
    supportsTargetCount: true,
    defaultTargetCount: 1,
    defaultXp: 75,
    defaultPeriod: 'weekly',
  },
  {
    questType: 'social_message',
    category: 'social',
    requiredModule: 'social',
    supportsTargetCount: true,
    defaultTargetCount: 5,
    defaultXp: 50,
    defaultPeriod: 'daily',
  },
  {
    questType: 'social_story',
    category: 'social',
    requiredModule: 'social',
    supportsTargetCount: true,
    defaultTargetCount: 1,
    defaultXp: 60,
    defaultPeriod: 'daily',
  },
  {
    questType: 'social_friend',
    category: 'social',
    requiredModule: 'social',
    supportsTargetCount: true,
    defaultTargetCount: 1,
    defaultXp: 100,
    defaultPeriod: 'weekly',
  },
  {
    questType: 'docs_action',
    category: 'docs',
    requiredModule: 'docs',
    supportsTargetCount: true,
    defaultTargetCount: 1,
    defaultXp: 60,
    defaultPeriod: 'daily',
  },
  {
    questType: 'notes_action',
    category: 'notes',
    requiredModule: 'notes',
    supportsTargetCount: true,
    defaultTargetCount: 2,
    defaultXp: 40,
    defaultPeriod: 'daily',
  },
  {
    questType: 'calendar_action',
    category: 'calendar',
    requiredModule: 'calendar',
    supportsTargetCount: true,
    defaultTargetCount: 1,
    defaultXp: 50,
    defaultPeriod: 'weekly',
  },
  {
    questType: 'team_action',
    category: 'teams',
    requiredModule: 'teams',
    supportsTargetCount: true,
    defaultTargetCount: 1,
    defaultXp: 100,
    defaultPeriod: 'season',
  },
  {
    questType: 'vault_check',
    category: 'vault',
    requiredModule: 'vault',
    supportsTargetCount: true,
    defaultTargetCount: 1,
    defaultXp: 50,
    defaultPeriod: 'weekly',
  },
  {
    questType: 'shop_order',
    category: 'shop',
    requiredModule: 'shop',
    supportsTargetCount: true,
    defaultTargetCount: 1,
    defaultXp: 150,
    defaultPeriod: 'season',
  },
  {
    questType: 'link_visit',
    category: 'custom',
    requiredModule: null,
    supportsTargetCount: false,
    defaultTargetCount: 1,
    defaultXp: 50,
    defaultPeriod: 'season',
  },
  {
    questType: 'secret_code',
    category: 'custom',
    requiredModule: null,
    supportsTargetCount: false,
    defaultTargetCount: 1,
    defaultXp: 100,
    defaultPeriod: 'season',
  },
  {
    questType: 'manual',
    category: 'custom',
    requiredModule: null,
    supportsTargetCount: false,
    defaultTargetCount: 1,
    defaultXp: 100,
    defaultPeriod: 'season',
  },
] as const

export function findQuestCatalogEntry(questType: PassQuestType): QuestTypeCatalogEntry {
  return (
    QUEST_TYPE_CATALOG.find((e) => e.questType === questType) ??
    QUEST_TYPE_CATALOG[0]
  )
}

export function isCategoryEnabled(
  category: QuestCategoryId,
  activeModules?: Record<string, boolean>,
): boolean {
  if (!activeModules) return true
  if (category === 'general' || category === 'custom') return true
  if (category in activeModules) {
    return activeModules[category] !== false
  }
  return true
}
