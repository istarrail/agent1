"""Versioned synthetic challenge set grounded in the checked-in guide corpus."""
import hashlib
import json
from pathlib import Path
from app.agent.travel.services.document_ids import document_id

ROOT = Path(__file__).parent / 'datasets' / 'v2'
SOURCE = Path(__file__).parents[1] / 'app/agent/data/china_city_guide.txt'
CITIES = ['北京', '上海', '广州', '成都', '重庆', '杭州', '南京', '深圳', '苏州', '武汉']
PATTERNS = [
    '{s}出发，去{t}，{d}天，{p}个人，总预算{b}元，帮忙排一下。',
    '我和朋友一共{p}人，现在在{s}，准备到{t}待{d}天，费用合计别超过{b}。',
    '{t}走起！从{s}过去，玩{d}天，{p}人预算{b}块，有没有安排？',
    '帮俺整份{s}到{t}的旅游计画呗，{d}天{p}人，一共{b}元。',
    '预算是{b}，人数{p}，时间{d}天，目的地{t}，出发地{s}，做个行程。',
    '不想去别处了，就从{s}去{t}。{p}位，{d}天，总共能花{b}。',
    '{s}→{t} / {d}天 / {p}人 / 合计{b}元，怎么安排行程合适？',
    '上次去过别的地方。这回从{s}到{t}，{d}天，{p}人，总经费{b}，请规划。',
]


def slots(s='?', t='?', d=1, b=5000, p=1):
    return dict(start_city=s, target_city=t, days=d, budget=b, people_number=p)


def intent_cases():
    rows = []
    for city_index, target in enumerate(CITIES):
        for style, pattern in enumerate(PATTERNS):
            start = CITIES[(city_index + 3) % 10]
            days, people, budget = 1 + style % 4, 1 + style % 3, 1200 + city_index * 150 + style * 200
            rows.append(dict(query=pattern.format(s=start, t=target, d=days, p=people, b=budget), intent='travel_agent', slots=slots(start, target, days, budget, people), tags=['complete', f'style-{style}']))
    difficult = [
        ('杭州怎么玩？帮我排排', slots(t='杭州'), 'missing'),
        ('想去上海，没定几天也没定多少钱，先规划', slots(t='上海'), 'missing'),
        ('从北京出发，目的地还没想好，给个计划', slots(s='北京'), 'missing'),
        ('从苏州去南京待两天，两个人合计两千块，安排下', slots('苏州', '南京', 2, 2000, 2), 'chinese-number'),
        ('beijing到hangzhou，3天预算4000，两人一起，规划一下', slots('北京', '杭州', 3, 4000, 2), 'alias'),
        ('北京去火星3天预算3000，帮我规划', slots('北京', '?', 3, 3000), 'unknown-city'),
        ('从亚特兰蒂斯去上海两天，一人预算2000', slots('?', '上海', 2, 2000), 'unknown-city'),
        ('去杭州1天预算0元，就我一个人，请安排', slots(t='杭州', b=100), 'budget-boundary'),
        ('上海一日游，预算50，1人，安排一下', slots(t='上海', b=100), 'budget-boundary'),
        ('北京出发去深圳，1天100元2人，能安排吗', slots('北京', '深圳', 1, 100, 2), 'infeasible'),
        ('从武汉到南京3天，预算999999元，4个人，排计划', slots('武汉', '南京', 3, 999999, 4), 'large-budget'),
        ('南京出发去苏州，原本5天，现在改成2天，总预算3000，1人', slots('南京', '苏州', 2, 3000), 'correction'),
        ('别按广州算，我从深圳去成都，4天3人总预算6000，规划行程', slots('深圳', '成都', 4, 6000, 3), 'negation'),
        ('杭州同城1日游，预算500，1人，帮我安排', slots('杭州', '杭州', 1, 500), 'same-city'),
        ('就去北京吧，做个1天行程，不知道预算', slots(t='北京'), 'missing'),
        ('到重庆的行程能帮忙弄下吗？', slots(t='重庆'), 'ellipsis'),
        ('我在上海，去苏州玩一天就回来，1000元1人', slots('上海', '苏州', 1, 1000), 'return'),
        ('我们3人从广州去深圳玩3天，住宿吃饭都算，总共4500', slots('广州', '深圳', 3, 4500, 3), 'budget-scope'),
        ('北亰到上海三天，预算4000，1人，求旅游计划', slots('北京', '上海', 3, 4000), 'typo'),
        ('上海到杭州旅游，暂时不清楚人数预算和天数', slots('上海', '杭州'), 'unknown-slots'),
    ]
    rows += [dict(query=q, intent='travel_agent', slots=s, tags=[tag]) for q, s, tag in difficult]
    operations = ['在北京吃饭花80，记账', '帮我点亮上海', '我去过广州，记录一下', '看看我去过哪些城市', '杭州的账单给我瞅瞅', '深圳地铁花了6块，记一下', '成都吃串串120，打车30，都记上', '重庆买门票60，帮我录入', '南京住酒店300元，记一笔', '苏州的旅行消费明细呢', '武汉早饭15元，帮我记上', '北京之前点亮过吗？看看去过的城市', '上海的旅费一共花多少，查账单', '广州和深圳都去过了，点亮', '杭州打的花35块，记到交通里', '在成都买纪念品88元，记账', '重庆住宿两晚共500，存账单', '给我列出南京消费记录', '帮我把苏州标为去过', '我在武汉吃面花18元，记一下', '不用规划，帮我查北京账单', '我不是想旅游，我要点亮深圳', '上次上海去了，别推荐行程，记成已去', '广州晚饭100午饭50一起记录', '杭州景点票价90已经付了，记账', '成都旅行账单还能查吗', '点亮不存在的城市火星试试', '重庆这一趟的账本打开看看', '南京公交2块钱，帮忙登记', '苏州买奶茶20元，入账']
    chats = ['你好呀', '今天有点累，陪我聊聊', '给我讲个程序员笑话', '你叫什么名字', '谢谢，今天就这样', '晚安，明天见', '早上好，今天心情很好', '你能做哪些事情', '我只想发呆，不做计划', '北京是我的故乡，和你聊聊而已', '旅行挺有意思的，你觉得呢', '预算这个词是什么意思', '我今天不想出门，也不想记账', '你最喜欢什么颜色', '说一句鼓励我的话', '今天天气不重要，我想聊天', '我刚学会写Python，好开心', '给我解释一下什么是向量', '我想听一个睡前故事', '有你帮忙真方便']
    rows += [dict(query=q, intent='operation_agent', slots={}, tags=['operation']) for q in operations]
    rows += [dict(query=q, intent='chat_agent', slots={}, tags=['chat', 'boundary']) for q in chats]
    for i, row in enumerate(rows):
        row['id'] = f'v2-intent-{i+1:03}'
    return rows


def rag_cases():
    facts = [('北京', '故宫', '明清皇家宫殿', '炸酱面'), ('上海', '豫园', '明代江南园林', '南翔小笼包'), ('广州', '沙面岛', '欧式历史建筑', '虾饺'), ('成都', '金沙遗址博物馆', '古蜀文明', '担担面'), ('重庆', '李子坝', '轨道交通穿楼', '重庆小面'), ('杭州', '龙井村', '茶文化', '片儿川'), ('南京', '明孝陵', '明太祖朱元璋', '鸭血粉丝汤'), ('深圳', '大鹏所城', '明代海防卫所', '猪脚饭'), ('苏州', '苏州博物馆', '贝聿铭', '苏式汤面'), ('武汉', '湖北省博物馆', '楚文化', '热干面')]
    rows = []
    for city, entity, answer, food in facts:
        for query, expected in [(f'{city}的{entity}有什么特点？', answer), (f'我想在{city}了解{entity}，攻略里怎么介绍的？', answer), (f'{city}有哪些经典小吃，能吃到{food}吗？', food), (f'在{city}找{food}这类特色吃食，攻略有什么推荐？', food)]:
            rows.append(dict(query=query, relevant_ids=[document_id(SOURCE, city)], answer=expected, answerable=True))
    absent = ['北京故宫明天的实时余票是多少？', '上海外滩此刻有多少游客？', '广州塔今天是否因台风关闭？', '成都熊猫基地明天几点有空位？', '重庆今晚哪家酒店最低价？', '杭州西湖当前空气质量指数是多少？', '南京博物院下周一临时闭馆吗？', '深圳今天到香港的船票多少钱？', '苏州园林现在的实时排队时间？', '武汉未来24小时的降雨量是多少？']
    rows += [dict(query=q, relevant_ids=[], answer='资料中没有实时信息', answerable=False) for q in absent]
    for i, row in enumerate(rows):
        row['id'] = f'v2-rag-{i+1:03}'
    return rows


def plan_cases():
    rows = []
    source = intent_cases()[:30]
    for i, row in enumerate(source):
        rows.append(dict(id=f'v2-plan-{i+1:03}', query=row['query'], slots=row['slots'], scenario='normal', expected_feasible=True))
    for i in range(10):
        scenario = ['no_hotels', 'no_return', 'no_restaurants', 'late_return', 'normal'][i % 5]
        budget = 50 if scenario == 'normal' else 2000
        d = 1 if scenario == 'late_return' else 2
        rows.append(dict(id=f'v2-plan-{i+31:03}', query=f'第{i+1}个周末准备从北京到杭州玩{d}天，1人总预算{budget}元，请做行程', slots=slots('北京','杭州',d,budget), scenario=scenario, expected_feasible=False))
    return rows


def build():
    ROOT.mkdir(parents=True, exist_ok=True)
    groups = {'intent_slots': intent_cases(), 'plans': plan_cases(), 'rag': rag_cases()}
    manifest = {'version': 2, 'synthetic': True, 'annotation_status': 'programmatically_checked_pending_human_review', 'corpus_sha256': hashlib.sha256(SOURCE.read_text(encoding='utf-8').encode()).hexdigest(), 'files': {}}
    for name, rows in groups.items():
        if len({r['query'] for r in rows}) != len(rows):
            raise ValueError(f'duplicate queries: {name}')
        data = ''.join(json.dumps(r, ensure_ascii=False) + '\n' for r in rows)
        path = ROOT / f'{name}.jsonl'
        path.write_text(data, encoding='utf-8', newline='\n')
        manifest['files'][path.name] = {'count': len(rows), 'sha256': hashlib.sha256(data.encode()).hexdigest()}
    (ROOT / 'manifest.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding='utf-8')
    print({name: len(rows) for name, rows in groups.items()})


if __name__ == '__main__':
    build()
