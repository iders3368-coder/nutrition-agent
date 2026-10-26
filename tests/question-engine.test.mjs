import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import test from 'node:test';
import { findTriggeredSignals, isQuestionVisible, nextQuestion } from '../src/question-engine.mjs';

const bank = JSON.parse(
  await readFile(new URL('../question-bank/active/questions.jsright-legacy-20260428.json', import.meta.url)),
);

test('starts with the first source-order question', () => {
  const result = nextQuestion(bank);
  assert.equal(result.type, 'question');
  assert.equal(result.question.id, 'MR-001');
});

test('female-stage question obeys its explicit source condition', () => {
  const stage = bank.questions.find((question) => question.id === 'MR-003');
  assert.equal(isQuestionVisible(stage, { 'MR-001': 'female' }), true);
  assert.equal(isQuestionVisible(stage, { 'MR-001': 'male' }), false);
});

test('urgent bloody-stool signal blocks normal routing', () => {
  const answers = { 'DG-003': 'bloody' };
  const signals = findTriggeredSignals(bank, answers);
  assert.equal(signals.some((signal) => signal.code === 'bloody_stool'), true);
  assert.equal(nextQuestion(bank, answers).type, 'urgent');
});
