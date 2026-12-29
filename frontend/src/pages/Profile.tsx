import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useSearchParams } from 'react-router-dom'
import {
  AlertTriangle,
  Bot,
  Clock,
  CreditCard,
  EyeOff,
  Globe,
  Layers,
  Link2,
  Mail,
  ReceiptText,
  Repeat,
  Shield,
  ShoppingBag,
  Smartphone,
  User,
  Users,
  Volume2,
} from 'lucide-react'
import { SettingsLayout, type SettingsSectionEintrag } from '@maunting/ui'

import { ProfilTab, type ProfilZielTab } from './profile/ProfilTab'
import { KontoTab } from './profile/KontoTab'
import { AktivitaetTab } from './profile/AktivitaetTab'
import { SammlungTab } from './profile/SammlungTab'
import { SicherheitTab } from './profile/SicherheitTab'
import { DevicesTab } from './profile/DevicesTab'
import { PrivatsphaereTab } from './profile/PrivatsphaereTab'
import { SocialTab } from './profile/SocialTab'
import { VerbindungenTab } from './profile/VerbindungenTab'
import { AudioTab } from './profile/AudioTab'
import { AiTab } from './profile/AiTab'
import { DomainsTab } from './profile/DomainsTab'
import { DangerZoneTab } from './profile/DangerZoneTab'
import { KontoBestellungen } from '@/shop/pages/konto/KontoBestellungen'
import { KontoBestellungDetail } from '@/shop/pages/konto/KontoBestellungDetail'
import { KontoRechnungen } from '@/shop/pages/konto/KontoRechnungen'
import { KontoZahlungsmethoden } from '@/shop/pages/konto/KontoZahlungsmethoden'
import { KontoAbos } from '@/shop/pages/konto/KontoAbos'
import { getPassesOverview } from '@/api/passes'
import { shopInvoiceApi, shopOrderApi } from '@/api/shop'
import { useHasPermission } from '@/hooks/useHasPermission'
import { useAuthStore } from '@/stores/authStore'
import { usePublicSettingsStore } from '@/stores/publicSettingsStore'

type TabId =
  | 'profile'
  | 'account'
  | 'activity'
  | 'collection'
  | 'security'
  | 'devices'
  | 'privacy'
  | 'social'
  | 'connections'
  | 'audio'
  | 'ai'
  | 'domains'
  | 'orders'
  | 'invoices'
  | 'payment-methods'
  | 'subscriptions'
  | 'danger'

const FRUEHERE_REITER: Record<string, TabId> = {
  password: 'security',
  '2fa': 'security',
  messenger: 'security',
  linked: 'connections',
  credentials: 'connections',
  milestones: 'activity',
  achievements: 'activity',
  stats: 'activity',
  sammlung: 'collection',
  privatsphaere: 'privacy',
  geraete: 'devices',
  bestellungen: 'orders',
  rechnungen: 'invoices',
  zahlungsmethoden: 'payment-methods',
  abos: 'subscriptions',
}

export function Profile() {
  const { t } = useTranslation()
  const [searchParams, setSearchParams] = useSearchParams()
  const canUseAi = useHasPermission('ai.chat.use')
  const canUseMessenger = useHasPermission('messenger.use')
  const canUseNotes = useHasPermission('notes.use')
  const canUseCalendar = useHasPermission('calendar.use')
  const canUsePasses = useHasPermission('passes.use')
  const publicSettings = usePublicSettingsStore()
  const kontoId = useAuthStore((s) => s.user?.id)
  const social = publicSettings.social_enabled && canUseMessenger
  const showCollection = publicSettings.passes_enabled && canUsePasses
  const showDeviceE2ee = social || (publicSettings.social_enabled && (canUseNotes || canUseCalendar))
  const canAccessAudio = canUseAi || social
  const [hatShopDaten, setHatShopDaten] = useState(false)

  // Kunden mit bestehenden Belegen oder Pass-Abo sollen ihre Abos auch dann sehen,
  // wenn der Shop abgeschaltet wurde.
  useEffect(() => {
    if (publicSettings.shop_enabled || !kontoId) {
      setHatShopDaten(false)
      return
    }
    let aktiv = true
    void Promise.allSettled([
      shopOrderApi.listOrders(),
      shopOrderApi.listSubscriptions(),
      shopInvoiceApi.list(),
      ...(publicSettings.passes_enabled && canUsePasses ? [getPassesOverview()] : []),
    ]).then((ergebnisse) => {
      if (!aktiv) return
      setHatShopDaten(
        ergebnisse.some((res) => {
          if (res.status !== 'fulfilled') return false
          if (Array.isArray(res.value)) return res.value.length > 0
          return Boolean(res.value && typeof res.value === 'object' && 'subscription' in res.value && res.value.subscription)
        }),
      )
    })
    return () => {
      aktiv = false
    }
  }, [publicSettings.shop_enabled, publicSettings.passes_enabled, canUsePasses, kontoId])

  const showShop = publicSettings.shop_enabled || hatShopDaten

  const sections: SettingsSectionEintrag<TabId>[] = [
    { id: 'profile', label: t('profile.tabs.profile'), icon: User, group: t('profile.groups.identitaet') },
    { id: 'account', label: t('profile.tabs.account'), icon: Mail, group: t('profile.groups.identitaet') },
    ...(social
      ? [{ id: 'activity' as const, label: t('profile.tabs.activity'), icon: Clock, group: t('profile.groups.identitaet') }]
      : []),
    ...(showCollection
      ? [{ id: 'collection' as const, label: t('profile.tabs.collection'), icon: Layers, group: t('profile.groups.identitaet') }]
      : []),
    { id: 'security', label: t('profile.tabs.security'), icon: Shield, group: t('profile.groups.schutz') },
    { id: 'devices', label: t('profile.tabs.devices'), icon: Smartphone, group: t('profile.groups.schutz') },
    ...(social
      ? [{ id: 'privacy' as const, label: t('profile.tabs.privacy'), icon: EyeOff, group: t('profile.groups.schutz') }]
      : []),
    ...(social
      ? [{ id: 'social' as const, label: t('profile.tabs.social'), icon: Users, group: t('profile.groups.schutz') }]
      : []),
    { id: 'connections', label: t('profile.tabs.connections'), icon: Link2, group: t('profile.groups.schutz') },
    ...(canAccessAudio
      ? [{ id: 'audio' as const, label: t('profile.tabs.audio'), icon: Volume2, group: t('profile.groups.arbeit') }]
      : []),
    ...(canUseAi
      ? [{ id: 'ai' as const, label: t('profile.tabs.ai'), icon: Bot, group: t('profile.groups.arbeit') }]
      : []),
    { id: 'domains', label: t('profile.tabs.domains'), icon: Globe, group: t('profile.groups.arbeit') },
    ...(showShop
      ? [
          { id: 'orders' as const, label: t('shop.konto.nav.bestellungen'), icon: ShoppingBag, group: t('profile.groups.shop') },
          { id: 'invoices' as const, label: t('shop.konto.nav.rechnungen'), icon: ReceiptText, group: t('profile.groups.shop') },
          { id: 'payment-methods' as const, label: t('shop.konto.nav.zahlungsmethoden'), icon: CreditCard, group: t('profile.groups.shop') },
          { id: 'subscriptions' as const, label: t('shop.konto.nav.abos'), icon: Repeat, group: t('profile.groups.shop') },
        ]
      : []),
    { id: 'danger', label: t('profile.tabs.danger'), icon: AlertTriangle, tone: 'danger', group: t('profile.groups.gefahr') },
  ]

  const wunsch = searchParams.get('tab') ?? ''
  const aufgeloest = FRUEHERE_REITER[wunsch] ?? wunsch
  const activeTab: TabId = sections.some((section) => section.id === aufgeloest)
    ? (aufgeloest as TabId)
    : 'profile'
  const orderParam = searchParams.get('order') ?? ''
  const orderId = /^\d+$/.test(orderParam) ? orderParam : null

  const waehle = (tab: TabId) => setSearchParams({ tab }, { replace: true })

  const handleOpenProfileTab = (target: ProfilZielTab) => {
    if (sections.some((section) => section.id === target)) {
      waehle(target)
    }
  }

  return (
    <div className="msm-page">
      <SettingsLayout
        sections={sections}
        active={activeTab}
        onChange={waehle}
        title={t('profile.title')}
        description={t('profile.subtitle')}
      >
        {activeTab === 'profile' && <ProfilTab social={social} onOpenTab={handleOpenProfileTab} />}
        {activeTab === 'account' && <KontoTab />}
        {activeTab === 'activity' && <AktivitaetTab />}
        {activeTab === 'collection' && showCollection && <SammlungTab />}
        {activeTab === 'security' && (
          <SicherheitTab
            social={social}
            showVault={false}
            initialTab={wunsch === 'messenger' ? 'messenger' : undefined}
          />
        )}
        {activeTab === 'devices' && <DevicesTab social={showDeviceE2ee} />}
        {activeTab === 'privacy' && social && <PrivatsphaereTab />}
        {activeTab === 'social' && social && <SocialTab />}
        {activeTab === 'connections' && <VerbindungenTab />}
        {activeTab === 'audio' && <AudioTab />}
        {activeTab === 'ai' && <AiTab />}
        {activeTab === 'domains' && <DomainsTab />}
        {activeTab === 'orders' && showShop && (
          orderId ? <KontoBestellungDetail bestellungId={orderId} /> : <KontoBestellungen />
        )}
        {activeTab === 'invoices' && showShop && <KontoRechnungen />}
        {activeTab === 'payment-methods' && showShop && <KontoZahlungsmethoden />}
        {activeTab === 'subscriptions' && showShop && <KontoAbos />}
        {activeTab === 'danger' && <DangerZoneTab />}
      </SettingsLayout>
    </div>
  )
}
