/**
 * Kleiner JSX-Leser fuer die Quelltext-Waechter in diesem Ordner. TypeScript 7
 * bringt die alte Compiler-API (`ts.createSourceFile`) nicht mehr mit, deshalb
 * lesen die Waechter den Quelltext hier selbst: erst Strings und Kommentare
 * leeren, dann die oeffnenden Tags einsammeln.
 */
export interface JsxTag {
  name: string
  /** Alles zwischen Tag-Name und `>`/`/>`. */
  attrs: string
  /** Zeichenposition des `<`. */
  start: number
}

/** Ersetzt Strings und Kommentare durch Leerzeichen, Zeilenumbrueche bleiben. */
export function ohneStrings(text: string): string {
  const raus = text.split('')
  let i = 0
  const leeren = (von: number, bis: number) => {
    for (let k = von; k < bis && k < raus.length; k += 1) {
      if (raus[k] !== '\n' && raus[k] !== '\r') raus[k] = ' '
    }
  }
  while (i < text.length) {
    const c = text[i]
    if (c === '/' && text[i + 1] === '/') {
      const ende = text.indexOf('\n', i)
      const bis = ende < 0 ? text.length : ende
      leeren(i, bis)
      i = bis
      continue
    }
    if (c === '/' && text[i + 1] === '*') {
      const ende = text.indexOf('*/', i + 2)
      const bis = ende < 0 ? text.length : ende + 2
      leeren(i, bis)
      i = bis
      continue
    }
    if (c === '"' || c === "'" || c === '`') {
      let j = i + 1
      while (j < text.length) {
        if (text[j] === '\\') {
          j += 2
          continue
        }
        if (text[j] === c) break
        j += 1
      }
      leeren(i + 1, j)
      i = j + 1
      continue
    }
    i += 1
  }
  return raus.join('')
}

/** Sammelt die oeffnenden Tags. `text` muss durch `ohneStrings` gelaufen sein. */
export function jsxTags(text: string): JsxTag[] {
  const tags: JsxTag[] = []
  let i = 0
  while (i < text.length) {
    const start = text.indexOf('<', i)
    if (start < 0) break
    const kopf = /^<([A-Za-z][\w.]*)/.exec(text.slice(start, start + 120))
    if (!kopf) {
      i = start + 1
      continue
    }
    let j = start + kopf[0].length
    let tiefe = 0
    while (j < text.length) {
      const c = text[j]
      if (c === '{') tiefe += 1
      else if (c === '}') tiefe -= 1
      else if (tiefe === 0 && (c === '>' || c === '<')) break
      j += 1
    }
    tags.push({ name: kopf[1], attrs: text.slice(start + kopf[0].length, j), start })
    i = j + 1
  }
  return tags
}

/** 1-basierte Zeilennummer einer Zeichenposition. */
export function zeile(text: string, position: number): number {
  let n = 1
  for (let i = 0; i < position; i += 1) if (text[i] === '\n') n += 1
  return n
}
