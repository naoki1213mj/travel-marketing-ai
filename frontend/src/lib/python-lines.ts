// Python str.splitlines() が行境界とみなす文字（\r\n は 1 つの境界として扱う）
const PYTHON_LINE_BREAKS = new Set(['\n', '\r', '\v', '\f', '\x1c', '\x1d', '\x1e', '\x85', '\u2028', '\u2029'])

/**
 * Python の `str.splitlines()` と同じ境界・同じ件数で行に分割する。
 * backend の行番号 (line_number) と 1 行もずらさないために使う（末尾の境界は空行を作らない）。
 */
export function splitPythonLines(text: string): string[] {
  const lines: string[] = []
  let start = 0
  let index = 0
  while (index < text.length) {
    const char = text[index]
    if (PYTHON_LINE_BREAKS.has(char)) {
      lines.push(text.slice(start, index))
      index += char === '\r' && text[index + 1] === '\n' ? 2 : 1
      start = index
    } else {
      index += 1
    }
  }
  if (start < text.length) lines.push(text.slice(start))
  return lines
}
