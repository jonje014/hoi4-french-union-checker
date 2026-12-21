# -*- coding: utf-8 -*-
"""호이4 '프랑스 연합' 중점 결과 확인 도구 (세이브 파일만 읽음, 게임을 켜지 않음).

세이브의 game_unique_seed 와 중점 이름만으로 국민투표 5개의 난수가 정해진다.
계산식은 hoi4.exe 1.20.2 의 중점 완료 -> country_event -> random_list 처리와 같다.

사용법: union_check.py [--cli] [--save 파일] [--war-support 0~100] [--disjointed] [--algeria]
                      [--release 바스크 브르타뉴 옥시타니아]
"""
import argparse
import ctypes
import glob
import itertools
import os
import re
import struct
import sys

# 이름, 찬성 가중치, 반대 가중치 (events/LaR_France.txt 의 lar_france_french_union.1 순서)
REGIONS = [
    ('북아프리카 (알제리·모로코·튀니지)', 25, 75),
    ('서아프리카', 45, 55),
    ('중앙아프리카', 45, 55),
    ('시리아·레바논', 15, 85),
    ('인도차이나 (베트남·라오스·캄보디아)', 5, 95),
]
FOCUS = 'FRA_french_union'
# 항복 계산용 점수 = 승점 x 10 + 프로빈스 수 (바닐라 history/states, 핵심주만 센다)
MAINLAND, CORSICA = 3020, 13
POINTS = (545, 203, 119, 218, 554)      # REGIONS 순서. 시리아는 튀르키예로 넘어가기 쉬운 알렉산드레타 제외
ALGERIA = 193       # 블룸-비올레트 법안 중점이 주는 핵심주. 북아프리카가 찬성이면 이미 포함
# 괴뢰로 풀면 프랑스 핵심주에서 빠지는 본토 점수 (history/states 에서 NAV, BRI, OCC 핵심주이면서 프랑스 땅)
PUPPETS = {'바스크': 33, '브르타뉴': 270, '옥시타니아': 717}
RELEASES = [c for n in range(len(PUPPETS) + 1) for c in itertools.combinations(PUPPETS, n)]
# 항복 한계치(%). 전쟁 지지도 50% 미만이면 0%에서 -30이 되도록 비례해서 깎인다
LIMIT, DISJOINTED, LOW_SUPPORT, MIN_LIMIT = 80, 50, 30, 20
PROMISE = 0.25      # '독립 약속'을 한 지역의 찬성 가중치 배율
M = 0xFFFFFFFF

# 식민지를 괴뢰로 풀었을 때 (REGIONS 순서). 나라: 이름, 해안 여부, 주별 시작 슬롯, 시작 공장 (1936년, 0칸인 주는 뺌)
COLONIES = [
    [('알제리', True, (4, 4), 0), ('튀니지', True, (4, 1), 1), ('모로코', True, (2,), 1)],
    [('세네갈', True, (1,), 0), ('모리타니', True, (1,), 0), ('말리', False, (2, 1), 0), ('기니', True, (1,), 0),
     ('코트디부아르', True, (1,), 0), ('오트볼타', False, (1,), 0), ('베냉', True, (1,), 0), ('토고', True, (1,), 0),
     ('니제르', False, (2,), 0)],
    [('가봉', True, (1,), 0), ('콩고', True, (1,), 0), ('카메룬', True, (2,), 1), ('중앙아프리카 공화국', False, (1,), 0),
     ('차드', False, (1,), 0)],
    [('시리아', True, (2, 4), 0), ('레바논', True, (4,), 1)],
    [('베트남', True, (4, 4, 4, 4), 2), ('캄보디아', True, (4, 4), 1), ('라오스', False, (1, 1, 1), 0)],
]
COAST, INLAND = 10, 7           # 일반 중점 계통도가 주는 공장. 같은 수의 슬롯도 함께 준다
INVEST = (4, 2, 0, 2, 2)        # 프랑스의 투자 중점 + 식민지 산업 (속국에도 적용)
OWNED = (6, 4, 0, 0, 4)         # 군수공장 + 식민지 조선소 개발 (프랑스가 직접 가진 땅만)
FRENCH = ('안 찍음', '투자 + 식민지 산업', '군수공장·조선소까지 (풀기 전에 완료)')
FREED = ('모로코', '오트볼타', '차드', '레바논', '라오스')     # 투표를 건너뛰려고 독립시킬 때 손해가 가장 적은 나라
SYRIA = 3                       # 처음부터 속국이고, 반대가 나오면 실제로 독립하는 유일한 지역 (나머지는 이벤트 오류로 괴뢰로 남는다)


class CheckError(Exception):
    pass


# ---------------------------------------------------------------- 게임 난수
def _mix(x, a, b, c):
    x = x * a & M
    x ^= x >> 8
    x = (x + b) & M
    x ^= x << 8 & M
    x = x * c & M
    return x ^ x >> 8


class Rng:
    def __init__(self, seed):
        self.count = _mix(seed, 0x205AD647, -0x4B0C3CEB, 0x387A9F3A)
        self.key = _mix(seed, 0x7EB8DA44, 0x10D8365E, 0x6D22F31B)

    def next(self):
        x = (self.key - self.count * 0x4AD685B3) & M
        self.count = (self.count + 1) & M
        x ^= x >> 8
        x = (x + 0x68E31DA4) & M
        x ^= x << 8 & M
        x = x * 0x1B56C4E9 & M
        x ^= x >> 8
        x = x * 0x92D68CA2 & M
        return (x ^ x >> 8) & 0x7FFFFFFF


def fnv1a(s):
    v = 0x811C9DC5
    for c in s.encode():
        v = (v ^ c) * 0x1000193 & M
    return v


def predict(seed, controlled=(True,) * 5):
    """지역별 (찬성 여부, 독립을 약속했을 때 찬성 여부). 통제하지 못한 지역은 None."""
    focus = Rng((seed + fnv1a(FOCUS)) & M)
    event = Rng(focus.next())
    out = []
    for (_, yes, no), ok in zip(REGIONS, controlled):
        if not ok:              # 투표가 열리지 않으면 난수도 쓰지 않는다
            out.append(None)
            continue
        roll = event.next() % 100000
        event.next()            # 찬성/반대 이벤트를 띄울 때 하나 더 쓴다
        votes = []
        for w in (yes * 100000, int(yes * PROMISE * 100000)):
            votes.append(roll * (w + no * 100000) // 100000 <= w)
        out.append(tuple(votes))
    return out


# ---------------------------------------------------------------- 세이브
def save_folder():
    buf = ctypes.create_unicode_buffer(260)
    ctypes.windll.shell32.SHGetFolderPathW(None, 5, None, 0, buf)
    return os.path.join(buf.value, 'Paradox Interactive', 'Hearts of Iron IV', 'save games')


def latest_save():
    saves = glob.glob(os.path.join(glob.escape(save_folder()), '*.hoi4'))
    if not saves:
        raise CheckError('세이브가 없습니다.')
    return max(saves, key=os.path.getmtime)


def read_save(path):
    """(게임 고유 시드, 모드 이름 목록)"""
    with open(path, 'rb') as f:
        h = f.read(1 << 20)
    if not h.startswith(b'HOI4bin'):        # 텍스트 세이브
        m = re.search(rb'\bgame_unique_seed=(-?\d+)', h)
        if not m:
            raise CheckError('세이브에서 시드를 찾지 못했습니다.')
        mods = re.search(rb'\bmods=\{(.*?)\}', h, re.S)
        names = re.findall(rb'"([^"]*)"', mods.group(1)) if mods else []
        return int(m.group(1)) & M, [x.decode('utf-8', 'replace') for x in names]
    m = re.search(rb'\xa9\x35\x01\x00[\x0c\x14]\x00(.{4})', h, re.S)
    if not m:
        raise CheckError('세이브에서 시드를 찾지 못했습니다. (저장이 아직 안 끝났거나 게임 버전이 바뀜)')
    names, i = [], h.find(b'\x69\x37\x01\x00\x03\x00')
    if i >= 0:
        i += 6
        while h[i:i + 2] == b'\x0f\x00':
            n = struct.unpack_from('<H', h, i + 2)[0]
            names.append(h[i + 4:i + 4 + n].decode('utf-8', 'replace'))
            i += 4 + n
    return struct.unpack('<I', m.group(1))[0], names


def mainland_lost(accepted, algeria=False, released=()):
    """코르시카를 뺀 유럽 본토를 모두 잃었을 때 잃은 점수 비율(%)."""
    lost = MAINLAND - sum(PUPPETS[p] for p in released)     # 괴뢰 땅은 프랑스 점수가 아니다
    kept = CORSICA + sum(p for p, a in zip(POINTS, accepted) if a)
    if algeria and not accepted[0]:
        kept += ALGERIA
    return 100 * lost / (lost + kept)


def surrender_limit(support, disjointed=False):
    """이 비율(%) 이상 잃으면 항복."""
    limit = LIMIT - (DISJOINTED if disjointed else 0) - LOW_SUPPORT * max(0, 50 - support) / 50
    return max(MIN_LIMIT, limit)


def needed_support(lost, disjointed=False):
    """버티는 데 필요한 최소 전쟁 지지도(%). 100이어도 못 버티면 None."""
    return next((w / 10 for w in range(1001) if lost < surrender_limit(w / 10, disjointed)), None)


def verdict(lost, support=50, disjointed=False):
    """(판정 문구, 버티는지, 덧붙일 설명)"""
    limit = surrender_limit(support, disjointed)
    ok = lost < limit
    text = '본토를 다 잃%s (%.1f%% 상실, 한계 %.1f%%)' % ('어도 버팀' if ok else '으면 항복', lost, limit)
    need = needed_support(lost, disjointed)
    if need is None:
        hint = '이 조건에서는 전쟁 지지도가 높아도 버티지 못합니다.'
    elif need == 0:
        hint = '전쟁 지지도와 상관없이 버팁니다.'
    else:
        hint = '버티려면 전쟁 지지도가 %.1f%% 이상이어야 합니다.' % need
    return text, ok, hint


def colony(nation, tech=0):
    """(시작 공장, 중점 후 공장, 빈 슬롯). tech 는 집중/분산된 산업 단계 0~5."""
    _, coast, slots, built = nation
    # 기술 보너스는 주마다 시작 슬롯에만 붙고 소수점은 버린다
    return built, built + (COAST if coast else INLAND), sum(n * (5 + tech) // 5 for n in slots) - built


def french_factories(i, level):
    return (INVEST[i] if level >= 1 else 0) + (OWNED[i] if level >= 2 else 0)


def region(i, tech=0, level=0, skipped=False):
    """지역 합계. 투표를 건너뛴 지역은 독립시킨 나라를 뺀다."""
    rows = [colony(n, tech) for n in COLONIES[i] if not (skipped and n[0] == FREED[i])]
    start, after, free = map(sum, zip(*rows))
    return start, after + french_factories(i, level), free


def best_plans(seed, controlled, algeria=False, released=(), tech=0, level=0):
    """북·서·중앙아프리카 투표를 건너뛰는 8가지를 모두 비교한다.

    (항복에 가장 유리한 조합, 프랑스로 돌아오는 공장이 가장 많은 조합), 각각 (통제, 찬성, 손실%, 공장)"""
    plans = []
    for first in itertools.product((True, False), repeat=3):
        ctrl = first + tuple(controlled[3:])
        yes = [bool(v and v[0]) for v in predict(seed, ctrl)]
        lost = mainland_lost(yes, algeria, released)
        fac = sum(region(i, tech, level)[1] for i, y in enumerate(yes) if y)
        plans.append((ctrl, yes, lost, fac))
    # 같은 값이면 덜 건너뛰는 쪽
    return (min(plans, key=lambda p: (p[2], -p[3], -sum(p[0]))),
            max(plans, key=lambda p: (p[3], -p[2], sum(p[0]))))


def release_table(yes, algeria=False, support=50, disjointed=False):
    """본토 괴뢰를 푸는 8가지: (괴뢰, 손실%, 필요한 전쟁 지지도, 지금 버티는지). 땅을 적게 내주는 순서.

    가장 유리한 투표 조합은 본토 괴뢰와 상관없이 같으므로 (지키는 점수가 클수록 유리) 따로 비교해도 된다."""
    rows = []
    for rel in sorted(RELEASES, key=lambda c: sum(PUPPETS[p] for p in c)):
        lost = mainland_lost(yes, algeria, rel)
        rows.append((rel, lost, needed_support(lost, disjointed), lost < surrender_limit(support, disjointed)))
    return rows


def need_text(need):
    return '불가능' if need is None else '상관없음' if need == 0 else '%.1f%% 이상' % need


def plan_text(plan):
    ctrl, yes, lost, fac = plan
    short = [r[0].split(' (')[0] for r in REGIONS]
    skip = ['%s(%s 독립)' % (short[i], FREED[i]) for i in range(3) if not ctrl[i]]
    return '%s\n찬성: %s / 회수 공장 %d개' % (
        '투표 건너뛰기: ' + ', '.join(skip) if skip else '전부 투표',
        ', '.join(n for n, y in zip(short, yes) if y) or '없음', fac)


def advice(i, vote):
    """(할 일, 공장이 누구 것이 되는지: 'fra' / 'puppet' / None)"""
    if vote is None:
        return '%s만 독립, 나머지는 괴뢰' % FREED[i], 'puppet'
    if vote[0]:
        return '투표 전에 괴뢰 → 찬성 때 회수', 'fra'
    if i == SYRIA:
        return '투표 때 독립해서 잃음', None
    return '언제든 괴뢰 (반대해도 유지됨)', 'puppet'


def describe(vote):
    if vote is None:
        return '투표 없음', None
    if not vote[0]:
        return '반대', False
    return ('찬성 → 핵심주 편입' if vote[1] else '찬성 → 핵심주 편입 (독립 약속하면 반대)'), True


# ---------------------------------------------------------------- 화면
def gui(fixed):
    import tkinter as tk
    from tkinter import ttk
    root = tk.Tk()
    root.title('프랑스 연합 결과 확인')
    root.resizable(False, False)
    font = ('맑은 고딕', 11)
    small = ('맑은 고딕', 9)
    style = ttk.Style(root)
    style.configure('TNotebook.Tab', font=font, padding=(12, 4))
    style.configure('Treeview', font=font, rowheight=26)
    style.configure('Treeview.Heading', font=small)
    book = ttk.Notebook(root)
    book.pack(fill='both', expand=True)
    box = tk.Frame(book, padx=24, pady=18)
    book.add(box, text='투표·항복')
    fac = tk.Frame(book, padx=24, pady=18)
    book.add(fac, text='괴뢰 공장·최적 조합')
    name = tk.Label(box, font=font, fg='#555555')
    name.grid(row=0, column=0, columnspan=2, sticky='w', pady=(0, 10))
    cells, checks = [], []
    state = {'key': None, 'seed': None, 'pick': None}

    def war_support():
        """입력한 전쟁 지지도. 잘못 적었으면 None."""
        try:
            ws = float(support.get().strip().rstrip('%'))
        except ValueError:
            return None
        return ws if 0 <= ws <= 100 else None

    def draw():
        if state['seed'] is None:
            votes = [('-', None)] * 5
            fall.config(text='-', fg='#777777')
            hint.config(text='')
        else:
            votes = [describe(v) for v in predict(state['seed'], [c.get() for c in checks])]
            ws = war_support()
            if ws is None:
                fall.config(text='전쟁 지지도를 0~100 사이로 적어 주세요.', fg='#777777')
                hint.config(text='')
            else:
                lost = mainland_lost([v for _, v in votes], algeria.get(),
                                     [p for p, var in puppets.items() if var.get()])
                text, ok, more = verdict(lost, ws, disjointed.get())
                fall.config(text=text, fg='#147a2e' if ok else '#b3261e')
                hint.config(text=more)
        draw_factories()
        for cell, (text, v) in zip(cells, votes):
            cell.config(text=text, fg={True: '#147a2e', False: '#b3261e', None: '#777777'}[v])

    def draw_factories():
        level, stage = french.current(), int(tech.get())
        ctrl = [c.get() for c in checks]
        votes = predict(state['seed'], ctrl) if state['seed'] is not None else None
        total = {'fra': [0, 0], 'puppet': [0, 0], None: [0, 0]}
        for i in range(5):
            start, after, free = region(i, stage, level, not ctrl[i])
            todo, owner = advice(i, votes[i]) if votes else ('-', None)
            total[owner][0] += after
            total[owner][1] += free
            tree.item('r%d' % i, values=(todo, start, after, free, after + free))
            for n in COLONIES[i]:
                if not ctrl[i] and n[0] == FREED[i]:
                    tree.item('%d%s' % (i, n[0]), values=('독립', '-', '-', '-', '-'))
                else:
                    a, b, c = colony(n, stage)
                    tree.item('%d%s' % (i, n[0]), values=('', a, b, c, b + c))
            extra = french_factories(i, level)
            tree.item('f%d' % i, values=('', '', '+%d' % extra, '', ''))
        if not votes:
            summary.config(text='-')
            hold.delete(*hold.get_children())
            for label, button in plan_rows:
                label.config(text='-')
                button.config(state='disabled')
            return
        summary.config(text='프랑스로 돌아오는 공장 %d개 (빈 슬롯 %d)  /  괴뢰국에 남는 공장 %d개 (빈 슬롯 %d)' % (
            *total['fra'], *total['puppet']))
        released = tuple(p for p, var in puppets.items() if var.get())
        plans = best_plans(state['seed'], ctrl, algeria.get(), released, stage, level)
        ws = war_support()
        rows = release_table(plans[0][1], algeria.get(), 50 if ws is None else ws, disjointed.get())
        hold.delete(*hold.get_children())
        for k, (rel, lost, need, ok) in enumerate(rows):
            hold.insert('', 'end', str(k), tags='ok' if ok else 'bad', values=(
                ', '.join(rel) or '안 풂', '%.1f%%' % lost, need_text(need),
                '-' if ws is None else '버팀' if ok else '항복'))
        # 고른 줄이 없으면 버티는 것 중 땅을 가장 적게 내주는 줄, 그것도 없으면 전부 푸는 줄
        pick = state['pick']
        if pick is None:
            pick = next((k for k, row in enumerate(rows) if row[3]), len(rows) - 1)
        hold.selection_set(str(pick))
        for (label, button), plan, rel in zip(plan_rows, plans, (rows[pick][0], released)):
            label.config(text=plan_text(plan))
            same = list(plan[0]) == ctrl and rel == released
            button.config(state='disabled' if same else 'normal', text='적용됨' if same else '적용',
                          command=lambda c=plan[0], r=rel: apply_plan(c, r))

    def pick_row(event):
        row = hold.identify_row(event.y)
        if row:
            state['pick'] = int(row)
            draw()

    def apply_plan(ctrl, released):
        for var, value in zip(checks, ctrl):
            var.set(value)
        for p, var in puppets.items():
            var.set(p in released)
        draw()

    for i, r in enumerate(REGIONS, 1):
        var = tk.BooleanVar(value=True)
        checks.append(var)
        tk.Checkbutton(box, text=r[0], font=font, variable=var, command=draw).grid(row=i, column=0, sticky='w')
        cell = tk.Label(box, text='-', font=font + ('bold',), width=38, anchor='w')
        cell.grid(row=i, column=1, sticky='w', padx=(20, 0))
        cells.append(cell)
    tk.Label(box, text='항복 계산', font=font + ('bold',)).grid(row=6, column=0, sticky='w', pady=(16, 2))
    algeria = tk.BooleanVar(value=False)
    tk.Checkbutton(box, text='블룸-비올레트 법안 중점 완료 (알제리 핵심주)', font=font, variable=algeria,
                   command=draw).grid(row=7, column=0, columnspan=2, sticky='w')
    disjointed = tk.BooleanVar(value=False)
    tk.Checkbutton(box, text='분열된 정부 있음', font=font, variable=disjointed,
                   command=draw).grid(row=8, column=0, columnspan=2, sticky='w')
    row = tk.Frame(box)
    row.grid(row=9, column=0, columnspan=2, sticky='w')
    tk.Label(row, text='괴뢰로 해방:', font=font).pack(side='left', padx=(4, 6))
    puppets = {}
    for p in PUPPETS:
        puppets[p] = tk.BooleanVar(value=False)
        tk.Checkbutton(row, text=p, font=font, variable=puppets[p], command=draw).pack(side='left', padx=(0, 8))
    row = tk.Frame(box)
    row.grid(row=10, column=0, columnspan=2, sticky='w', pady=(4, 0))
    tk.Label(row, text='전쟁 지지도(%):', font=font).pack(side='left', padx=(4, 6))
    support = tk.StringVar(value='50')
    tk.Spinbox(row, from_=0, to=100, width=6, font=font, textvariable=support).pack(side='left')
    fall = tk.Label(box, text='-', font=font + ('bold',), anchor='w')
    fall.grid(row=11, column=0, columnspan=2, sticky='w', pady=(10, 0))
    hint = tk.Label(box, font=font, anchor='w', fg='#555555')
    hint.grid(row=12, column=0, columnspan=2, sticky='w')
    support.trace_add('write', lambda *_: draw())
    msg = tk.Label(box, font=small, justify='left', fg='#555555', wraplength=520)
    msg.grid(row=13, column=0, columnspan=2, sticky='w', pady=(12, 0))

    row = tk.Frame(fac)
    row.pack(anchor='w')
    tk.Label(row, text='산업 기술 단계 (집중/분산, 0~5):', font=font).pack(side='left')
    tech = tk.StringVar(value='0')
    ttk.Combobox(row, textvariable=tech, values=list(range(6)), width=3, font=font, state='readonly').pack(
        side='left', padx=(6, 18))
    tk.Label(row, text='프랑스 중점:', font=font).pack(side='left')
    french = ttk.Combobox(row, values=FRENCH, width=32, font=font, state='readonly')
    french.current(2)
    french.pack(side='left', padx=(6, 0))
    columns = (('todo', '할 일', 250), ('start', '시작 공장', 75), ('after', '중점 후 공장', 90),
               ('free', '남는 슬롯', 75), ('max', '꽉 채우면', 75))
    table = tk.Frame(fac)
    table.pack(anchor='w', pady=(10, 0))
    tree = ttk.Treeview(table, columns=[c[0] for c in columns], height=6, selectmode='none')
    tree.heading('#0', text='지역 (화살표를 누르면 나라별)')
    tree.column('#0', width=300)
    for key, text, width in columns:
        tree.heading(key, text=text)
        tree.column(key, width=width, anchor='w' if key == 'todo' else 'center')
    for i, r in enumerate(REGIONS):
        tree.insert('', 'end', 'r%d' % i, text=r[0])
        for n in COLONIES[i]:
            tree.insert('r%d' % i, 'end', '%d%s' % (i, n[0]), text=n[0] + ('' if n[1] else ' (내륙)'))
        tree.insert('r%d' % i, 'end', 'f%d' % i, text='프랑스 중점')
    tree.pack(side='left')
    bar = ttk.Scrollbar(table, command=tree.yview)
    bar.pack(side='left', fill='y')
    tree.config(yscrollcommand=bar.set)
    summary = tk.Label(fac, text='-', font=font + ('bold',))
    summary.pack(anchor='w', pady=(10, 0))
    plan_rows = []
    for text in ('본토를 잃어도 버티기에 가장 좋은 조합', '프랑스로 돌아오는 공장이 가장 많은 조합'):
        tk.Label(fac, text=text, font=font + ('bold',)).pack(anchor='w', pady=(12, 0))
        row = tk.Frame(fac)
        row.pack(anchor='w')
        button = tk.Button(row, text='적용', font=small, width=7)
        button.pack(side='left', padx=(0, 8))
        label = tk.Label(row, text='-', font=font, justify='left', wraplength=780)
        label.pack(side='left')
        plan_rows.append((label, button))
        if len(plan_rows) == 1:
            hold = ttk.Treeview(fac, columns=('rel', 'lost', 'need', 'now'), show='headings', height=len(RELEASES),
                                selectmode='browse')
            for key, head, width in (('rel', '본토 괴뢰 (줄을 누르면 선택)', 290), ('lost', '본토를 잃으면 상실', 150),
                                     ('need', '필요한 전쟁 지지도', 160), ('now', '지금 지지도로', 120)):
                hold.heading(key, text=head)
                hold.column(key, width=width, anchor='w' if key == 'rel' else 'center')
            hold.tag_configure('ok', foreground='#147a2e')
            hold.tag_configure('bad', foreground='#b3261e')
            hold.bind('<ButtonRelease-1>', pick_row)
            hold.pack(anchor='w', pady=(6, 0))
    tk.Label(fac, font=small, justify='left', fg='#555555', text=(
        '공장 수는 괴뢰국이 공장 중점 9개(약 630일)를 모두 찍었을 때의 최대치입니다.\n'
        '투표를 건너뛰려면 적힌 나라를 괴뢰가 아닌 독립국으로 풀고, 그 나라가 프랑스 세력에 들어오지 않아야 합니다.\n'
        '프랑스 연합 중점은 전쟁 중이 아닐 때만 찍을 수 있습니다.')).pack(anchor='w', pady=(12, 0))
    tech.trace_add('write', lambda *_: draw())
    french.bind('<<ComboboxSelected>>', lambda _: draw())

    def poll():
        """최신 세이브가 바뀌면 다시 읽는다."""
        try:
            path = fixed or latest_save()
            key = (path, os.path.getmtime(path), os.path.getsize(path))
            if key != state['key']:
                state['seed'] = state['pick'] = None
                name.config(text='세이브: ' + os.path.basename(path))
                state['seed'], mods = read_save(path)
                state['key'] = key
                text = ('새로 저장하면 자동으로 바뀝니다.\n'
                        '중점 완료 때 프랑스(속국·동맹 포함)가 통제하지 못할 지역은 체크를 끄세요.\n'
                        '항복 판정은 코르시카와 핵심주가 된 식민지를 모두 지킬 때입니다.\n'
                        '괴뢰는 해방 창의 "핵심 주 유지"를 끄고 풀어야 땅이 넘어갑니다.')
                if mods:
                    text += '\n주의: 모드를 쓴 세이브라 다를 수 있습니다. (%s)' % ', '.join(mods)
                msg.config(text=text)
                draw()
        except (CheckError, OSError) as e:
            msg.config(text=str(e))
            draw()
        root.after(2000, poll)

    poll()
    root.mainloop()


if __name__ == '__main__':
    ap = argparse.ArgumentParser()
    ap.add_argument('--cli', action='store_true')
    ap.add_argument('--save')
    ap.add_argument('--war-support', type=float, default=50)
    ap.add_argument('--disjointed', action='store_true')
    ap.add_argument('--algeria', action='store_true')
    ap.add_argument('--release', nargs='*', choices=list(PUPPETS), default=[])
    args = ap.parse_args()
    if not args.cli:
        gui(args.save)
        sys.exit()
    sys.stdout.reconfigure(encoding='utf-8')
    try:
        path = args.save or latest_save()
        seed, mods = read_save(path)
    except (CheckError, OSError) as e:
        sys.exit('실패: %s' % e)
    print('세이브:', os.path.basename(path), '/ 시드:', seed, '/ 모드:', mods)
    votes = predict(seed)
    for (label, _, _), vote in zip(REGIONS, votes):
        print(' -', label, ':', describe(vote)[0])
    yes = [describe(v)[1] for v in votes]
    lost = mainland_lost(yes, args.algeria, args.release)
    text, _, more = verdict(lost, args.war_support, args.disjointed)
    print(' *', text, '/', more)
    ctrl = (True,) * 5
    for title, plan in zip(('버티기 최적', '공장 최적'), best_plans(seed, ctrl, args.algeria, args.release, 0, 2)):
        print(' *', title, ':', plan_text(plan).replace('\n', ' / '))
        if title == '버티기 최적':
            for rel, lost, need, ok in release_table(plan[1], args.algeria, args.war_support, args.disjointed):
                print('    본토 괴뢰 %s: 상실 %.1f%%, 필요한 전쟁 지지도 %s, %s' % (
                    ', '.join(rel) or '안 풂', lost, need_text(need), '버팀' if ok else '항복'))
