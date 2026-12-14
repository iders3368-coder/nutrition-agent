"""Compile the unchanged business V3 workbook plus explicit execution policy."""
from __future__ import annotations

import argparse
import hashlib
import json
import re
from pathlib import Path

from openpyxl import load_workbook

ROOT = Path(__file__).resolve().parents[1]
VERSION = 'nutrition-profile-v3'
NEEDS = [('weight', '体重/体型'), ('energy', '精力管理'), ('immunity', '免疫力'),
         ('eyes', '眼部'), ('skin', '皮肤'), ('hair_nails', '头发与指甲'), ('muscle', '肌肉'),
         ('joints', '关节'), ('stress', '情绪与压力'), ('sleep', '睡眠'), ('pms', '月经/经前症状'),
         ('menopause', '围绝经期症状'), ('tobacco_alcohol', '烟酒'), ('activity', '运动'),
         ('nutrition', '饮食与营养'), ('aging', '抗衰'), ('memory', '脑力/记忆')]
BRANCHES = {10: 'eyes', 11: 'skin', 12: 'hair_nails', 13: 'stress', 15: 'pms',
            16: 'menopause', 17: 'tobacco_alcohol', 18: 'tobacco_alcohol', 19: 'activity',
            20: 'sleep', 30: 'weight', 31: 'weight', 32: 'energy', 33: 'immunity',
            34: 'muscle', 35: 'joints', 36: 'memory'}
# 2026-12-10 用户决定：#37 非重大手术、#38 饮食模式、#39 抗衰 不再使用，不进激活题库。
# 源工作簿保留原文（业务文档），仅在编译期排除；#8 的“抗衰”诉求项按用户要求保留。
EXCLUDED_NUMBERS = {37, 38, 39}


def choice(value, label=None, **extra):
    return {'value': str(value), 'label': label or str(value), **extra}


def field(key, label, kind='single_choice', options=None, **extra):
    return {'key': key, 'label': label, 'type': kind, 'options': options or [], **extra}


def hash_options(text):
    return [part.strip() for part in re.findall(r'#+([^#\n]+)', text or '') if part.strip()]


def visible_label(label):
    """选项是对用户展示的，不能把“（不计分）/（反向计分）”这类计分口径带出去。"""
    cleaned = re.sub(r'[（(]\s*(?:不|反向)?计分\s*[）)]', '', str(label or '')).strip()
    return cleaned or str(label or '').strip()


def numbered_options(text):
    return [choice(m.group(1), m.group(2).strip().rstrip('：:').split('：是')[0].split(':是')[0])
            for m in re.finditer(r'^\s*(\d+)\s*[.．]\s*(.+)', text, re.M)]


def compile_v3(source, output):
    workbook = load_workbook(source, data_only=False)
    by_name = {sheet.title.strip(): sheet for sheet in workbook}
    sheet = by_name['AI营养师问题库 V3']
    principles = by_name['AI营养师提问原则']
    questions = []
    for row in range(3, sheet.max_row + 1):
        number = sheet.cell(row, 1).value
        if not isinstance(number, int):
            continue
        if number in EXCLUDED_NUMBERS:
            continue
        raw = str(sheet.cell(row, 8).value or '')
        head = raw.split('\n\n')[0]
        # Choices are compiled separately; internal implementation notes stay in metadata.
        text = '\n'.join(
            line for line in head.splitlines()
            if not line.lstrip().startswith('#')
            and not re.match(r'^\s*(?:[a-z]\s*[.、．)]|\d+\s*[.、．)])\s*', line, re.I)
        ).strip()
        q = {'id': f'FQ-{number:03d}', 'sourceNumber': number, 'sequence': number * 10,
             'stage': ('consent' if number == 1 else 'basic_info' if number in (2, 3, 4, 9)
                       else 'medical_history' if number in (5, 6, 7, 37)
                       else 'optional_diet' if number in (27, 28, 29, 38)
                       else 'lifestyle' if 17 <= number <= 26 else 'health_concerns'),
             'required': number not in (27, 28, 29, 37, 38, 39),
             'enabled': number not in (37, 38, 39),
             'text': text, 'answerType': 'multi_choice', 'options': [], 'inputs': [],
             'optionGroups': [], 'profileFields': [f'v3_q{number}'], 'domain': BRANCHES.get(number, 'baseline'),
             'showIf': [], 'dependsOn': [], 'answerVariants': [], 'reuseRules': [], 'safety': {},
             'sourceReference': f"'{sheet.title}'!H{row}",
             'sourceMetadata': {str(sheet.cell(2, col).value): sheet.cell(row, col).value for col in range(1, 13)},
             'scoringSource': [f"'{sheet.title}'!J{row}", f"'{sheet.title}'!K{row}"],
             'needKey': BRANCHES.get(number)}
        labels = hash_options(raw)
        q['options'] = [choice(label, exclusive=('以上均无' in label or '无以上情况' in label)) for label in labels]
        if number == 1:
            q.update(answerType='single_choice', profileFields=['service_consent'], options=[choice('agreed', '同意'), choice('declined', '不同意')])
        elif number == 2:
            q.update(answerType='number', profileFields=['age'], min=0, max=120, unit='岁', safety={'kind': 'minor', 'code': 'under_age', 'message': '本服务仅面向年满18周岁的成年人。'})
        elif number == 3:
            q.update(answerType='single_choice', profileFields=['sex'], options=[choice('male', '男'), choice('female', '女')])
        elif number == 4:
            q.update(answerType='compound', profileFields=[], inputs=[
                field('reproductive', '生育状态（没有相关状态请选择“以上均无”）', options=[
                    choice('trying', '备孕'), choice('pregnant', '怀孕'), choice('lactating', '哺乳'),
                    choice('partner_trying', '与伴侣备孕'), choice('none', '以上均无')],
                    required=False, profileField='v3_reproductive_status'),
                field('special', '特殊健康状况或近3个月内重大手术', options=[choice('yes', labels[-3]), choice('no', '无')], profileField='v3_special_screening'),
                field('acute', '近期急性症状', options=[choice('yes', labels[-2]), choice('no', '无')], profileField='v3_acute_screening')],
                text='请勾选符合的情况；如以下均不符合，选择“以上均无”。',
                selectionLayout='admission_screening',
                safety={'kind':'v3_admission','code':'admission_safety','message':'当前情况需要由医疗专业人员评估，本次服务暂停。'})
        elif number == 5:
            q['options'] = []
            current_group = None
            for line in raw.splitlines():
                if line.startswith('#') and '▼' in line:
                    current_group = {'id': f'g{len(q["optionGroups"])}', 'label': line.strip('# ▼'), 'options': []}
                    q['optionGroups'].append(current_group)
                elif line.startswith('##'):
                    label = line.lstrip('#').strip()
                    q['options'].append(choice(label))
                    current_group['options'].append(label)
                elif line.startswith('#'):
                    label = line.lstrip('#').strip()
                    q['options'].append(choice('none' if '均无' in label else 'other', label, exclusive='均无' in label))
            for option in q['options']:
                if option['value'] in ('高血压', '低血压'):
                    option['group'] = 'blood_pressure'
            q['profileFields'] = ['known_conditions']
        elif number == 6:
            q.update(answerType='compound', profileFields=[], inputs=[
                field('medications', '当前药物', 'short_text', placeholder='有请填写；没有填“无”', profileField='current_medications'),
                field('supplements', '膳食补充剂', 'short_text', placeholder='有请填写；没有填“无”', profileField='current_supplements')])
        elif number == 7:
            q['profileFields'] = ['food_allergies']
        elif number == 8:
            q.update(answerType='compound', profileFields=[], text=raw.split('\n\n')[0],
                     requiresAllInputs=True,
                     inputs=[field(key, label, options=[choice('yes', '有需求'), choice('no', '无需求')], profileField=f'need_{key}') for key, label in NEEDS])
        elif number == 9:
            q.update(answerType='compound', profileFields=[], inputs=[
                field('height', '身高（厘米）', 'number', min=80, max=250, profileField='height_cm'),
                field('weight', '体重（公斤）', 'number', min=20, max=350, profileField='weight_kg')])
            q['hint'] = '示例：165 厘米，55 公斤（或 110 斤）'
        elif number == 10:
            q['options'] = [choice('screen', '长时间使用屏幕或近距离用眼'), *[choice(label) for label in labels],
                            choice('environment', '受风沙、空调、干燥环境触发'), choice('none', '以上情况均无', exclusive=True)]
        elif number == 12:
            pass
        elif number == 13:
            names = ['失去控制', '很多困难却未能克服', '超出自己的应对能力', '经常感到紧张或压力很大', '事事不顺']
            full = re.findall(r'^\s*[a-e]\.\s*(.+)', raw, re.M)
            q['options'] = [choice(key, label) for key, label in zip(names, full)] + [choice('none', '以上均无', exclusive=True)]
        elif number == 14:
            q.update(answerType='single_choice', options=[choice('regular', labels[0]), choice('irregular', labels[1]), choice('postmenopause', labels[2])])
        elif number in (15, 16, 32, 33, 35):
            q['options'] = numbered_options(raw)
            for option in q['options']:
                if '以上均无' in option['label']:
                    option['value'] = 'none'
                    option['exclusive'] = True
            q['hint'] = '请核对所有项目后提交。未勾选表示本题中该项不符合；没有相关情况请选择“以上均无”。'
            if number == 35:
                # 分组标题“疼痛：/活动困难：”只是源表分类，选项已是平铺列表，不留在题干里
                q['text'] = '您的髋部或膝部关节是否有以下疼痛或活动困难？'
        elif number == 17:
            q.update(answerType='compound', profileFields=[], inputs=[
                field('frequency', '过去一年饮酒频率', options=[choice(x) for x in ['从不', '每月一次或以下', '每月二至四次', '每周两至三次', '每周四次或更多']]),
                field('quantity', '饮酒日通常一天的饮酒单位数', options=[choice(x) for x in ['0–2', '3–4', '5–6', '7–9', '10单位或以上']], requiredWhen={'field': 'frequency', 'values': ['每月一次或以下', '每月二至四次', '每周两至三次', '每周四次或更多']}),
                field('binge', '一次至少5份酒的频率', options=[choice(x) for x in ['从不', '每月少于一次', '每月一次', '每周一次', '几乎每天或每天']], requiredWhen={'field': 'frequency', 'values': ['每月一次或以下', '每月二至四次', '每周两至三次', '每周四次或更多']})])
            q['hint'] = raw[raw.index('（简单估算'):raw.index('）', raw.index('（简单估算')) + 1]
        elif number == 18:
            states = ['从不吸烟', '目前吸烟', '已戒烟≥15年', '戒烟<15年', '不吸烟，但与二手烟生活超过20年']
            q.update(answerType='compound', profileFields=[], inputs=[field('state', '吸烟状态', options=[choice(x) for x in states]),
                field('years', '累计烟龄（年）', 'number', min=0, max=110, requiredWhen={'field': 'state', 'values': states[1:4]}),
                field('cigarettesPerDay', '平均每天支数', 'number', min=0, max=200, requiredWhen={'field': 'state', 'values': states[1:4]})])
        elif number == 19:
            q.update(answerType='compound', profileFields=[], inputs=[
                field('highIntensityDays', '每周高强度天数（没有填0）', 'number', min=0, max=7, integer=True),
                field('highIntensityMinutes', '高强度每次分钟（没有填0）', 'number', min=0, max=1440),
                field('moderateIntensityDays', '每周中等强度天数（没有填0）', 'number', min=0, max=7, integer=True),
                field('moderateIntensityMinutes', '中等强度每次分钟（没有填0）', 'number', min=0, max=1440),
                field('sittingHours', '每天坐着小时', 'number', min=0, max=24)])
            q['hint'] = '高强度：明显费力、呼吸很喘。中等强度：有点费劲，呼吸比平常喘一点。'
        elif number == 20:
            q['options'] = [choice(x) for x in ['平均每日睡眠少于7小时', '入睡困难', '夜间容易醒', '早醒无法入睡', '对睡眠质量不满意', '睡眠问题已经对生活造成影响']] + [choice('none', '以上均无', exclusive=True)]
        elif number == 21:
            q.update(options=[], text='您是否还有以下方面的诉求？可多选。', hint='仅补充尚未明确的诉求；未选中不会记录为无需求。')
        elif number == 22:
            activity_types = [choice(labels[0], exclusive=True)] + [choice(x) for x in labels[1:6]]
            q.update(answerType='compound', profileFields=[], inputs=[field('types', '运动类型', 'multi_choice', activity_types),
                field('frequency', '有规律活动时每周频率', options=[choice(x) for x in labels[6:]], required=False,
                      hiddenWhen={'field': 'types', 'values': [labels[0]]})])
        elif number in (23, 37):
            q.update(answerType='short_text', options=[])
            if number == 23:
                q['profileFields'] = ['diet_description']
                # 示例只作为小字提示出现，题干保持一句问话
                q['hint'] = '早餐：肉包、菜包、黑咖啡；午餐：米饭、肉和蔬菜；下午加餐：少糖奶茶；晚餐：米饭、排骨、大白菜。'
        elif number == 24:
            q.update(answerType='compound', profileFields=[], inputs=[field(key, label, options=[choice(x) for x in labels[:3]], profileField=key) for key, label in [('dairy_frequency', '乳制品'), ('nuts_frequency', '坚果与种子'), ('fish_frequency', '深海鱼')]])
        elif number == 26:
            q.update(answerType='single_choice')
        elif number == 30:
            options = []
            for sex in ('female', 'male'):
                for shape in (1, 3, 5, 7):
                    options.append(choice(
                        f'{sex}_{shape}', f'体型示意图 {shape}',
                        image=f'assets/body-shape/{sex}-{shape}.png',
                    ))
            q.update(answerType='single_choice', profileFields=['body_shape'], options=options,
                     required=True, enabled=True,
                     text='请选择一张最接近您目前体型的示意图。',
                     hint='这只是自我评估示意，不是医学诊断。请选择与自身接近的一张。')
        elif number == 31:
            q.update(answerType='single_choice', text='关于体重或体型，您目前最希望实现什么？请选择一项。')
        elif number == 34:
            q.update(answerType='number', options=[], min=0, max=10, integer=True, hint='0分：恢复非常差；5分：恢复一般；10分：恢复非常好。')
        elif number == 36:
            q['options'] = [choice('1', labels[0]), choice('2', labels[1]), choice('none', labels[2], exclusive=True)]
        if q['answerType'] == 'compound':
            for item in q['inputs']:
                item.setdefault('profileField', f'v3_q{number}_{item["key"]}')
        if number == 25:
            for option in q['options']:
                if option['value'] in ('三餐规律', '三餐不规律'): option['group'] = 'meal_regularity'
                if option['value'] in ('吃饭很快（通常一餐在10-15分钟内吃完）', '细嚼慢咽'): option['group'] = 'meal_speed'
        if number == 31:
            for option in q['options']:
                if option['value'] == '暂时没有明确目标': option['exclusive'] = True
        if number == 29:
            for option in q['options']:
                if option['value'] in ('久坐', '久站'): option['group'] = 'work_posture'
        for option in q.get('options') or []:
            option['label'] = visible_label(option['label'])
        for item in q.get('inputs') or []:
            for option in item.get('options') or []:
                option['label'] = visible_label(option['label'])
        questions.append(q)
    if {q['sourceNumber'] for q in questions} != set(range(1, 40)) - EXCLUDED_NUMBERS:
        raise ValueError('V3 source must contain questions 1–39 minus %s' % sorted(EXCLUDED_NUMBERS))
    data = {'schemaVersion': '2.0.0', 'bankVersion': VERSION, 'runtimePolicy': 'v3',
            'sourceWorkbook': source.name, 'sourceSha256': hashlib.sha256(source.read_bytes()).hexdigest(),
            'reviewStatus': 'business_rules_pending_clinical_review',
            'sourceSheets': [s.title for s in workbook], 'questions': questions,
            'needs': [dict(key=key, label=label) for key, label in NEEDS],
            'principles': [{'number': principles.cell(r, 1).value, 'principle': principles.cell(r, 2).value,
                            'execution': principles.cell(r, 3).value, 'exceptions': principles.cell(r, 4).value,
                            'sourceReference': f"'{principles.title}'!B{r}:D{r}"} for r in range(3, 21)],
            'decisions': {'alcoholGradeColumn': 'J', 'smokingPriority': 'cumulative_exposure',
                          'fatigueNoneOverridesReverse': False, 'bodyImages': 'user_supplied_1_3_5_7',
                          'femaleRouting': 'workbook_age_conditions', 'dynamicSupplement': 'workbook_list'},
            'profileTemplate': [{'questionId': q['id'], 'sourceNumber': q['sourceNumber'],
                'label': q['sourceMetadata']['信息模块'], 'guidance': '', 'sourceReference': q['sourceReference'],
                'required': q['required']} for q in questions]}
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(data, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    return data


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--source', type=Path, default=ROOT / 'question-bank/source/nutrition-profile-v3.xlsx')
    parser.add_argument('--output', type=Path, default=ROOT / 'question-bank/active/questions.nutrition-profile-v3.json')
    args = parser.parse_args()
    result = compile_v3(args.source, args.output)
    print(f"Compiled {len(result['questions'])} V3 entries")
