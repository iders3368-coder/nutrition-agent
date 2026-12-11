"""Small real-model semantic checks; no personal data or credentials are printed."""
from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from service.agents.v3_understanding import interpret_v3
from service.engines.formal_profile import FormalQuestionBank, create_formal_session


async def verify():
    bank = FormalQuestionBank.load(ROOT / 'question-bank/active/questions.nutrition-profile-v3.json')
    session = create_formal_session(bank.version)
    session['profile'].update(age=30, sex='male')
    print('modelMode=real; bankVersion=' + bank.version, flush=True)
    checks = [(8, '我睡眠不好，皮肤干燥。其他方面还没想好。'),
              (6, '我没有用药。'), (32, '我很快感到疲倦。'),
              (32, '以上均无。'), (9, '我身高165厘米，体重110斤。')]
    outcomes = []
    for number, message in checks:
        q = bank._materialize_question(bank.question(f'FQ-{number:03d}'), session)
        try:
            r = await asyncio.wait_for(interpret_v3(q, message), timeout=90)
        except Exception as exc:
            status = getattr(exc, 'status_code', None)
            print(json.dumps({'question': number, 'ok': False, 'errorType': type(exc).__name__, 'status': status}))
            return 1
        if number == 8:
            good = r.needs.get('sleep') == 'yes' and r.needs.get('skin') == 'yes' and 'activity' not in r.needs
        elif number == 6:
            good = not r.complete and isinstance(r.value, dict) and r.value.get('medications') is not None and not r.value.get('supplements')
        elif message == '我很快感到疲倦。':
            good = not r.complete
        elif number == 32:
            good = r.complete and r.value == ['none']
        else:
            good = r.complete and isinstance(r.value, dict) and r.value.get('height') == 165 and r.value.get('weight') == 55
        print(json.dumps({'question': number, 'ok': bool(good), 'complete': r.complete, 'value': r.value,
                          'needs': r.needs, 'missing': r.missing}, ensure_ascii=False), flush=True)
        outcomes.append(good)
    return 0 if all(outcomes) else 1


if __name__ == '__main__':
    raise SystemExit(asyncio.run(verify()))
