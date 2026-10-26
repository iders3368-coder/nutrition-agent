/**
 * Small, versioned knowledge adapter used by the local vertical slice.
 * Replace this adapter with a reviewed KB/RAG implementation without changing
 * the agent runtime contract.
 */

const ENTRIES = Object.freeze([
  {
    id: 'kb-sleep-001',
    version: 'local-v1',
    topic: 'sleep',
    title: '规律睡眠与睡眠时长',
    content: '优先固定起床时间，逐步把可用睡眠时间安排到更稳定的范围，并减少睡前强光和高刺激活动。',
    source: '本地健康教育内容（待专业审核）',
    evidenceLevel: 'general_education',
    contraindications: [],
  },
  {
    id: 'kb-energy-001',
    version: 'local-v1',
    topic: 'energy',
    title: '白天精力管理',
    content: '把任务拆成短时段，白天安排适量活动和自然光暴露，并记录睡眠、精力和咖啡因摄入的变化。',
    source: '本地健康教育内容（待专业审核）',
    evidenceLevel: 'general_education',
    contraindications: [],
  },
  {
    id: 'kb-hydration-001',
    version: 'local-v1',
    topic: 'hydration',
    title: '日常饮水记录',
    content: '根据口渴、活动量和环境记录饮水情况，不把统一饮水量当成适合所有人的固定处方。',
    source: '本地健康教育内容（待专业审核）',
    evidenceLevel: 'general_education',
    contraindications: ['已确认需要限制液体摄入的人群需先遵循专业人士给出的方案'],
  },
]);

export function createKnowledgeBase(entries = ENTRIES) {
  const normalized = [...entries];
  return {
    version: 'local-v1',
    search({ topics = [], terms = [] } = {}) {
      const wantedTopics = new Set(topics);
      const normalizedTerms = terms.map((term) => String(term).toLowerCase());
      return normalized.filter((entry) => {
        if (wantedTopics.size > 0 && !wantedTopics.has(entry.topic)) return false;
        if (normalizedTerms.length === 0) return true;
        const haystack = `${entry.title} ${entry.content} ${entry.topic}`.toLowerCase();
        return normalizedTerms.some((term) => haystack.includes(term));
      });
    },
  };
}

export const DEFAULT_KNOWLEDGE_BASE = createKnowledgeBase();
