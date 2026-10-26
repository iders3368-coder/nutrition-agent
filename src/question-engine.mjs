/**
 * Deterministic questionnaire routing. The caller owns persistence and consent.
 */

function answerValue(answers, questionId) {
  const answer = answers?.[questionId];
  return answer && typeof answer === 'object' && 'value' in answer ? answer.value : answer;
}

export function matchesCondition(condition, answers) {
  const actual = answerValue(answers, condition.questionId);

  switch (condition.operator) {
    case 'answered':
      return actual !== undefined && actual !== null && actual !== '';
    case 'equals':
      return actual === condition.value;
    case 'notEquals':
      return actual !== condition.value;
    case 'contains':
      return Array.isArray(actual) && actual.includes(condition.value);
    case 'greaterThan':
      return typeof actual === 'number' && actual > condition.value;
    case 'lessThan':
      return typeof actual === 'number' && actual < condition.value;
    default:
      throw new Error(`Unsupported condition operator: ${condition.operator}`);
  }
}

export function isQuestionVisible(question, answers) {
  return question.showIf.every((condition) => matchesCondition(condition, answers));
}

export function findTriggeredSignals(bank, answers) {
  return bank.questions.flatMap((question) =>
    question.riskSignals
      .filter((signal) => matchesCondition(signal.trigger, answers))
      .map((signal) => ({ questionId: question.id, ...signal })),
  );
}

export function nextQuestion(bank, answers = {}) {
  const urgentSignals = findTriggeredSignals(bank, answers).filter(
    (signal) => signal.level === 'urgent',
  );

  if (urgentSignals.length > 0) {
    return { type: 'urgent', signals: urgentSignals };
  }

  const question = bank.questions.find(
    (candidate) =>
      isQuestionVisible(candidate, answers) && answerValue(answers, candidate.id) === undefined,
  );

  return question ? { type: 'question', question } : { type: 'review' };
}
