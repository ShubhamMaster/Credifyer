/**
 * Renders the narrated Markdown report.
 *
 * Builds React elements rather than setting `innerHTML`. That matters here:
 * the report text is partly derived from an uploaded document, and a
 * certificate image containing `<script>` must render as those characters,
 * never execute. React escapes text nodes by construction, so this renderer
 * cannot inject markup regardless of what the OCR read.
 *
 * Supports only the subset the narrator emits — headings, bold, italic,
 * inline code, bullets, tables and blockquotes.
 */

import { Fragment, type ReactNode } from 'react'
import './verification.css'

/** Parse inline markers into React nodes. */
function renderInline(text: string, keyPrefix: string): ReactNode[] {
  const nodes: ReactNode[] = []
  // One pass over bold, code and italic so nesting order cannot desync.
  // Both `*italic*` and `_italic_` are matched: the deterministic template
  // emits the underscore form, and leaving it unhandled rendered the literal
  // underscores in the report.
  const pattern =
    /(\*\*[^*]+\*\*|`[^`]+`|(?<!\*)\*(?!\*)[^*]+\*(?!\*)|(?<![A-Za-z0-9_])_[^_\n]+_(?![A-Za-z0-9_]))/g

  let lastIndex = 0
  let match: RegExpExecArray | null
  let index = 0

  while ((match = pattern.exec(text)) !== null) {
    if (match.index > lastIndex) {
      nodes.push(text.slice(lastIndex, match.index))
    }

    const token = match[0]
    const key = `${keyPrefix}-i${index++}`

    if (token.startsWith('**')) {
      nodes.push(<strong key={key}>{token.slice(2, -2)}</strong>)
    } else if (token.startsWith('`')) {
      nodes.push(<code key={key}>{token.slice(1, -1)}</code>)
    } else {
      nodes.push(<em key={key}>{token.slice(1, -1)}</em>)
    }

    lastIndex = match.index + token.length
  }

  if (lastIndex < text.length) nodes.push(text.slice(lastIndex))
  return nodes
}

type Block =
  | { kind: 'heading'; level: 2 | 3; text: string }
  | { kind: 'paragraph'; text: string }
  | { kind: 'list'; items: string[] }
  | { kind: 'table'; rows: string[][] }
  | { kind: 'quote'; text: string }

function parseBlocks(markdown: string): Block[] {
  const blocks: Block[] = []
  const lines = markdown.split('\n')

  let index = 0
  while (index < lines.length) {
    const line = lines[index].trim()

    if (!line) {
      index += 1
      continue
    }

    if (line.startsWith('### ')) {
      blocks.push({ kind: 'heading', level: 3, text: line.slice(4) })
      index += 1
    } else if (line.startsWith('## ')) {
      blocks.push({ kind: 'heading', level: 2, text: line.slice(3) })
      index += 1
    } else if (line.startsWith('# ')) {
      blocks.push({ kind: 'heading', level: 2, text: line.slice(2) })
      index += 1
    } else if (line.startsWith('> ')) {
      blocks.push({ kind: 'quote', text: line.slice(2) })
      index += 1
    } else if (line.startsWith('|')) {
      const rows: string[][] = []
      while (index < lines.length && lines[index].trim().startsWith('|')) {
        const cells = lines[index]
          .trim()
          .replace(/^\||\|$/g, '')
          .split('|')
          .map((cell) => cell.trim())

        // Skip the |---|---| separator row, which carries no content.
        const isSeparator = cells.every(
          (cell) => cell === '' || /^:?-+:?$/.test(cell),
        )
        if (!isSeparator) rows.push(cells)
        index += 1
      }
      if (rows.length > 0) blocks.push({ kind: 'table', rows })
    } else if (/^[-*]\s/.test(line)) {
      const items: string[] = []
      while (index < lines.length && /^[-*]\s/.test(lines[index].trim())) {
        items.push(lines[index].trim().slice(2))
        index += 1
      }
      blocks.push({ kind: 'list', items })
    } else {
      // Gather consecutive non-empty lines into one paragraph.
      const parts: string[] = []
      while (index < lines.length) {
        const current = lines[index].trim()
        if (
          !current ||
          current.startsWith('#') ||
          current.startsWith('|') ||
          current.startsWith('>') ||
          /^[-*]\s/.test(current)
        ) {
          break
        }
        parts.push(current)
        index += 1
      }
      if (parts.length > 0) {
        blocks.push({ kind: 'paragraph', text: parts.join(' ') })
      }
    }
  }

  return blocks
}

interface ReportViewProps {
  markdown: string
  provider?: string | null
  model?: string | null
}

export function ReportView({ markdown, provider, model }: ReportViewProps) {
  const blocks = parseBlocks(markdown)

  return (
    <div className="report">
      {blocks.map((block, index) => {
        const key = `b${index}`

        switch (block.kind) {
          case 'heading':
            return block.level === 2 ? (
              <h2 key={key}>{renderInline(block.text, key)}</h2>
            ) : (
              <h3 key={key}>{renderInline(block.text, key)}</h3>
            )

          case 'paragraph':
            return <p key={key}>{renderInline(block.text, key)}</p>

          case 'quote':
            return (
              <blockquote key={key}>{renderInline(block.text, key)}</blockquote>
            )

          case 'list':
            return (
              <ul key={key}>
                {block.items.map((item, itemIndex) => (
                  <li key={`${key}-${itemIndex}`}>
                    {renderInline(item, `${key}-${itemIndex}`)}
                  </li>
                ))}
              </ul>
            )

          case 'table':
            return (
              <table key={key}>
                <tbody>
                  {block.rows.map((row, rowIndex) => (
                    <tr key={`${key}-r${rowIndex}`}>
                      {row.map((cell, cellIndex) => (
                        <td key={`${key}-r${rowIndex}-c${cellIndex}`}>
                          {renderInline(cell, `${key}-${rowIndex}-${cellIndex}`)}
                        </td>
                      ))}
                    </tr>
                  ))}
                </tbody>
              </table>
            )

          default:
            return <Fragment key={key} />
        }
      })}

      {/* The deterministic template already closes with its own provenance
          statement (it has to: the stored Markdown is exported and printed
          standalone). Repeating it here would print the same sentence twice. */}
      {provider !== 'template' && (
        <p className="report__provenance">
          The wording of this report was produced by{' '}
          <strong>{provider ?? 'a language model'}</strong>
          {model ? ` (${model})` : ''}. The verdict and confidence score above
          were computed independently by rule-based checks — the model described
          the evidence, it did not decide the outcome.
        </p>
      )}
    </div>
  )
}
