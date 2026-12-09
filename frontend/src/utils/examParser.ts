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
  多选: 'multiple_choice',
  多选题: 'multiple_choice',
  判断: 'true_false',
  判断题: 'true_false',
  简答: 'short_answer',
  简答题: 'short_answer',
}

const CHOICE_TYPES = new Set<ExamQuestionType>(['single_choice', 'multiple_choice'])
const ANSWER_SEPARATORS = /[；;，,、]/

/** 解析 Dify 返回的一行：`***题干|题型|选项;选项|答案|分值|解析`。 */
export function parseExamLine(line: string): ExamQuestionDraft | null {
  const body = line.trim().replace(/^\*+/, '').trim()
  if (!body) return null
  let fields = body.split('|')
  if (fields.length !== 6) {
    const parts = body.split('|')
    if (parts.length < 6) return null
    fields = [parts.slice(0, parts.length - 5).join('|'), ...parts.slice(-5)]
  }

  const [questionText, rawType, rawOptions, rawAnswer, rawScore, rawExplanation] = fields.map(
    (field) => field.trim(),
  )
  const questionType = TYPE_ALIASES[rawType]
  if (!questionType || !questionText) return null

  const options = CHOICE_TYPES.has(questionType) ? parseOptions(rawOptions) : []
  if (CHOICE_TYPES.has(questionType) && options.length < 2) return null

  const score = Number.parseFloat(rawScore.replace('分', ''))
  if (!Number.isFinite(score) || score <= 0) return null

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
  const questions: ExamQuestionDraft[] = []
  for (const line of lines) {
    const question = parseExamLine(line)
    if (question) questions.push(question)
  }
  return { questions, rest }
}

export function totalQuestionScore(questions: ExamQuestionDraft[]): number {
  return Math.round(questions.reduce((sum, question) => sum + question.score, 0) * 100) / 100
}

function parseOptions(raw: string): ExamOption[] {
  return raw
    .replace(/；/g, ';')
    .split(';')
    .map((part) => part.trim())
    .filter(Boolean)
    .map((text, index) => ({
      key: index < 26 ? String.fromCharCode(65 + index) : `Q${index + 1}`,
      text,
    }))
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
  const normalized = text.replace(/^\s*[A-Za-z][.、:：)）]\s*/, '').trim()
  for (const option of options) {
    if (option.key.toLowerCase() === normalized.toLowerCase()) return option.key
    if (option.text.replace(/^\s*[A-Za-z][.、:：)）]\s*/, '').trim() === normalized) {
      return option.key
    }
  }
  return null
}

function normalizeTrueFalse(answer: string): string {
  const text = answer.trim().toLowerCase()
  if (['正确', '对', 'true', '是', '√', 'yes'].includes(text)) return '正确'
  if (['错误', '错', 'false', '否', '×', 'no'].includes(text)) return '错误'
  return answer.trim()
}
