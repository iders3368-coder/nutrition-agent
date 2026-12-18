"""Compile the V4 workbook and the confirmed execution overrides."""
from __future__ import annotations

import argparse
import hashlib
import json
import re
from pathlib import Path

from openpyxl import load_workbook

if __package__:
    from .import_v3_question_bank import ROOT, choice, field, hash_options, numbered_options, visible_label
else:
    from import_v3_question_bank import ROOT, choice, field, hash_options, numbered_options, visible_label

VERSION = 'nutrition-profile-v4'
EXCLUDED = {19, 28, 31, 37, 38, 39}
STAGES = {'基础信息': 'basic_info', '疾病用药': 'medical_history',
          '健康诉求': 'health_concerns', '生活习惯': 'lifestyle'}
NEED_KEYS = ('weight', 'energy', 'immunity', 'eyes', 'skin', 'hair_nails', 'muscle',
             'joints', 'stress', 'sleep', 'pms', 'menopause', 'activity', 'aging', 'memory')
BRANCHES = {10: 'eyes', 11: 'skin', 12: 'hair_nails', 13: 'stress', 15: 'pms',
            16: 'menopause', 20: 'sleep', 30: 'weight', 32: 'energy', 33: 'immunity',
            34: 'muscle', 35: 'joints', 36: 'memory'}
ALCOHOL_FREQUENCY = ['从不', '每月一次或以下', '每月二至四次', '每周两至三次', '每周四次或更多']
ALCOHOL_QUANTITY = ['0–2', '3–4', '5–6', '7–9', '10单位或以上']
ALCOHOL_HEAVY = ['从不', '每月少于一次', '每月一次', '每周一次', '几乎每天或每天']


def configure(q, raw, labels, needs):
    number = q['sourceNumber']
    none = choice('none', '以上均无', exclusive=True)
    if number == 1:
        q.update(answerType='single_choice', profileFields=['service_consent'],
                 options=[choice('agreed', '同意'), choice('declined', '不同意')])
    elif number == 2:
        q.update(answerType='number', profileFields=['age'], min=0, max=120, integer=True,
                 safety={'kind': 'minor', 'code': 'under_age', 'message': '本服务仅面向年满18周岁的成年人。'})
    elif number == 3:
        q.update(answerType='single_choice', profileFields=['sex'], options=[choice('male', '男'), choice('female', '女')])
    elif number == 4:
        q.update(answerType='compound', options=[], profileFields=[], selectionLayout='admission_screening',
                 inputs=[field('reproductive', '生育状态', options=[choice('trying', '备孕'), choice('pregnant', '怀孕'),
                         choice('lactating', '哺乳'), choice('partner_trying', '与伴侣备孕'), none], required=False,
                         profileField='v3_reproductive_status'),
                         field('special', '特殊健康状况', options=[choice('yes', labels[-3]), choice('no', '无')], profileField='v3_special_screening'),
                         field('acute', '近期急性症状', options=[choice('yes', labels[-2]), choice('no', '无')], profileField='v3_acute_screening')],
                 safety={'kind': 'v3_admission', 'message': '当前情况需要由医疗专业人员评估，本次服务暂停。'})
    elif number == 5:
        q.update(options=[], profileFields=['known_conditions'])
        for line in raw.splitlines():
            if line.startswith('##'):
                label = line.lstrip('#').strip()
                q['options'].append(choice(label, **({'group': 'blood_pressure'} if label in ('高血压', '低血压') else {})))
                q['optionGroups'][-1]['options'].append(label)
            elif line.startswith('#') and '▼' in line:
                q['optionGroups'].append({'id': f'g{len(q["optionGroups"])}', 'label': line.strip('# ▼'), 'options': []})
            elif line.startswith('#'):
                q['options'].append(none if '均无' in line else choice('other', '其他（请描述）', requiresDetail=True))
    elif number == 6:
        q.update(text='您目前正在服用哪些药物和膳食补充剂？', answerType='compound', profileFields=[],
                 hint='请在底部输入名称。两项都没有时，选择“以上均无”。', textOnlyFields=True,
                 shortcut=none, shortcutAnswer={'medications': '无', 'supplements': '无'}, inputs=[
                     field('medications', '当前药物', 'short_text', profileField='current_medications'),
                     field('supplements', '膳食补充剂', 'short_text', profileField='current_supplements')])
    elif number == 7:
        q['profileFields'] = ['food_allergies']
    elif number == 8:
        q.update(profileFields=[], options=[choice(n['key'], n['label']) for n in needs], allowEmptySelection=True, hint='也可在底部输入，比如“睡眠不太好，皮肤比较干”。')
    elif number == 9:
        q.update(answerType='compound', profileFields=[], hint='示例：165 厘米，55 公斤（或 110 斤）', inputs=[
            field('height', '身高（厘米）', 'number', min=80, max=250, profileField='height_cm'),
            field('weight', '体重（公斤）', 'number', min=20, max=350, profileField='weight_kg')])
    elif number == 10:
        # H defines the available answers. J/K do not introduce new options.
        q['options'] = [choice('screen', labels[0]), *map(choice, labels[1:-1]),
                        choice('none', labels[-1], exclusive=True)]
    elif number == 13:
        keys = ['失去控制', '很多困难却未能克服', '超出自己的应对能力', '经常感到紧张或压力很大', '事事不顺']
        q['options'] = [choice(key, label) for key, label in zip(keys, re.findall(r'^\s*[a-e]\.\s*(.+)', raw, re.M))] + [none]
    elif number == 14:
        q.update(answerType='single_choice', options=[choice(key, label) for key, label in zip(('regular', 'irregular', 'postmenopause'), labels)])
    elif number in (11, 15, 16, 30, 32, 33, 35):
        q['options'] = [choice('none', o['label'], exclusive=True)
                        if '均无' in o['label'] or '无以上情况' in o['label'] else o
                        for o in numbered_options(raw)]
        if number == 16:
            q['allowEmptySelection'] = True
        if number == 30:
            q.update(answerType='single_choice', profileFields=['fat_distribution'])
        if number == 32:
            next(o for o in q['options'] if o['value'] == '3')['exclusive'] = True
    elif number == 17:
        drinking = {'field': 'frequency', 'values': ALCOHOL_FREQUENCY[1:]}
        q.update(answerType='compound', options=[], profileFields=[], textOnlyFields=True,
                 autoSubmitShortcut=True, shortcut=choice('none', labels[0]), shortcutAnswer={'frequency': '从不'}, inputs=[
                     field('frequency', '饮酒频率', options=list(map(choice, ALCOHOL_FREQUENCY))),
                     field('quantity', '通常一次饮酒单位数', options=list(map(choice, ALCOHOL_QUANTITY)), requiredWhen=drinking),
                     field('binge', '大量饮酒频率', options=list(map(choice, ALCOHOL_HEAVY)), requiredWhen=drinking)])
    elif number == 18:
        smoking = {'field': 'state', 'values': ['目前吸烟']}
        q.update(answerType='compound', options=[], profileFields=[], textOnlyFields=True,
                 hint='如吸烟，请说明每天大约几支、共吸了几年。如接触二手烟，请说明接触年限。',
                 autoSubmitShortcut=True, shortcut=choice('none', labels[0]), shortcutAnswer={'state': '从不吸烟'},
                 additionalShortcuts=[choice('passive', labels[1], answer={'state': '仅二手烟'})], inputs=[
                     field('state', '吸烟状态', options=list(map(choice, ('从不吸烟', '目前吸烟', '仅二手烟')))),
                     field('years', '累计烟龄（年）', 'number', min=0, max=110, requiredWhen=smoking),
                     field('cigarettesPerDay', '平均每天支数', 'number', min=0.1, max=200, requiredWhen=smoking),
                     field('passiveYears', '二手烟暴露年限', 'number', min=0, max=120, required=False)])
    elif number == 20:
        sleep_labels = re.findall(r'^\s*[a-fi]\.\s*(.+)', raw, re.M)
        q['options'] = [choice(label.split('，如', 1)[0], label) for label in sleep_labels[:-1]] + [
            choice('none', sleep_labels[-1], exclusive=True)]
    elif number == 21:
        # Keep only the supplement choices in the formal question that still have a V4 route.
        keys = {'眼部': 'eyes', '皮肤': 'skin', '头发与指甲': 'hair_nails', '情绪与压力': 'stress',
                '睡眠': 'sleep', '月经/经前症状': 'pms', '围绝经期症状': 'menopause', '运动': 'activity'}
        names = [re.split('[（(]', label, maxsplit=1)[0] for label in labels]
        q.update(options=[choice(keys[name], name) for name in names if name in keys],
                 allowEmptySelection=True, hint='可补充尚未明确的诉求。')
    elif number == 22:
        types, frequencies = labels[:-3], labels[-3:]
        q.update(answerType='compound', options=[], profileFields=[], inputs=[
            field('types', '运动类型', 'multi_choice', [choice(types[0], exclusive=True), *list(map(choice, types[1:]))]),
            field('frequency', '每周运动频率', options=list(map(choice, frequencies)), required=False,
                  hiddenWhen={'field': 'types', 'values': [types[0]]})])
    elif number == 23:
        q.update(answerType='short_text', options=[], profileFields=['diet_description'], hint=raw.splitlines()[1].strip('（）').replace('小字示例：', '示例：'))
    elif number == 24:
        q.update(answerType='compound', options=[], profileFields=[], inputs=[
            field(key, label, options=list(map(choice, labels[:3])), profileField=key)
            for key, label in [('dairy_frequency', '乳制品'), ('nuts_frequency', '坚果与种子'), ('fish_frequency', '深海鱼')]])
    elif number == 25:
        for option in q['options']:
            if option['value'].startswith(('压力进食', '压力禁食')):
                option['group'] = 'stress_eating'
        q['allowEmptySelection'] = True
    elif number == 26:
        q['answerType'] = 'single_choice'
    elif number == 34:
        q.update(answerType='number', min=0, max=10, integer=True,
                 options=[choice(line.split('分', 1)[0], line) for line in raw.splitlines()
                          if re.match(r'^\d+分', line)],
                 hint='0 分表示恢复很差，5 分表示恢复一般，10 分表示恢复很好。')
    elif number == 36:
        q['options'] = [choice('1', labels[0]), choice('2', labels[1]), choice('none', labels[2], exclusive=True)]
    for opt in q['options'] + [option for f in q['inputs'] for option in f['options']]:
        opt['label'] = visible_label(opt['label'])
        if re.search(r'请(?:描述|说明)', opt['label']):
            opt['requiresDetail'] = True
    for item in q['inputs']:
        item.setdefault('profileField', f'v3_q{number}_{item["key"]}')


def compile_v4(source, output):
    workbook = load_workbook(source)
    sheet = next(s for s in workbook if s.title.strip() == 'AI营养师问题库 V4')
    rows = {r[0]: (index, r) for index, r in enumerate(sheet.values, 1) if type(r[0]) is int and r[0] not in EXCLUDED}
    if rows.keys() != set(range(1, 40)) - EXCLUDED:
        raise ValueError('V4 source has unexpected question numbers')
    needs = [dict(key=key, label=re.split('[（(]仅', label)[0])
             for key, label in zip(NEED_KEYS, hash_options(rows[8][1][7]), strict=True)]
    questions = []
    for number, (row, cells) in rows.items():
        _, category, priority, module, _, _, _, raw, *_ = cells
        labels = hash_options(raw)
        q = dict(id=f'FQ-{number:03d}', sourceNumber=number,
                 sequence={9: 45, 7: 44, 5: 50, 6: 60, 21: 81}.get(number, number * 10),
                 stage='consent' if number == 1 else STAGES[category],
                 required=number == 24 or (number not in (26, 27, 29) and priority != '选填'), enabled=True,
                 text=raw.splitlines()[0], answerType='multi_choice', options=[
                     choice(label, exclusive=True) if re.search('均无|无以上情况', label) else choice(label) for label in labels],
                 inputs=[], optionGroups=[], profileFields=[f'v3_q{number}'], domain=BRANCHES.get(number, 'baseline'),
                 showIf=[], dependsOn=[], answerVariants=[], reuseRules=[], safety={}, needKey=BRANCHES.get(number),
                 sourceReference=f"'{sheet.title}'!H{row}", sourceMetadata={'信息模块': module, '问题分类': category, '优先级': priority},
                 scoringSource=[f"'{sheet.title}'!J{row}", f"'{sheet.title}'!K{row}"])
        configure(q, raw, labels, needs)
        questions.append(q)
    questions.sort(key=lambda q: q['sequence'])
    data = dict(schemaVersion='2.0.0', bankVersion=VERSION, runtimePolicy='v4', sourceWorkbook=source.name,
                sourceSha256=hashlib.sha256(source.read_bytes()).hexdigest(), needs=needs, questions=questions,
                reviewStatus='business_rules_pending_clinical_review', principles=[], profileTemplate=[
                    dict(questionId=q['id'], sourceNumber=q['sourceNumber'], label=q['sourceMetadata']['信息模块'],
                         guidance='', sourceReference=q['sourceReference'], required=q['required']) for q in questions])
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(data, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    return data


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--source', type=Path, default=ROOT / 'question-bank/source/nutrition-profile-v4.xlsx')
    parser.add_argument('--output', type=Path, default=ROOT / 'question-bank/active/questions.nutrition-profile-v4.json')
    args = parser.parse_args()
    print(f"Compiled {len(compile_v4(args.source, args.output)['questions'])} V4 entries")
