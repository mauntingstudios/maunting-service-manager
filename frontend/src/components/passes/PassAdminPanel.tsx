import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Pencil, Plus, ShieldAlert, Trash2, Unlock } from 'lucide-react'
import { Badge, Button, Dropdown, Input, Textarea, Zustandsflaeche } from '@maunting/ui'
import {
  deletePassAdmin,
  deleteQuestAdmin,
  deleteTierAdmin,
  grantPaidPassAdmin,
  revokeRewardAdmin,
  type AccountLevelResponse,
  type PassDetailResponse,
  type PassQuestResponse,
  type PassTierResponse,
} from '@/api/passes'
import { SanitizedApiError } from '@/api/client'
import { confirm } from '@/stores/confirmStore'
import { toast } from '@/stores/toastStore'
import { PassHero } from './PassHero'
import { PassFormDialog, QuestFormDialog, TierFormDialog } from './PassAdminDialogs'
import { renderPassRewardIcon } from './passHelpers'

export interface PassAdminPanelProps {
  passes: PassDetailResponse[]
  defaultPassName: string
  accountLevel: AccountLevelResponse
  onRefresh: () => Promise<void>
}

export function PassAdminPanel({
  passes,
  defaultPassName,
  accountLevel,
  onRefresh,
}: PassAdminPanelProps) {
  const { t } = useTranslation()
  const [selectedId, setSelectedId] = useState<number | null>(() => passes[0]?.id ?? null)
  const selectedPass = passes.find((p) => p.id === selectedId) ?? passes[0] ?? null

  const [passDialogOpen, setPassDialogOpen] = useState(false)
  const [editingPass, setEditingPass] = useState<PassDetailResponse | null>(null)

  const [tierDialogOpen, setTierDialogOpen] = useState(false)
  const [editingTier, setEditingTier] = useState<PassTierResponse | null>(null)

  const [questDialogOpen, setQuestDialogOpen] = useState(false)
  const [editingQuest, setEditingQuest] = useState<PassQuestResponse | null>(null)

  const [grantUserId, setGrantUserId] = useState('')
  const [granting, setGranting] = useState(false)

  const [revokeRewardId, setRevokeRewardId] = useState('')
  const [revokeReason, setRevokeReason] = useState('')
  const [revoking, setRevoking] = useState(false)

  const handleDeletePass = async (pass: PassDetailResponse) => {
    const ok = await confirm({
      title: t('passes.admin.deletePass'),
      message: t('passes.admin.deletePassConfirm', { title: pass.title }),
      danger: true,
    })
    if (!ok) return
    try {
      await deletePassAdmin(pass.id)
      toast.success(t('passes.admin.passDeleted'))
      setSelectedId(null)
      await onRefresh()
    } catch (err: unknown) {
      toast.error(err instanceof SanitizedApiError ? err.message : t('passes.loadFailed'))
    }
  }

  const handleDeleteTier = async (tierId: number) => {
    try {
      await deleteTierAdmin(tierId)
      toast.success(t('passes.admin.tierDeleted'))
      await onRefresh()
    } catch (err: unknown) {
      toast.error(err instanceof SanitizedApiError ? err.message : t('passes.loadFailed'))
    }
  }

  const handleDeleteQuest = async (questId: number) => {
    try {
      await deleteQuestAdmin(questId)
      toast.success(t('passes.admin.questDeleted'))
      await onRefresh()
    } catch (err: unknown) {
      toast.error(err instanceof SanitizedApiError ? err.message : t('passes.loadFailed'))
    }
  }

  const handleGrantPaid = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!selectedPass) return
    const uid = Number(grantUserId.trim())
    if (!Number.isInteger(uid) || uid < 1) return
    setGranting(true)
    try {
      await grantPaidPassAdmin(selectedPass.id, uid)
      toast.success(t('passes.admin.grantSuccess'))
      setGrantUserId('')
      await onRefresh()
    } catch (err: unknown) {
      toast.error(err instanceof SanitizedApiError ? err.message : t('passes.loadFailed'))
    } finally {
      setGranting(false)
    }
  }

  const handleRevokeReward = async (e: React.FormEvent) => {
    e.preventDefault()
    const rid = Number(revokeRewardId.trim())
    const cleanReason = revokeReason.trim()
    if (!cleanReason) {
      toast.error(t('passes.admin.revokeReasonRequired'))
      return
    }
    if (!Number.isInteger(rid) || rid < 1) return
    setRevoking(true)
    try {
      await revokeRewardAdmin(rid, cleanReason)
      toast.success(t('passes.admin.revokeSuccess'))
      setRevokeRewardId('')
      setRevokeReason('')
      await onRefresh()
    } catch (err: unknown) {
      toast.error(err instanceof SanitizedApiError ? err.message : t('passes.loadFailed'))
    } finally {
      setRevoking(false)
    }
  }

  return (
    <div className="space-y-6">
      <div className="msm-card flex flex-wrap items-center justify-between gap-3 rounded-2xl border border-outline-variant/35 bg-surface-container-low/80 p-4">
        <div className="flex min-w-0 flex-1 flex-wrap items-center gap-3">
          <h3 className="font-headline text-base font-semibold text-on-surface">
            {t('passes.admin.heading')}
          </h3>
          {passes.length > 0 && (
            <div className="w-64 max-w-full">
              <Dropdown
                value={selectedPass ? String(selectedPass.id) : ''}
                onChange={(val) => setSelectedId(Number(val))}
                options={passes.map((p) => ({
                  value: String(p.id),
                  label: `${p.title} (${t(`passes.status.${p.status}`)})`,
                }))}
                aria-label={t('passes.admin.passesList')}
              />
            </div>
          )}
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <Button
            type="button"
            variant="primary"
            size="sm"
            className="gap-1.5"
            onClick={() => {
              setEditingPass(null)
              setPassDialogOpen(true)
            }}
          >
            <Plus className="h-4 w-4" aria-hidden="true" />
            <span>{t('passes.admin.createPass')}</span>
          </Button>
          {selectedPass && (
            <>
              <Button
                type="button"
                variant="secondary"
                size="sm"
                className="gap-1.5"
                onClick={() => {
                  setEditingPass(selectedPass)
                  setPassDialogOpen(true)
                }}
              >
                <Pencil className="h-3.5 w-3.5" aria-hidden="true" />
                <span>{t('passes.admin.editPass')}</span>
              </Button>
              <Button
                type="button"
                variant="destructive"
                size="sm"
                className="gap-1.5"
                onClick={() => void handleDeletePass(selectedPass)}
              >
                <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
                <span>{t('passes.admin.deletePass')}</span>
              </Button>
            </>
          )}
        </div>
      </div>

      {!selectedPass ? (
        <Zustandsflaeche
          art="leer"
          titel={t('passes.admin.heading')}
          text={t('passes.admin.selectPassPrompt')}
        />
      ) : (
        <>
          <section className="space-y-2" aria-labelledby="pass-admin-preview-heading">
            <h4
              id="pass-admin-preview-heading"
              className="text-xs font-semibold uppercase tracking-wider text-on-surface-variant"
            >
              {t('passes.admin.previewHeading')}
            </h4>
            <PassHero
              pass={selectedPass}
              defaultPassName={defaultPassName}
              accountLevel={accountLevel}
              claimableCount={0}
              checkingIn={false}
              claimingAll={false}
              previewOnly
            />
          </section>

          <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
            {/* Tiers CRUD */}
            <section className="msm-card space-y-3 rounded-2xl border border-outline-variant/35 bg-surface-container-low/80 p-4">
              <div className="flex items-center justify-between gap-2">
                <h4 className="font-headline text-sm font-semibold text-on-surface">
                  {t('passes.admin.tiersHeading')}
                </h4>
                <Button
                  type="button"
                  size="sm"
                  variant="secondary"
                  className="gap-1"
                  onClick={() => {
                    setEditingTier(null)
                    setTierDialogOpen(true)
                  }}
                >
                  <Plus className="h-3.5 w-3.5" aria-hidden="true" />
                  <span>{t('passes.admin.addTier')}</span>
                </Button>
              </div>

              {selectedPass.tiers.length === 0 ? (
                <p className="text-xs text-on-surface-variant">{t('passes.tiers.empty')}</p>
              ) : (
                <div className="space-y-2">
                  {selectedPass.tiers.map((tier) => (
                    <div
                      key={tier.id}
                      className="flex items-center justify-between gap-2 rounded-xl border border-outline-variant/30 bg-surface-container/60 p-2.5"
                    >
                      <div className="flex min-w-0 items-center gap-2.5">
                        <span className="grid h-8 w-8 shrink-0 place-items-center rounded-lg bg-surface-container-high text-primary">
                          {renderPassRewardIcon(tier.icon_name, tier.reward_type)}
                        </span>
                        <div className="min-w-0">
                          <div className="flex items-center gap-1.5">
                            <Badge variant="default">
                              {t('passes.tiers.levelLabel', { level: tier.level })}
                            </Badge>
                            <Badge variant={tier.track === 'paid' ? 'warning' : 'default'}>
                              {tier.track === 'paid'
                                ? t('passes.tiers.trackPaid')
                                : t('passes.tiers.trackFree')}
                            </Badge>
                          </div>
                          <p className="truncate text-xs font-medium text-on-surface mt-0.5">
                            {tier.reward_label}
                          </p>
                        </div>
                      </div>

                      <div className="flex shrink-0 items-center gap-1">
                        <Button
                          type="button"
                          size="icon"
                          variant="ghost"
                          aria-label={t('passes.admin.editTier')}
                          onClick={() => {
                            setEditingTier(tier)
                            setTierDialogOpen(true)
                          }}
                        >
                          <Pencil className="h-3.5 w-3.5" aria-hidden="true" />
                        </Button>
                        <Button
                          type="button"
                          size="icon"
                          variant="ghost"
                          aria-label={t('passes.admin.deleteTier')}
                          onClick={() => void handleDeleteTier(tier.id)}
                        >
                          <Trash2 className="h-3.5 w-3.5 text-status-destructive" aria-hidden="true" />
                        </Button>
                      </div>
                    </div>
                  ))}
                </div>
              )}
            </section>

            {/* Quests CRUD */}
            <section className="msm-card space-y-3 rounded-2xl border border-outline-variant/35 bg-surface-container-low/80 p-4">
              <div className="flex items-center justify-between gap-2">
                <h4 className="font-headline text-sm font-semibold text-on-surface">
                  {t('passes.admin.questsHeading')}
                </h4>
                <Button
                  type="button"
                  size="sm"
                  variant="secondary"
                  className="gap-1"
                  onClick={() => {
                    setEditingQuest(null)
                    setQuestDialogOpen(true)
                  }}
                >
                  <Plus className="h-3.5 w-3.5" aria-hidden="true" />
                  <span>{t('passes.admin.addQuest')}</span>
                </Button>
              </div>

              {selectedPass.quests.length === 0 ? (
                <p className="text-xs text-on-surface-variant">{t('passes.quests.empty')}</p>
              ) : (
                <div className="space-y-2">
                  {selectedPass.quests.map((quest) => (
                    <div
                      key={quest.id}
                      className="flex items-center justify-between gap-2 rounded-xl border border-outline-variant/30 bg-surface-container/60 p-2.5"
                    >
                      <div className="min-w-0 space-y-0.5">
                        <div className="flex flex-wrap items-center gap-1.5">
                          <Badge variant="default">
                            {t(`passes.quests.period.${quest.period}`)}
                          </Badge>
                          <Badge variant="info">
                            {t('passes.quests.xpBadge', { xp: quest.xp_reward })}
                          </Badge>
                          {!quest.active && (
                            <Badge variant="warning">{t('passes.collection.couponInactive')}</Badge>
                          )}
                        </div>
                        <p className="truncate text-xs font-medium text-on-surface">{quest.title}</p>
                      </div>

                      <div className="flex shrink-0 items-center gap-1">
                        <Button
                          type="button"
                          size="icon"
                          variant="ghost"
                          aria-label={t('passes.admin.editQuest')}
                          onClick={() => {
                            setEditingQuest(quest)
                            setQuestDialogOpen(true)
                          }}
                        >
                          <Pencil className="h-3.5 w-3.5" aria-hidden="true" />
                        </Button>
                        <Button
                          type="button"
                          size="icon"
                          variant="ghost"
                          aria-label={t('passes.admin.deleteQuest')}
                          onClick={() => void handleDeleteQuest(quest.id)}
                        >
                          <Trash2 className="h-3.5 w-3.5 text-status-destructive" aria-hidden="true" />
                        </Button>
                      </div>
                    </div>
                  ))}
                </div>
              )}
            </section>
          </div>

          <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
            {/* Grant Paid Pass */}
            <form
              onSubmit={(e) => void handleGrantPaid(e)}
              className="msm-card space-y-3 rounded-2xl border border-outline-variant/35 bg-surface-container-low/80 p-4"
            >
              <div className="flex items-center gap-2">
                <Unlock className="h-4 w-4 text-primary" aria-hidden="true" />
                <h4 className="font-headline text-sm font-semibold text-on-surface">
                  {t('passes.admin.grantHeading')}
                </h4>
              </div>
              <div className="flex flex-wrap items-end gap-2">
                <div className="min-w-[10rem] flex-1">
                  <Input
                    label={t('passes.admin.grantUserId')}
                    type="number"
                    min="1"
                    value={grantUserId}
                    onChange={(e) => setGrantUserId(e.target.value)}
                  />
                </div>
                <Button
                  type="submit"
                  size="sm"
                  variant="secondary"
                  disabled={granting || !grantUserId.trim()}
                >
                  {t('passes.admin.grantSubmit')}
                </Button>
              </div>
            </form>

            {/* Revoke Reward */}
            <form
              onSubmit={(e) => void handleRevokeReward(e)}
              className="msm-card space-y-3 rounded-2xl border border-outline-variant/35 bg-surface-container-low/80 p-4"
            >
              <div className="flex items-center gap-2">
                <ShieldAlert className="h-4 w-4 text-status-destructive" aria-hidden="true" />
                <h4 className="font-headline text-sm font-semibold text-on-surface">
                  {t('passes.admin.revokeHeading')}
                </h4>
              </div>
              <Input
                label={t('passes.admin.revokeRewardId')}
                type="number"
                min="1"
                value={revokeRewardId}
                onChange={(e) => setRevokeRewardId(e.target.value)}
              />
              <Textarea
                id="pass-admin-revoke-reason"
                label={t('passes.admin.revokeReason')}
                placeholder={t('passes.admin.revokeReasonPlaceholder')}
                value={revokeReason}
                onChange={(e) => setRevokeReason(e.target.value)}
                rows={2}
              />
              <div className="flex justify-end">
                <Button
                  type="submit"
                  size="sm"
                  variant="destructive"
                  disabled={revoking || !revokeRewardId.trim() || !revokeReason.trim()}
                >
                  {t('passes.admin.revokeSubmit')}
                </Button>
              </div>
            </form>
          </div>
        </>
      )}

      <PassFormDialog
        open={passDialogOpen}
        onOpenChange={setPassDialogOpen}
        passToEdit={editingPass}
        onSaved={(saved) => {
          setSelectedId(saved.id)
          void onRefresh()
        }}
      />

      {selectedPass && (
        <>
          <TierFormDialog
            open={tierDialogOpen}
            onOpenChange={setTierDialogOpen}
            passId={selectedPass.id}
            maxLevel={selectedPass.max_level}
            tierToEdit={editingTier}
            onSaved={() => void onRefresh()}
          />
          <QuestFormDialog
            open={questDialogOpen}
            onOpenChange={setQuestDialogOpen}
            passId={selectedPass.id}
            questToEdit={editingQuest}
            onSaved={() => void onRefresh()}
          />
        </>
      )}
    </div>
  )
}
