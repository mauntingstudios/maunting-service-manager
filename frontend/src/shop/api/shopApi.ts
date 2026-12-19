import { SanitizedApiError } from '@/api/client'
import { isSafeHttpUrl, istStripeNichtKonfiguriert } from '../safeUrl'
import {
  shopOrderApi,
  type ShortDurationDays,
  type ShopEntitlementDto,
  type ShopIdempotentRequestOptions,
  type ShopSubscriptionDto,
} from '@/api/shop'
import type { CheckoutWiderrufState } from '@/components/passes/CheckoutWiderrufCheckboxen'
import type {
  Entitlement,
  GraceBackup,
  Order,
  Subscription,
  SubscriptionDeletionMode,
} from './types'

export interface CancelSubscriptionOptions {
  deletionMode?: SubscriptionDeletionMode
  confirmServerName?: string
}

export interface ShopApi {
  listOrders(): Promise<Order[]>
  getOrder(id: string): Promise<Order | undefined>
  listSubscriptions(): Promise<Subscription[]>
  cancelSubscription(id: string, options?: CancelSubscriptionOptions): Promise<Subscription>
  extendSubscription?(
    id: string,
    months?: 1 | 3 | 12,
    durationDays?: ShortDurationDays | null,
    options?: ShopIdempotentRequestOptions,
    widerruf?: CheckoutWiderrufState,
  ): Promise<{ orderNumber: string; checkoutUrl?: string }>
  listEntitlements(): Promise<Entitlement[]>
  listEntitlementBackups?(id: string): Promise<GraceBackup[]>
  entitlementBackupDownloadUrl?(entitlementId: string, backupId: number): string
  purgeEntitlementNow(id: string, confirmServerName: string): Promise<Entitlement>
  pauseEntitlement?(id: string): Promise<Entitlement>
  resumeEntitlement?(id: string): Promise<Entitlement>
}

function subscriptionAusApi(dto: ShopSubscriptionDto): Subscription {
  return {
    id: String(dto.id),
    addonId: dto.addon_id ?? null,
    gameType: dto.game_type ?? null,
    bezeichnung: dto.name,
    status: dto.status,
    intervall: 'month',
    billingMode: dto.billing_mode ?? 'subscription',
    naechsteZahlung: dto.current_period_end.slice(0, 10),
    preisCent: dto.monthly_gross_cents,
    cancelAtPeriodEnd: dto.cancel_at_period_end,
    deleteServerOnEnd: dto.delete_server_on_end ?? false,
    serverEntitlementId: dto.server_entitlement_id ?? null,
    serverName: dto.server_name ?? null,
    canImmediateDelete: dto.can_immediate_delete ?? false,
  }
}

function entitlementAusApi(dto: ShopEntitlementDto): Entitlement {
  return {
    id: String(dto.id),
    art: dto.kind === 'role' ? 'rolle' : dto.kind,
    bezeichnung: dto.label,
    status: dto.status,
    serverId: dto.server_id ?? undefined,
    serverName: dto.server_name ?? null,
    provisioningStatus: dto.provisioning_status,
    provisioningError: dto.provisioning_error ?? null,
    extraStorageMb: dto.extra_storage_mb ?? null,
    diskAppliedGb: dto.disk_applied_gb ?? null,
    extraBackups: dto.extra_backups ?? null,
    backupUsed: dto.backup_used ?? null,
    purgeAfter: dto.purge_after ?? null,
    purgeReason: dto.purge_reason ?? null,
    purgedAt: dto.purged_at ?? null,
    canCustomerPurgeNow: dto.can_customer_purge_now ?? false,
    pausedAt: dto.paused_at ?? null,
    pauseDaysUsed: dto.pause_days_used ?? 0,
  }
}

function orderAusApi(dto: Awaited<ReturnType<typeof shopOrderApi.getOrder>>): Order {
  return {
    id: String(dto.id),
    nummer: dto.number,
    status: dto.status,
    erstelltAm: dto.created_at,
    bezahltAm: dto.paid_at,
    spielId: dto.items[0]?.game_type ?? '',
    positionen: dto.items.map((item) => ({
      id: String(item.id),
      kind: item.kind,
      bezeichnung: item.name,
      menge: item.quantity,
      einzelpreisCent: item.unit_price_cents,
      steuersatzProzent: item.tax_rate_percent,
      gesamtCent: item.gross_cents,
      standortAufpreisCent: item.node_surcharge_cents ?? 0,
    })),
    nettoCent: dto.net_cents,
    steuerCent: dto.tax_cents,
    bruttoCent: dto.gross_cents,
    rabattProzent: dto.discount_percent ?? 0,
    monate: dto.months,
    provisioningStatus: dto.provisioning_status ?? null,
  }
}

export const shopApi: ShopApi = {
  listOrders: async () => (await shopOrderApi.listOrders()).map(orderAusApi),
  getOrder: async (id) => {
    try {
      return orderAusApi(await shopOrderApi.getOrder(id))
    } catch {
      return undefined
    }
  },
  listSubscriptions: async () =>
    (await shopOrderApi.listSubscriptions()).map(subscriptionAusApi),
  cancelSubscription: async (id, options) => {
    const mode = options?.deletionMode ?? 'grace_period'
    if (mode === 'grace_period') {
      return subscriptionAusApi(await shopOrderApi.cancelSubscription(id))
    }
    return subscriptionAusApi(
      await shopOrderApi.cancelSubscription(id, {
        deletion_mode: mode,
        ...(options?.confirmServerName
          ? { confirm_server_name: options.confirmServerName }
          : {}),
      }),
    )
  },
  listEntitlements: async () =>
    (await shopOrderApi.listEntitlements()).map(entitlementAusApi),
  extendSubscription: async (id, months = 1, durationDays, options, widerruf) => {
    const order = await shopOrderApi.extendSubscription(
      id,
      months,
      durationDays ?? undefined,
      options,
    )
    try {
      const stripe = await shopOrderApi.checkout(order.id, widerruf)
      if (!isSafeHttpUrl(stripe.checkout_url)) {
        throw new SanitizedApiError('Ungueltige Checkout-Adresse', { status: 502 })
      }
      return { orderNumber: order.number, checkoutUrl: stripe.checkout_url }
    } catch (error) {
      if (!istStripeNichtKonfiguriert(error)) {
        throw error
      }
    }
    const paid = await shopOrderApi.payDemo(order.id, widerruf)
    return { orderNumber: paid.number }
  },
  listEntitlementBackups: async (id) =>
    (await shopOrderApi.listEntitlementBackups(id)).map((row) => ({
      id: row.id,
      name: row.name,
      sizeMb: row.size_mb,
      createdAt: row.created_at,
      encrypted: row.encrypted,
      downloadable: row.downloadable,
    })),
  entitlementBackupDownloadUrl: (entitlementId, backupId) =>
    shopOrderApi.entitlementBackupDownloadUrl(entitlementId, backupId),
  purgeEntitlementNow: async (id, confirmServerName) =>
    entitlementAusApi(await shopOrderApi.purgeEntitlementNow(id, confirmServerName)),
  pauseEntitlement: async (id) =>
    entitlementAusApi(await shopOrderApi.pauseEntitlement(id)),
  resumeEntitlement: async (id) =>
    entitlementAusApi(await shopOrderApi.resumeEntitlement(id)),
}
