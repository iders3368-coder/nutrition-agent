/**
 * Boundary between multimodal understanding services and the assessment session.
 * Services return structured candidates; this module never accepts raw model prose
 * as report evidence.
 */

import { addCandidateFact } from './health-session-engine.mjs';

export const INPUT_MODALITIES = new Set([
  'option',
  'text',
  'voice_transcript',
  'report_extract',
  'skin_photo',
]);

const ANALYSIS_EVENT_KINDS = new Set(['processed', 'finding', 'next_action', 'quality_issue']);

export function applyInputInterpretation(session, { input, interpretation }) {
  validateInput(input);
  validateInterpretation(input, interpretation, session);

  if (input.modality === 'skin_photo' && interpretation.photoQuality.status !== 'passed') {
    return {
      session,
      factCards: [],
      analysisEvents: interpretation.analysisEvents,
      retry: { modality: 'skin_photo', reason: interpretation.photoQuality.reason },
    };
  }

  let updatedSession = session;
  const factCards = [];
  for (const candidate of interpretation.candidates) {
    const fact = {
      ...candidate,
      stage: session.stage,
      source: {
        inputId: input.id,
        modality: input.modality,
        capturedAt: input.capturedAt,
        reference: input.reference,
        evidence: candidate.evidence,
      },
    };
    updatedSession = addCandidateFact(updatedSession, fact);
    const storedFact = updatedSession.facts.find((item) => item.id === candidate.id);
    factCards.push(toFactCard(storedFact));
  }

  return { session: updatedSession, factCards, analysisEvents: interpretation.analysisEvents, retry: null };
}

function validateInput(input) {
  if (!input?.id || !INPUT_MODALITIES.has(input.modality) || !input.capturedAt || !input.reference) {
    throw new Error('Input requires id, supported modality, capturedAt and secure reference');
  }
}

function validateInterpretation(input, interpretation, session) {
  if (!interpretation || !Array.isArray(interpretation.candidates) || !Array.isArray(interpretation.analysisEvents)) {
    throw new Error('Interpretation requires candidates and analysisEvents arrays');
  }
  if (session.status !== 'collecting') {
    throw new Error('Input interpretation is only valid during collection');
  }
  if (input.modality === 'skin_photo') validatePhotoQuality(interpretation.photoQuality);
  for (const event of interpretation.analysisEvents) {
    if (!ANALYSIS_EVENT_KINDS.has(event.kind) || !event.message) {
      throw new Error('Analysis events require an allowed kind and user-visible message');
    }
  }
  for (const candidate of interpretation.candidates) validateCandidate(input, candidate, session);
}

function validatePhotoQuality(photoQuality) {
  if (!photoQuality || !['passed', 'failed'].includes(photoQuality.status)) {
    throw new Error('Skin photo interpretation requires passed or failed photoQuality');
  }
  if (photoQuality.status === 'failed' && !photoQuality.reason) {
    throw new Error('A failed skin photo needs a retake reason');
  }
}

function validateCandidate(input, candidate, session) {
  if (!candidate.id || !candidate.type || candidate.value === undefined || !candidate.evidence) {
    throw new Error('Each candidate needs id, type, value and evidence');
  }
  if (candidate.stage && candidate.stage !== session.stage) {
    throw new Error('A candidate must belong to the active collection stage');
  }
  if (input.modality === 'report_extract' && candidate.type === 'lab_indicator') {
    if (!candidate.value.name || candidate.value.number === undefined || !candidate.value.unit || !candidate.value.observedAt) {
      throw new Error('Lab indicators require name, number, unit and observedAt before confirmation');
    }
    if (!candidate.evidence.page || !candidate.evidence.location) {
      throw new Error('Lab indicators require a source page and location before confirmation');
    }
  }
  if (input.modality === 'skin_photo' && candidate.type !== 'skin_observation') {
    throw new Error('Skin photos may only produce skin_observation candidates');
  }
}

function toFactCard(fact) {
  const awaitingConfirmation = fact.status === 'candidate';
  return {
    id: `confirm-${fact.id}`,
    factId: fact.id,
    status: awaitingConfirmation ? 'awaiting_confirmation' : 'recorded',
    factType: fact.type,
    value: fact.value,
    evidence: fact.source.evidence,
    actions: awaitingConfirmation ? ['confirm', 'edit', 'reject'] : [],
  };
}
