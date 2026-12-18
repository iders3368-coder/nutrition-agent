"""V4 stage routing and stage-local skips."""
from .formal_scoring import score_v4_question

SCORED = (10, 11, 12, 13, 15, 16, 17, 18, 20, 22, 32, 33, 34, 35, 36)
STAGE_LABELS = {'basic_info': '基本信息', 'medical_history': '疾病用药',
                'health_concerns': '健康诉求', 'lifestyle': '生活习惯', 'report': '报告'}


def supplement_options(bank, session, question):
    from .formal_v3 import applicable_needs, complete

    first = session.get('answers', {}).get('FQ-008')
    # Unchecked boxes in #8 are eligible for a later opt-in. Explicit negatives
    # from a free-text answer are not asked again.
    excluded = set(first) if isinstance(first, (dict, list)) else set()
    applicable = {item['key'] for item in applicable_needs(bank, session)}
    previous = set(session.get('profile', {}).get('v3_q21') or [])
    for key, number in (('pms', 15), ('menopause', 16)):
        if key not in previous and complete(bank, session, bank.question(f'FQ-{number:03d}')):
            excluded.add(key)
    return [option for option in question['options']
            if option['value'] in applicable and option['value'] not in excluded]


def active_numbers(bank, session):
    from .formal_v3 import complete, need, value

    numbers = [2, 3, 4, 7, 9, 5, 6, 8]
    profile = session.get('profile', {})
    age = profile.get('age', 0)
    female = profile.get('sex') == 'female'
    pms = female and age <= 55 and need(session, 'pms') == 'yes'
    menopause = female and 35 <= age <= 55 and need(session, 'menopause') == 'yes'
    if female and age >= 40 and not (pms or menopause):
        numbers.append(14)
        status = value(bank, session, 14)
        pms = age <= 55 and status == 'regular'
        menopause = age <= 55 and status in ('irregular', 'postmenopause')
    if pms:
        numbers.append(15)
    if menopause:
        numbers.append(16)
    selected = [q for q in bank.questions if q.get('needKey') not in (None, 'pms', 'menopause')
                and need(session, q['needKey']) == 'yes']
    health = [q for q in selected if q['stage'] == 'health_concerns']
    numbers.extend(q['sourceNumber'] for q in health if q['required'])
    supplement = bank.question('FQ-021')
    # Keep a completed supplement in the plan so it survives resume/back. Once
    # it adds a need, newly applicable required questions precede all optionals.
    supplement_id = supplement['id']
    # 只有用户用自由文本/语音回答 #8 时才进入一次“还有没有其他诉求”的补充卡。
    # 点选控件代表用户已核对整题，直接按已选维度继续，不再追加 FQ-021。
    supplement_requested = (
        session.get('needMode') == 'narrative'
        or supplement_id in session.get('answers', {})
        or supplement_id in session.get('reopenedQuestions', {})
    )
    supplement_available = (supplement_id in session.get('reopenedQuestions', {}) or
                            bool(supplement_options(bank, session, supplement)))
    if supplement_requested and (supplement_id in session.get('answers', {}) or (
        supplement_available and all(complete(bank, session, bank.question(f'FQ-{n:03d}')) for n in numbers)
    )):
        numbers.append(21)
    numbers.extend(q['sourceNumber'] for q in health if not q['required'])
    numbers.extend([22, 23, 24, 25])
    lifestyle = {q['sourceNumber'] for q in selected if q['stage'] == 'lifestyle'}
    numbers.extend(q['sourceNumber'] for q in bank.questions if q['sourceNumber'] in lifestyle | {17, 18, 26, 27, 29})
    return numbers


def stage_skip(bank, session, current):
    if not current or current['required'] or (session.get('pendingCorrection') or session.get('pendingAnswerConflict')):
        return None
    stage = current['stage']
    pending = []
    next_stage = 'report'
    for number in active_numbers(bank, session):
        question = bank.question(f'FQ-{number:03d}')
        if bank.is_complete(question, session):
            continue
        if question['stage'] != stage:
            next_stage = question['stage']
            break
        if question['required']:
            return None
        pending.append(question['id'])
    if not pending:
        return None
    return {'stage': stage, 'questionIds': pending, 'nextStage': next_stage,
            'nextStageLabel': STAGE_LABELS[next_stage]}
