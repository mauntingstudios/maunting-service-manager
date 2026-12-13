import React, { useEffect, useMemo, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useNavigate } from 'react-router-dom'
import {
  Ban,
  BellOff,
  Check,
  Clock,
  Inbox,
  Search,
  UserMinus,
  UserPlus,
  Users,
  X,
} from 'lucide-react'

import { Avatar } from '@/components/app/Avatar'
import { Button, Input, Kurzinfo, TabBar } from '@maunting/ui'
import { DeviceBadge } from '@/components/social/DeviceBadge'
import { aktivitaetText } from '@/services/praesenz/aktivitaeten'
import { FunkenAbzeichen } from '@/components/social/FunkenBadge'
import { StatusDot } from '@/components/social/StatusIndicator'
import {
  acceptFriendRequest,
  declineFriendRequest,
  getFriendRequests,
  getFriends,
  removeFriend,
  sendFriendRequest,
  type FriendItem,
} from '@/api/social'
import { toast } from '@/stores/toastStore'
import { useMessengerNotificationStore } from '@/stores/messengerNotificationStore'
import { useFunkenStore } from '@/stores/funkenStore'

type ContactSubTab = 'friends' | 'requests' | 'blocked' | 'muted'

/**
 * Aufgeraeumter Soziales-Tab rein fuer Kontakte:
 * Freunde, eingehende Anfragen, Blockierte und stummgeschaltete Chats.
 * Die Privatsphaere-Einstellungen liegen zentral im eigenen Tab „Privatsphaere“.
 */
export function SocialTab() {
  const { t } = useTranslation()
  const navigate = useNavigate()

  const [friends, setFriends] = useState<FriendItem[]>([])
  const [incomingRequests, setIncomingRequests] = useState<FriendItem[]>([])
  const [addUsername, setAddUsername] = useState('')
  const [searchFriend, setSearchFriend] = useState('')
  const [sendingRequest, setSendingRequest] = useState(false)
  const [contactSubTab, setContactSubTab] = useState<ContactSubTab>('friends')
  const [visibleFriendsCount, setVisibleFriendsCount] = useState(12)

  const blockedUserIds = useMessengerNotificationStore((s) => s.blockedUserIds)
  const blockedProfiles = useMessengerNotificationStore((s) => s.blockedProfiles)
  const unblockUser = useMessengerNotificationStore((s) => s.unblockUser)
  const mutedChats = useMessengerNotificationStore((s) => s.mutedChats)
  const unmuteChat = useMessengerNotificationStore((s) => s.unmuteChat)
  const mailboxDirectory = useMessengerNotificationStore((s) => s.mailboxDirectory)
  const syncBlockedFromBackend = useMessengerNotificationStore((s) => s.syncBlockedFromBackend)

  useEffect(() => {
    useFunkenStore.getState().setzeFreunde(
      friends
        .filter((f) => f.status === 'accepted')
        .map((f) => ({ userId: Number(f.user_id ?? f.id), seit: f.created_at })),
    )
  }, [friends])

  const loadFriendsData = async () => {
    try {
      const [friendsData, reqsData] = await Promise.all([
        getFriends().catch(() => []),
        getFriendRequests().catch(() => ({ incoming: [], outgoing: [] })),
      ])
      setFriends(friendsData)
      setIncomingRequests(reqsData.incoming)
    } catch {
      // Non-blocking
    }
  }

  useEffect(() => {
    void loadFriendsData()
    void syncBlockedFromBackend()
    const onFriendEvent = (event: Event) => {
      const typ = (event as CustomEvent<{ type?: string }>).detail?.type
      if (typ?.startsWith('friend_')) void loadFriendsData()
    }
    window.addEventListener('msm:sync-event', onFriendEvent)
    return () => window.removeEventListener('msm:sync-event', onFriendEvent)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  const handleSendFriendRequest = async (e: React.FormEvent<HTMLFormElement>) => {
    e.preventDefault()
    const target = addUsername.trim()
    if (!target) return

    setSendingRequest(true)
    try {
      const res = await sendFriendRequest(target)
      toast.success(res.message || t('social.contacts.requestSent'))
      setAddUsername('')
      await loadFriendsData()
    } catch (err: unknown) {
      const msg = err instanceof Error ? err.message : t('social.contacts.requestSendFailed')
      toast.error(msg)
      await loadFriendsData()
    } finally {
      setSendingRequest(false)
    }
  }

  const handleAcceptRequest = async (reqId: number) => {
    try {
      await acceptFriendRequest(reqId)
      toast.success(t('social.contacts.requestAccepted'))
      await loadFriendsData()
    } catch (err: unknown) {
      const msg = err instanceof Error ? err.message : t('social.contacts.requestAcceptFailed')
      toast.error(msg)
    }
  }

  const handleDeclineRequest = async (reqId: number) => {
    try {
      await declineFriendRequest(reqId)
      toast.success(t('social.contacts.requestDeclined'))
      await loadFriendsData()
    } catch (err: unknown) {
      const msg = err instanceof Error ? err.message : t('social.contacts.requestDeclineFailed')
      toast.error(msg)
    }
  }

  const handleRemoveFriend = async (friendId: number) => {
    try {
      await removeFriend(friendId)
      void useFunkenStore.getState().vergiss(friendId)
      toast.success(t('social.contacts.removed'))
      await loadFriendsData()
    } catch (err: unknown) {
      const msg = err instanceof Error ? err.message : t('social.contacts.removeFailed')
      toast.error(msg)
    }
  }

  const acceptedFriends = useMemo(
    () => friends.filter((f) => f.status === 'accepted'),
    [friends],
  )

  const filteredFriends = useMemo(() => {
    const q = searchFriend.toLowerCase().trim()
    return acceptedFriends.filter((f) => !q || f.username.toLowerCase().includes(q))
  }, [acceptedFriends, searchFriend])

  const blockedList = useMemo(
    () =>
      blockedUserIds.map((uid) => {
        const profile = blockedProfiles[uid]
        const fromFriends = friends.find((f) => (f.user_id ?? f.id) === uid)
        return {
          userId: uid,
          username:
            profile?.username ||
            fromFriends?.username ||
            t('social.contacts.unknownUser', { id: uid }),
          avatarUrl: profile?.avatarUrl || fromFriends?.avatar_url || null,
        }
      }),
    [blockedUserIds, blockedProfiles, friends, t],
  )

  const mutedList = useMemo(() => {
    const now = Date.now()
    const list: Array<{
      mailboxId: string
      name: string
      avatarUrl?: string | null
      expiry: number
      remainingLabel: string
    }> = []
    for (const [mid, expiry] of Object.entries(mutedChats)) {
      if (expiry === 0 || expiry > now) {
        const meta = mailboxDirectory[mid]
        let remainingLabel = t('social.contacts.mutePermanent')
        if (expiry > 0) {
          const diffMin = Math.round((expiry - now) / (60 * 1000))
          if (diffMin < 60) {
            remainingLabel = t('social.contacts.muteMinutesLeft', { count: diffMin })
          } else if (diffMin < 24 * 60) {
            remainingLabel = t('social.contacts.muteHoursLeft', { count: Math.round(diffMin / 60) })
          } else {
            remainingLabel = t('social.contacts.muteDaysLeft', {
              count: Math.round(diffMin / (24 * 60)),
            })
          }
        }
        list.push({
          mailboxId: mid,
          name: meta?.name || t('social.contacts.unnamedChat', { id: mid.slice(0, 8) }),
          avatarUrl: meta?.avatarUrl,
          expiry,
          remainingLabel,
        })
      }
    }
    return list
  }, [mutedChats, mailboxDirectory, t])

  return (
    <div className="space-y-6">
      <section className="msm-card p-6 space-y-5" aria-labelledby="social-contacts-title">
        <div className="space-y-1.5">
          <div className="flex items-center gap-2">
            <Users className="h-5 w-5 text-secondary" aria-hidden="true" />
            <h2
              id="social-contacts-title"
              className="font-headline text-title-lg font-semibold text-on-surface"
            >
              {t('social.contacts.title')}
            </h2>
          </div>
          <p className="max-w-2xl font-body-md text-sm leading-6 text-on-surface-variant">
            {t('social.contacts.description')}
          </p>
        </div>

        <form onSubmit={handleSendFriendRequest} className="flex max-w-xl gap-2">
          <Input
            value={addUsername}
            onChange={(e: React.ChangeEvent<HTMLInputElement>) => setAddUsername(e.target.value)}
            placeholder={t('social.contacts.usernamePlaceholder')}
            aria-label={t('social.contacts.addFriend')}
            className="h-9 flex-1 text-xs"
            disabled={sendingRequest}
          />
          <Button
            type="submit"
            size="sm"
            disabled={!addUsername.trim() || sendingRequest}
            className="h-9 shrink-0 gap-1.5 text-xs"
          >
            <UserPlus className="h-3.5 w-3.5" aria-hidden="true" />
            <span>{t('social.contacts.sendRequest')}</span>
          </Button>
        </form>

        <TabBar
          tabs={[
            {
              id: 'friends',
              label: t('social.contacts.tabFriends', { count: acceptedFriends.length }),
              icon: Users,
            },
            {
              id: 'requests',
              label: t('social.contacts.tabRequests', { count: incomingRequests.length }),
              icon: Inbox,
            },
            {
              id: 'blocked',
              label: t('social.contacts.tabBlocked', { count: blockedList.length }),
              icon: Ban,
            },
            {
              id: 'muted',
              label: t('social.contacts.tabMuted', { count: mutedList.length }),
              icon: BellOff,
            },
          ]}
          active={contactSubTab}
          onChange={(id) => setContactSubTab(id as ContactSubTab)}
          ariaLabel={t('social.contacts.title')}
        />

        {contactSubTab === 'friends' && (
          <div className="space-y-3">
            <div className="flex items-center justify-between gap-3 w-full">
              <h3 className="text-xs font-bold uppercase tracking-wider text-on-surface-variant">
                {t('social.contacts.myContacts', { count: acceptedFriends.length })}
              </h3>
              {acceptedFriends.length > 3 && (
                <div className="relative w-48">
                  <Search className="w-3.5 h-3.5 absolute left-2.5 top-1/2 -translate-y-1/2 text-on-surface-variant/60" />
                  <Input
                    value={searchFriend}
                    onChange={(e: React.ChangeEvent<HTMLInputElement>) => {
                      setSearchFriend(e.target.value)
                      setVisibleFriendsCount(12)
                    }}
                    placeholder={t('common.search')}
                    aria-label={t('common.search')}
                    className="h-8 pl-8 text-xs"
                  />
                </div>
              )}
            </div>

            {filteredFriends.length === 0 ? (
              <p className="py-6 text-xs text-on-surface-variant/80">
                {searchFriend ? t('social.friends.noMatches') : t('social.contacts.none')}
              </p>
            ) : (
              <>
                <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-3">
                  {filteredFriends.slice(0, visibleFriendsCount).map((f) => (
                    <div
                      key={f.id}
                      className="flex items-center justify-between rounded-xl border border-outline-variant/30 bg-surface-container-low p-3 transition-colors hover:border-outline-variant/60"
                    >
                      <div className="flex min-w-0 items-center gap-3">
                        <Kurzinfo
                          text={t('social.profile.open', { name: f.username })}
                          seite="anfang"
                          aussen="shrink-0"
                        >
                          <button
                            type="button"
                            onClick={() => navigate(`/user/${f.user_id ?? f.id}`)}
                            className="relative rounded-full focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary"
                            aria-label={t('social.profile.open', { name: f.username })}
                          >
                            <Avatar
                              src={f.avatar_url}
                              frameSrc={f.avatar_frame_url}
                              name={f.username}
                              size="sm"
                            />
                            <StatusDot
                              status={f.presence?.status || 'invisible'}
                              size="sm"
                              className="absolute bottom-0 right-0"
                            />
                          </button>
                        </Kurzinfo>
                        <div className="min-w-0">
                          <div className="flex items-center gap-1.5">
                            <button
                              type="button"
                              onClick={() => navigate(`/user/${f.user_id ?? f.id}`)}
                              className="truncate text-xs font-semibold text-primary hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary"
                            >
                              {f.username}
                            </button>
                            <FunkenAbzeichen
                              partnerId={f.user_id ?? f.id}
                              name={f.username}
                              interaktiv
                              onWiederherstellen={() =>
                                navigate(`/chat?userId=${f.user_id ?? f.id}&funke=retten`)
                              }
                            />
                            <DeviceBadge
                              client={f.presence?.client}
                              deviceType={f.presence?.device_type}
                            />
                          </div>
                          {aktivitaetText(f.presence?.activity_key, t) && (
                            <p className="truncate text-label-sm text-on-surface-variant/80">
                              {aktivitaetText(f.presence?.activity_key, t)}
                            </p>
                          )}
                        </div>
                      </div>

                      <Kurzinfo
                        text={t('social.contacts.remove')}
                        seite="ende"
                        aussen="ml-2 shrink-0"
                      >
                        <Button
                          variant="ghost"
                          size="icon"
                          onClick={() => void handleRemoveFriend(f.user_id ?? f.id)}
                          className="h-7 w-7 p-0 text-on-surface-variant hover:bg-status-destructive/10 hover:text-status-destructive"
                          aria-label={t('social.contacts.remove')}
                        >
                          <UserMinus className="h-3.5 w-3.5" aria-hidden="true" />
                        </Button>
                      </Kurzinfo>
                    </div>
                  ))}
                </div>

                {filteredFriends.length > visibleFriendsCount && (
                  <div className="flex justify-center pt-2">
                    <Button
                      variant="secondary"
                      size="sm"
                      onClick={() => setVisibleFriendsCount((prev) => prev + 12)}
                      className="gap-1.5 px-4 text-xs"
                    >
                      <span>
                        {t('social.contacts.loadMore', {
                          count: filteredFriends.length - visibleFriendsCount,
                        })}
                      </span>
                    </Button>
                  </div>
                )}
              </>
            )}
          </div>
        )}

        {contactSubTab === 'requests' && (
          <div className="space-y-3">
            <h3 className="text-xs font-bold uppercase tracking-wider text-on-surface-variant">
              {t('social.contacts.pendingRequests', { count: incomingRequests.length })}
            </h3>
            {incomingRequests.length === 0 ? (
              <p className="py-6 text-xs text-on-surface-variant/80">
                {t('social.contacts.noRequests')}
              </p>
            ) : (
              <div className="space-y-2">
                {incomingRequests.map((req) => (
                  <div
                    key={req.id}
                    className="flex items-center justify-between rounded-xl border border-status-warning/30 bg-surface-container-high/50 p-3 shadow-sm"
                  >
                    <div className="flex items-center gap-2.5">
                      <Avatar
                        src={req.avatar_url}
                        frameSrc={req.avatar_frame_url}
                        name={req.username}
                        size="sm"
                      />
                      <span className="text-xs font-semibold text-primary">{req.username}</span>
                    </div>
                    <div className="flex items-center gap-1.5">
                      <Button
                        variant="primary"
                        size="sm"
                        onClick={() => void handleAcceptRequest(req.id)}
                        className="h-7 gap-1 px-2.5 text-xs"
                      >
                        <Check className="h-3.5 w-3.5" aria-hidden="true" />
                        <span>{t('social.contacts.accept')}</span>
                      </Button>
                      <Button
                        variant="ghost"
                        size="sm"
                        onClick={() => void handleDeclineRequest(req.id)}
                        className="h-7 gap-1 px-2.5 text-xs text-status-destructive hover:bg-status-destructive/10"
                      >
                        <X className="h-3.5 w-3.5" aria-hidden="true" />
                        <span>{t('social.contacts.decline')}</span>
                      </Button>
                    </div>
                  </div>
                ))}
              </div>
            )}
          </div>
        )}

        {contactSubTab === 'blocked' && (
          <div className="space-y-3">
            <h3 className="text-xs font-bold uppercase tracking-wider text-on-surface-variant">
              {t('social.contacts.blockedHeading', { count: blockedList.length })}
            </h3>
            {blockedList.length === 0 ? (
              <p className="py-6 text-xs text-on-surface-variant/80">
                {t('social.contacts.noBlocked')}
              </p>
            ) : (
              <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-3">
                {blockedList.map((b) => (
                  <div
                    key={b.userId}
                    className="flex items-center justify-between rounded-xl border border-status-destructive/30 bg-surface-container-low p-3"
                  >
                    <div className="flex min-w-0 items-center gap-3">
                      <Avatar src={b.avatarUrl} name={b.username} size="sm" />
                      <div className="min-w-0">
                        <span className="block truncate text-xs font-semibold text-primary">
                          {b.username}
                        </span>
                        <span className="text-label-sm font-medium text-status-destructive">
                          {t('social.contacts.blocked')}
                        </span>
                      </div>
                    </div>

                    <Button
                      variant="ghost"
                      size="sm"
                      onClick={async () => {
                        await unblockUser(b.userId)
                        toast.success(t('social.contacts.unblocked', { name: b.username }))
                      }}
                      className="h-7 shrink-0 border border-status-destructive/30 px-2.5 text-xs text-status-destructive hover:bg-status-destructive/15"
                    >
                      {t('social.contacts.unblock')}
                    </Button>
                  </div>
                ))}
              </div>
            )}
          </div>
        )}

        {contactSubTab === 'muted' && (
          <div className="space-y-3">
            <h3 className="text-xs font-bold uppercase tracking-wider text-on-surface-variant">
              {t('social.contacts.mutedHeading', { count: mutedList.length })}
            </h3>
            {mutedList.length === 0 ? (
              <p className="py-6 text-xs text-on-surface-variant/80">
                {t('social.contacts.noMuted')}
              </p>
            ) : (
              <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-3">
                {mutedList.map((m) => (
                  <div
                    key={m.mailboxId}
                    className="flex items-center justify-between rounded-xl border border-outline-variant/30 bg-surface-container-low p-3"
                  >
                    <div className="flex min-w-0 items-center gap-3">
                      <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-surface-container-highest text-status-warning">
                        <BellOff className="h-4 w-4" aria-hidden="true" />
                      </div>
                      <div className="min-w-0">
                        <span className="block truncate text-xs font-semibold text-primary">
                          {m.name}
                        </span>
                        <span className="flex items-center gap-1 text-label-sm text-on-surface-variant/80">
                          <Clock className="h-3 w-3 text-status-warning" aria-hidden="true" />
                          <span>{m.remainingLabel}</span>
                        </span>
                      </div>
                    </div>

                    <Button
                      variant="ghost"
                      size="sm"
                      onClick={() => {
                        unmuteChat(m.mailboxId)
                        toast.success(t('social.contacts.unmuted'))
                      }}
                      className="h-7 shrink-0 px-2.5 text-xs text-on-surface-variant hover:text-primary"
                    >
                      {t('social.contacts.unmute')}
                    </Button>
                  </div>
                ))}
              </div>
            )}
          </div>
        )}
      </section>
    </div>
  )
}
