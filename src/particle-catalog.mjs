/**
 * Health-particle catalog. Particles are not products and do not make medical
 * claims. A later product service may map an eligible particle to SKUs.
 */

const PARTICLES = Object.freeze([
  {
    id: 'particle-sleep-routine',
    name: '睡眠规律支持',
    topics: ['sleep', 'energy'],
    intent: 'behavior_support',
    evidenceLevel: 'general_education',
    safety: { requiresMedicationReview: false, requiresAllergyReview: false },
    description: '帮助用户建立睡眠与起床记录、睡前减刺激等行为计划。',
  },
  {
    id: 'particle-daylight-activity',
    name: '日间活动与光照支持',
    topics: ['energy', 'sleep'],
    intent: 'behavior_support',
    evidenceLevel: 'general_education',
    safety: { requiresMedicationReview: false, requiresAllergyReview: false },
    description: '帮助用户安排日间活动、自然光和精力变化记录。',
  },
  {
    id: 'particle-hydration-log',
    name: '饮水记录支持',
    topics: ['hydration'],
    intent: 'behavior_support',
    evidenceLevel: 'general_education',
    safety: { requiresMedicationReview: true, requiresAllergyReview: false },
    description: '记录饮水和活动情况，不替代个体化液体管理方案。',
  },
]);

export function createParticleCatalog(particles = PARTICLES) {
  const normalized = [...particles];
  return {
    version: 'local-v1',
    match({ topics = [], facts = [] } = {}) {
      const topicSet = new Set(topics);
      const hasMedication = facts.some((fact) => fact.type === 'medication');
      const hasAllergy = facts.some((fact) => fact.type === 'allergy');
      return normalized
        .filter((particle) => particle.topics.some((topic) => topicSet.has(topic)))
        .filter((particle) => !particle.safety.requiresMedicationReview || !hasMedication)
        .filter((particle) => !particle.safety.requiresAllergyReview || !hasAllergy)
        .map((particle) => ({
          ...particle,
          status: 'education_only',
          skuRecommendation: null,
        }));
    },
  };
}

export const DEFAULT_PARTICLE_CATALOG = createParticleCatalog();
