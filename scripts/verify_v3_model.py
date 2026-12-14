"""Small real-model semantic checks; no personal data or credentials are printed."""
from __future__ import annotations

import asyncio
import json
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from service.agents.v3_understanding import interpret_v3
from service.engines.formal_profile import FormalQuestionBank, create_formal_session


CHECKS = [
    {
        'name': 'q8_explicit_needs_without_inference',
        'question': 8,
        'message': '我睡眠不好，皮肤干燥。其他方面还没想好。',
        'validate': lambda r: (
            r.needs.get('sleep') == 'yes'
            and r.needs.get('skin') == 'yes'
            and 'activity' not in r.needs
            and all(value != 'no' for value in r.needs.values())
        ),
    },
    {
        'name': 'q6_medications_only',
        'question': 6,
        'message': '我只吃降压药，没有吃补充剂。',
        'validate': lambda r: (
            isinstance(r.value, dict)
            and isinstance(r.value.get('medications'), str)
            and '降压药' in r.value['medications']
            and isinstance(r.value.get('supplements'), str)
            and any(word in r.value['supplements'] for word in ('无', '没有', '未'))
        ),
    },
    {
        'name': 'q6_supplements_only',
        'question': 6,
        'message': '我没有吃药，只吃维生素D补充剂。',
        'validate': lambda r: (
            isinstance(r.value, dict)
            and isinstance(r.value.get('supplements'), str)
            and '维生素D' in r.value['supplements']
            and isinstance(r.value.get('medications'), str)
            and any(word in r.value['medications'] for word in ('无', '没有', '未'))
        ),
    },
    {
        'name': 'q32_partial_not_complete',
        'question': 32,
        'message': '我很快感到疲倦。',
        'validate': lambda r: not r.complete and r.value == ['1'],
    },
    {
        'name': 'q32_none',
        'question': 32,
        'message': '以上均无。',
        'validate': lambda r: r.complete and r.value == ['none'],
    },
    {
        'name': 'q9_cm_and_jin',
        'question': 9,
        'message': '我身高165厘米，体重110斤。',
        'validate': lambda r: (
            r.complete
            and isinstance(r.value, dict)
            and r.value.get('height') == 165
            and r.value.get('weight') == 55
        ),
    },
    {
        'name': 'q4_explicit_structured_safety_value',
        'question': 4,
        'message': '我怀孕了。',
        'validate': lambda r: (
            isinstance(r.value, dict)
            and r.value.get('reproductive') == 'pregnant'
        ),
    },
    {
        'name': 'q32_rejects_non_question_option',
        'question': 32,
        'message': '我觉得压力很大。',
        'validate': lambda r: not r.complete and r.value not in (['7'], '7'),
    },
]


async def verify():
    bank = FormalQuestionBank.load(ROOT / 'question-bank/active/questions.nutrition-profile-v3.json')
    session = create_formal_session(bank.version)
    session['profile'].update(age=30, sex='male')
    print('modelMode=real; bankVersion=' + bank.version, flush=True)
    outcomes = []
    failures = []
    for check in CHECKS:
        number = check['question']
        question = bank._materialize_question(bank.question(f'FQ-{number:03d}'), session)
        started = datetime.now().astimezone().isoformat(timespec='seconds')
        try:
            result = await asyncio.wait_for(
                interpret_v3(question, check['message'], answer_mode='text'),
                timeout=90,
            )
            good = bool(check['validate'](result))
            output = {
                'case': check['name'],
                'question': number,
                'ok': good,
                'complete': result.complete,
                'value': result.value,
                'needs': result.needs,
                'missing': result.missing,
                'startedAt': started,
            }
        except Exception as exc:
            good = False
            output = {
                'case': check['name'],
                'question': number,
                'ok': False,
                'startedAt': started,
                'errorType': type(exc).__name__,
                'status': getattr(exc, 'status_code', None),
            }
        print(json.dumps(output, ensure_ascii=False), flush=True)
        outcomes.append(good)
        if not good:
            failures.append(check['name'])
    summary = {
        'modelMode': 'real',
        'passed': sum(outcomes),
        'total': len(outcomes),
        'failedCases': failures,
        'finishedAt': datetime.now().astimezone().isoformat(timespec='seconds'),
    }
    print(json.dumps(summary, ensure_ascii=False), flush=True)
    return 0 if all(outcomes) else 1


if __name__ == '__main__':
    raise SystemExit(asyncio.run(verify()))
