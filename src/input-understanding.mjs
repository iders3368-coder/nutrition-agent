/**
 * Development input adapter. It proves the orchestration contract without
 * pretending that regex is a production medical NLP model. Replace this with
 * an LLM/function-calling adapter that returns the same candidate protocol.
 */

export function createLocalInputInterpreter() {
  return {
    async interpret({ input, stage }) {
      if (input.modality === 'option') return interpretOption(input, stage);
      if (input.modality === 'report_extract' && input.demoExtract) {
        return {
          candidates: [{
            id: `${input.id}-ldl`,
            type: 'lab_indicator',
            sensitivity: 'sensitive',
            stage,
            value: { name: '演示 LDL-C', number: 3.2, unit: 'mmol/L', observedAt: '2026-10-01' },
            evidence: { page: 2, location: '演示检测表第 3 行', excerpt: '本地演示：LDL-C 3.2 mmol/L' },
          }],
          analysisEvents: [{ kind: 'finding', message: '已完成演示报告解析，指标仍需您确认。' }],
        };
      }
      if (input.modality === 'skin_photo' && input.demoQuality) {
        if (input.demoQuality === 'failed') {
          return {
            photoQuality: { status: 'failed', reason: '演示：画面模糊或光线不足。' },
            candidates: [],
            analysisEvents: [{ kind: 'quality_issue', message: '演示：照片未通过质量检查，请重拍。' }],
          };
        }
        return {
          photoQuality: { status: 'passed' },
          candidates: [{
            id: `${input.id}-skin`,
            type: 'skin_observation',
            sensitivity: 'sensitive',
            stage,
            value: { dryness: 'mild', oiliness: 'noticeable', note: '演示观察，不是皮肤病诊断' },
            evidence: { region: '面部正面', quality: 'passed', excerpt: '本地演示观察' },
          }],
          analysisEvents: [{ kind: 'finding', message: '已完成演示皮肤观察，仍需您确认。' }],
        };
      }
      if (input.modality !== 'text' && input.modality !== 'voice_transcript') {
        return { candidates: [], analysisEvents: [{ kind: 'next_action', message: '当前本地适配器只解析文字或语音转写；其他输入请接入对应理解服务。' }] };
      }
      const text = String(input.text ?? input.transcript ?? '').trim();
      const candidates = [];
      if (stage === 'basic_info') {
        const age = text.match(/(?:我)?(?:今年)?\s*(\d{1,3})\s*岁/);
        if (age) candidates.push(candidate(input, stage, 'profile_detail', 'sensitive', { age: Number(age[1]) }, age[0]));
      }
      if (stage === 'health_concerns') {
        candidates.push(candidate(input, stage, 'health_concern', 'sensitive', { statement: text }, text));
      }
      const sleepMatch = text.match(/(?:睡|睡眠)[^0-9]{0,8}(\d+(?:\.\d+)?)\s*(?:小时|h)/i);
      if (sleepMatch) {
        const hours = Number(sleepMatch[1]);
        candidates.push(candidate(input, stage, 'lifestyle_habit', 'ordinary', { sleepHours: hours }, sleepMatch[0]));
      }
      if (/(疲劳|疲惫|没精神|精力低|乏力)/.test(text)) {
        candidates.push(candidate(input, stage, 'lifestyle_habit', 'ordinary', { fatigue: true, energy: 'low' }, text));
      }
      if (stage === 'medical_history') {
        if (/(过敏|不耐受)/.test(text)) candidates.push(candidate(input, stage, 'allergy', 'sensitive', { statement: text }, text));
        if (/(服用|用药|药物|吃药)/.test(text)) candidates.push(candidate(input, stage, 'medication', 'sensitive', { statement: text }, text));
        if (/(高血压|糖尿病|高血脂|哮喘|甲状腺|疾病|确诊)/.test(text)) candidates.push(candidate(input, stage, 'condition', 'sensitive', { statement: text }, text));
      }
      return {
        candidates,
        analysisEvents: [
          { kind: 'processed', message: '已完成输入整理。' },
          ...(candidates.length > 0
            ? [{ kind: 'finding', message: `识别到 ${candidates.length} 项可用于健康评估的信息，请核对页面中的记录。` }]
            : [{ kind: 'next_action', message: '暂未识别到结构化健康信息，可以补充睡眠、精力或生活习惯描述。' }]),
        ],
      };
    },
  };
}

const OPTION_FACTS = Object.freeze({
  age_under_18: ['profile_detail', 'sensitive', { ageRange: 'under_18' }],
  age_18_29: ['profile_detail', 'sensitive', { ageRange: '18_29' }],
  age_30_39: ['profile_detail', 'sensitive', { ageRange: '30_39' }],
  age_40_49: ['profile_detail', 'sensitive', { ageRange: '40_49' }],
  age_50_59: ['profile_detail', 'sensitive', { ageRange: '50_59' }],
  age_60_plus: ['profile_detail', 'sensitive', { ageRange: '60_plus' }],
  concern_sleep: ['health_concern', 'sensitive', { topic: 'sleep', label: '睡眠' }],
  concern_energy: ['health_concern', 'sensitive', { topic: 'energy', label: '精力状态' }],
  concern_digestion: ['health_concern', 'sensitive', { topic: 'digestion', label: '消化与饮食' }],
  concern_skin: ['health_concern', 'sensitive', { topic: 'appearance', label: '皮肤状态' }],
  concern_weight: ['health_concern', 'sensitive', { topic: 'weight_management', label: '体重管理' }],
  concern_stress: ['health_concern', 'sensitive', { topic: 'sleep', label: '压力与情绪' }],
  sleep_under_5: ['lifestyle_habit', 'ordinary', { sleepHours: 4 }],
  sleep_5_6: ['lifestyle_habit', 'ordinary', { sleepHours: 5.5 }],
  sleep_6_7: ['lifestyle_habit', 'ordinary', { sleepHours: 6.5 }],
  sleep_7_8: ['lifestyle_habit', 'ordinary', { sleepHours: 7.5 }],
  sleep_over_8: ['lifestyle_habit', 'ordinary', { sleepHours: 8.5 }],
  medical_none: ['condition', 'sensitive', { reportedNone: true }],
  medical_details: ['condition', 'sensitive', { needsDetails: true }],
});

function interpretOption(input, stage) {
  const option = OPTION_FACTS[input.optionCode];
  if (!option) throw new Error('Unsupported conversational option');
  if (input.optionStage !== stage) throw new Error('Option does not belong to the active stage');
  const [type, sensitivity, value] = option;
  const label = String(input.optionLabel ?? input.optionCode);
  return {
    candidates: [{
      id: `${input.id}-option`,
      type,
      sensitivity,
      stage,
      value,
      evidence: { optionCode: input.optionCode, label },
    }],
    analysisEvents: [{
      kind: sensitivity === 'sensitive' ? 'next_action' : 'processed',
      message: sensitivity === 'sensitive' ? '已整理为待你确认的信息。' : '已记录这项生活习惯。',
    }],
  };
}

function candidate(input, stage, type, sensitivity, value, excerpt) {
  return {
    id: `${input.id}-${type}`,
    type,
    sensitivity,
    stage,
    value,
    evidence: { excerpt, sourceType: input.modality },
  };
}
