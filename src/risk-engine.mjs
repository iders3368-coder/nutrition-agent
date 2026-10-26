/**
 * Deterministic risk rules. The model may explain these results, but cannot
 * change their level or turn an observation into a disease diagnosis.
 */

function confirmedFacts(session) {
  return session.facts.filter((fact) => fact.status === 'confirmed');
}

function findSleepHours(facts) {
  for (const fact of facts) {
    const hours = fact.value?.sleepHours;
    if (typeof hours === 'number') return hours;
  }
  return null;
}

function hasFatigue(facts) {
  return facts.some((fact) => {
    const value = fact.value;
    return value?.fatigue === true || value?.energy === 'low' || value?.symptom === 'fatigue';
  });
}

export function assessRisks(session) {
  const facts = confirmedFacts(session);
  const sleepHours = findSleepHours(facts);
  const fatigue = hasFatigue(facts);
  const results = [];

  if (sleepHours !== null && sleepHours < 6) {
    results.push({
      id: 'risk-sleep-duration',
      topic: 'sleep',
      level: fatigue ? 'high_attention' : 'attention',
      label: '睡眠时长关注',
      summary: `记录的平均睡眠约 ${sleepHours} 小时，属于需要优先关注的生活方式信号。`,
      ruleId: 'sleep-hours-lt-6',
      evidenceFactIds: facts.filter((fact) => fact.value?.sleepHours === sleepHours).map((fact) => fact.id),
      disclaimer: '这是健康管理提示，不是疾病诊断。',
    });
  } else if (sleepHours !== null && sleepHours < 7) {
    results.push({
      id: 'risk-sleep-duration',
      topic: 'sleep',
      level: 'attention',
      label: '睡眠时长关注',
      summary: `记录的平均睡眠约 ${sleepHours} 小时，建议继续观察规律性和白天状态。`,
      ruleId: 'sleep-hours-lt-7',
      evidenceFactIds: facts.filter((fact) => fact.value?.sleepHours === sleepHours).map((fact) => fact.id),
      disclaimer: '这是健康管理提示，不是疾病诊断。',
    });
  }

  if (fatigue) {
    results.push({
      id: 'risk-energy-low',
      topic: 'energy',
      level: 'attention',
      label: '白天精力关注',
      summary: '记录中出现白天精力偏低或疲劳描述，建议结合睡眠、活动和情绪记录继续观察。',
      ruleId: 'fatigue-present',
      evidenceFactIds: facts.filter((fact) => fact.value?.fatigue === true || fact.value?.energy === 'low' || fact.value?.symptom === 'fatigue').map((fact) => fact.id),
      disclaimer: '这是健康管理提示，不是疾病诊断。',
    });
  }

  return results;
}
