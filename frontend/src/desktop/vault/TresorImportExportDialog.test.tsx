import { describe, expect, it } from 'vitest'
import { parseCsvZeilen, parseImportDatei } from './TresorImportExportDialog'

describe('TresorImportExportDialog Parser', () => {
  it('parst RFC-4180 CSV mit Kommas und Anführungszeichen', () => {
    const csv = 'name,login_username,login_password,notes\n"Mein, Dienst","a@b.de","pw""123","Zeile 1"'
    const zeilen = parseCsvZeilen(csv)
    expect(zeilen).toHaveLength(2)
    expect(zeilen[1]).toEqual(['Mein, Dienst', 'a@b.de', 'pw"123', 'Zeile 1'])
  })

  it('importiert Bitwarden-JSON inklusive Ordnernamen und TOTP', () => {
    const json = JSON.stringify({
      folders: [{ id: 'f1', name: 'Gaming' }],
      items: [
        {
          type: 1,
          name: 'Steam',
          folderId: 'f1',
          notes: 'Backup-Code',
          login: {
            username: 'player',
            password: 'secret-password',
            totp: 'JBSWY3DPEHPK3PXP',
            uris: [{ uri: 'https://store.steampowered.com' }],
          },
        },
        {
          type: 2,
          name: 'Recovery Note',
          notes: 'Geheimer Text',
        },
      ],
    })

    const result = parseImportDatei('bitwarden_export.json', json)
    expect(result).toHaveLength(2)
    expect(result[0]).toMatchObject({
      service: 'Steam',
      username: 'player',
      password: 'secret-password',
      url: 'https://store.steampowered.com',
      totpSecret: 'JBSWY3DPEHPK3PXP',
      ordnerName: 'Gaming',
      category: 'login',
    })
    expect(result[1]).toMatchObject({
      service: 'Recovery Note',
      notes: 'Geheimer Text',
      category: 'secure_note',
    })
  })

  it('importiert Bitwarden-CSV inklusive Ordner und TOTP', () => {
    const csv = [
      'folder,favorite,type,name,notes,fields,reprompt,login_uri,login_username,login_password,login_totp',
      'Arbeit,0,login,GitLab,Token,,0,https://gitlab.com,dev,pw123,ABCD1234',
    ].join('\n')

    const result = parseImportDatei('bw.csv', csv)
    expect(result).toHaveLength(1)
    expect(result[0]).toMatchObject({
      service: 'GitLab',
      ordnerName: 'Arbeit',
      url: 'https://gitlab.com',
      username: 'dev',
      password: 'pw123',
      totpSecret: 'ABCD1234',
      category: 'login',
    })
  })

  it('erhält führende und abschließende Leerzeichen in Passwörtern und Notizen beim CSV-Import', () => {
    const csv = 'service,username,password,notes\nDienst,alice," pw mit rand "," note "'
    const result = parseImportDatei('export.csv', csv)
    expect(result).toHaveLength(1)
    expect(result[0].password).toBe(' pw mit rand ')
    expect(result[0].notes).toBe(' note ')
  })

  it('wandelt Bitwarden-login ohne username niemals in [object Object] um und ignoriert Karten', () => {
    const json = JSON.stringify({
      items: [
        { type: 1, name: 'OhneUser', login: { password: 'secret' } },
        { type: 3, name: 'Kreditkarte', card: { number: '4111' } },
      ],
    })
    const result = parseImportDatei('bw.json', json)
    expect(result).toHaveLength(1)
    expect(result[0].username).toBe('')
    expect(result[0].password).toBe('secret')
  })

  it('weist ungeschlossene Anführungszeichen in CSV und kaputtes JSON ab', () => {
    expect(() => parseCsvZeilen('service,password\n"offen,pw')).toThrow()
    expect(() => parseImportDatei('defekt.json', 'kein gueltiges json')).toThrow()
  })

  it('schließt ununterstützte CSV-Typen wie card, identity und ordner aus', () => {
    const csv = 'type,name,login_password\ncard,Visa,123\nidentity,Ich,\nordner,Privat,\nlogin,Ok,pw'
    const result = parseImportDatei('bw.csv', csv)
    expect(result.map((e) => e.service)).toEqual(['Ok'])
  })
})
