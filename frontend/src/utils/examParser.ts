import type {
  ExamOption,
  ExamQuestionDraft,
  ExamQuestionType,
} from '@/api/types'

export const QUESTION_TYPE_LABELS: Record<ExamQuestionType, string> = {
  single_choice: '单选题',
  multiple_choice: '多选题',
  true_false: '判断题',
  short_answer: '简答题',
}

export const QUESTION_TYPE_OPTIONS: Array<{ value: ExamQuestionType; label: string }> = (
  Object.entries(QUESTION_TYPE_LABELS) as Array<[ExamQuestionType, string]>
).map(([value, label]) => ({ value, label }))

const TYPE_ALIASES: Record<string, ExamQuestionType> = {
  单选: 'single_choice',
  单选题: 'single_choice',
  单项选择: 'single_choice',
  single: 'single_choice',
  singlechoice: 'single_choice',
  radio: 'single_choice',
  多选: 'multiple_choice',
  多选题: 'multiple_choice',
  多项选择: 'multiple_choice',
  multiple: 'multiple_choice',
  multiplechoice: 'multiple_choice',
  multi: 'multiple_choice',
  判断: 'true_false',
  判断题: 'true_false',
  truefalse: 'true_false',
  judge: 'true_false',
  boolean: 'true_false',
  简答: 'short_answer',
  简答题: 'short_answer',
  short: 'short_answer',
  shortanswer: 'short_answer',
  问答: 'short_answer',
  主观题: 'short_answer',
}

const CHOICE_TYPES = new Set<ExamQuestionType>(['single_choice', 'multiple_choice'])
const ANSWER_SEPARATORS = /[；;，,、]/
const NUMBER_PREFIX = /^\s*\d+[.、)）]\s*/
const OPTION_PREFIX = /^\s*([A-Za-z])[.、:：)）]\s*(.+)$/
const TYPE_JUNK = /[\s（）()【】_-]/g
const SCORE_PATTERN = /-?\d+(?:\.\d+)?/

/** 解析 Dify 返回的一行：`***题干|题型|选项;选项|答案|分值|解析`。 */
export function parseExamLine(line: string): ExamQuestionDraft | null {
  const body = line
    .trim()
    .replace(NUMBER_PREFIX, '')
    .replace(/^\*+/, '')
    .trim()
    .replace(/｜/g, '|')
  if (!body) return null

  const fields = splitFields(body)
  if (!fields) return null
  const [questionText, rawType, rawOptions, rawAnswer, rawScore, rawExplanation] = fields.map(
    (field) => field.trim().replace(/^`+|`+$/g, ''),
  )
  let questionType = detectType(rawType)
  if (!questionType && !rawType) questionType = inferType(rawOptions, rawAnswer)
  if (!questionType || !questionText) return null

  const options = CHOICE_TYPES.has(questionType) ? parseOptions(rawOptions) : []
  if (CHOICE_TYPES.has(questionType) && options.length < 2) return null

  const score = parseScore(rawScore)
  return {
    question_type: questionType,
    question_text: questionText,
    options,
    correct_answer: normalizeAnswer(rawAnswer, questionType, options) ?? '',
    score,
    explanation: rawExplanation || '',
  }
}

/** 从流式缓冲区取出已按换行闭合的题目，返回剩余未闭合文本。 */
export function takeCompleteQuestions(buffer: string): {
  questions: ExamQuestionDraft[]
  rest: string
} {
  const normalized = buffer.replace(/\r\n/g, '\n').replace(/\r/g, '\n')
  const lines = normalized.split('\n')
  const rest = lines.pop() ?? ''
  const merged: string[] = []
  for (const raw of lines) {
    const line = raw.trim().replace(/｜/g, '|')
    if (!line || line.replace(/\*/g, '') === '') continue
    if (/^\s*(?:\d+[.、)）]\s*)?\*{3}/.test(line)) {
      merged.push(line)
    } else if (looksLikeBareQuestion(line)) {
      merged.push(`***${line}`)
    } else if (merged.length) {
      merged[merged.length - 1] = `${merged[merged.length - 1]} ${line}`
    }
  }
  const questions: ExamQuestionDraft[] = []
  for (const line of merged) {
    const question = parseExamLine(line)
    if (question) questions.push(question)
  }
  return { questions, rest }
}

export function totalQuestionScore(questions: ExamQuestionDraft[]): number {
  return Math.round(questions.reduce((sum, question) => sum + question.score, 0) * 100) / 100
}

function looksLikeBareQuestion(line: string): boolean {
  if ((line.match(/\|/g) ?? []).length < 4) return false
  const fields = line.split('|')
  return fields.length >= 5 && detectType(fields[1]) !== null
}

function detectType(raw: string): ExamQuestionType | null {
  const key = raw.replace(TYPE_JUNK, '').toLowerCase()
  if (TYPE_ALIASES[key]) return TYPE_ALIASES[key]
  for (const [alias, type] of Object.entries(TYPE_ALIASES)) {
    if (key.includes(alias)) return type
  }
  return null
}

function inferType(rawOptions: string, rawAnswer: string): ExamQuestionType | null {
  if (rawOptions.trim()) {
    return ANSWER_SEPARATORS.test(rawAnswer) ? 'multiple_choice' : 'single_choice'
  }
  return rawAnswer.trim() ? 'short_answer' : null
}

function splitFields(body: string): string[] | null {
  const parts = body.split('|')
  if (parts.length === 6) return parts
  if (parts.length === 5) return [...parts, '']
  if (parts.length === 4) return [...parts, '', '']
  if (parts.length < 4) return null

  const candidates = [limitSplit(body, 6), rightSplit(body, 6)]
  // 模型偶尔多输出一个空字段（如判断题：判断题|正确;错误||正确|3.00|解析）
  parts.forEach((part, index) => {
    if (part.trim()) return
    const reduced = [...parts.slice(0, index), ...parts.slice(index + 1)]
    if (reduced.length === 6) candidates.push(reduced)
  })
  for (const fields of candidates) {
    if (fields && fields.length === 6 && plausible(fields)) return fields
  }
  return null
}

function limitSplit(body: string, limit: number): string[] {
  const parts = body.split('|')
  if (parts.length <= limit) return parts
  return [...parts.slice(0, limit - 1), parts.slice(limit - 1).join('|')]
}

function rightSplit(body: string, limit: number): string[] {
  const parts = body.split('|')
  if (parts.length <= limit) return parts
  return [parts.slice(0, parts.length - limit + 1).join('|'), ...parts.slice(-(limit - 1))]
}

function plausible(fields: string[]): boolean {
  if (!fields[0].trim() || detectType(fields[1]) === null) return false
  const score = fields[4].trim()
  return !score || SCORE_PATTERN.test(score)
}

function parseOptions(raw: string): ExamOption[] {
  return raw
    .replace(/；/g, ';')
    .split(';')
    .map((part) => part.trim())
    .filter(Boolean)
    .map((text, index) => {
      const match = OPTION_PREFIX.exec(text)
      if (match) return { key: match[1].toUpperCase(), text: match[2].trim() }
      return {
        key: index < 26 ? String.fromCharCode(65 + index) : `Q${index + 1}`,
        text,
      }
    })
}

function parseScore(raw: string): number {
  const match = SCORE_PATTERN.exec(raw.replace('分', ''))
  const score = match ? Number.parseFloat(match[0]) : 0
  return Number.isFinite(score) && score > 0 ? score : 0
}

function normalizeAnswer(
  raw: string,
  questionType: ExamQuestionType,
  options: ExamOption[],
): string | null {
  const answer = raw.trim()
  if (!answer) return null
  if (questionType === 'short_answer') return answer
  if (questionType === 'true_false') return normalizeTrueFalse(answer)

  const parts =
    questionType === 'multiple_choice'
      ? answer.split(ANSWER_SEPARATORS).filter((part) => part.trim())
      : [answer]
  const keys = parts.map((part) => matchOption(part, options)).filter(Boolean)
  return keys.length ? keys.join(',') : answer
}

function matchOption(text: string, options: ExamOption[]): string | null {
  const normalized = stripOptionPrefix(text)
  if (!normalized) return null
  for (const option of options) {
    if (option.key.toLowerCase() === normalized.toLowerCase()) return option.key
    if (stripOptionPrefix(option.text) === normalized) return option.key
  }
  return null
}

function stripOptionPrefix(text: string): string {
  const match = OPTION_PREFIX.exec(text.trim())
  return (match ? match[2] : text).trim()
}

function normalizeTrueFalse(answer: string): string {
  const text = answer.trim().toLowerCase()
  if (['正确', '对', 'true', '是', '√', 'yes'].includes(text)) return '正确'
  if (['错误', '错', 'false', '否', '×', 'no'].includes(text)) return '错误'
  if (text === 'a') return '正确'
  if (text === 'b') return '错误'
  return answer.trim()
}
