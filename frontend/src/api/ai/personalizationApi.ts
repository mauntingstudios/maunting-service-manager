import { api } from '../client'

export type AiStylePreset = 'singra' | 'casual' | 'professional' | 'concise'

export interface AiPersonalizationSettings {
  style_preset: AiStylePreset
  custom_instructions: string
}

export const AI_STYLE_PRESETS: readonly AiStylePreset[] = [
  'singra',
  'casual',
  'professional',
  'concise',
]

export const AI_CUSTOM_INSTRUCTIONS_MAX_CHARS = 1500

export const personalizationApi = {
  getPersonalization: () =>
    api<AiPersonalizationSettings>('/ai/settings/personalization'),
  updatePersonalization: (payload: AiPersonalizationSettings) =>
    api<AiPersonalizationSettings>('/ai/settings/personalization', {
      method: 'PUT',
      body: JSON.stringify(payload),
    }),
}
