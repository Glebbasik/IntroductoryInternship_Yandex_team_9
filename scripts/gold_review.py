"""Prepare blind manual annotation packets and finalize a reviewed gold dataset.

Uses only the Python standard library. Never reads model predictions.
"""

import argparse
import csv
import hashlib
import itertools
import json
import random
import re
import shutil
from collections import Counter, defaultdict
from difflib import SequenceMatcher
from pathlib import Path
from urllib.parse import urlsplit

LABELS = {'duplicate', 'different_branch', 'different_company', 'uncertain'}
CARD_FIELDS = ('card_id', 'url', 'source', 'name', 'address', 'city', 'own_domain', 'services', 'flags')
WORK_FIELDS = ['pair_id', 'annotator', 'left_id', 'right_id'] + [f'{s}_{f}' for s in ('left', 'right') for f in CARD_FIELDS] + ['label', 'reason', 'confirmation_source']
AUDIT_FIELDS = ['pair_id', 'left_id', 'right_id', 'left_card_id', 'right_card_id', 'candidate_selected', 'sampling_group', 'old_label', 'old_reason', 'primary_annotator', 'primary_label', 'primary_reason', 'primary_source', 'secondary_annotator', 'secondary_label', 'secondary_reason', 'secondary_source', 'final_label', 'final_reason', 'final_source', 'resolved_by']
CONFLICT_FIELDS = AUDIT_FIELDS[:17] + ['final_label', 'final_reason', 'final_source', 'resolved_by']
GOLD_FIELDS = ['left_id', 'right_id', 'expected_label', 'reason', 'confirmation_source', 'left_url', 'right_url', 'left_card_id', 'right_card_id', 'pair_id']


def read_csv(path):
    with Path(path).open(encoding='utf-8-sig', newline='') as f:
        return list(csv.DictReader(f))


def write_csv(path, rows, fields):
    path = Path(path)
    with path.open('w', encoding='utf-8-sig', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=fields, extrasaction='ignore')
        writer.writeheader()
        writer.writerows(rows)


def read_jsonl(path):
    with Path(path).open(encoding='utf-8-sig') as f:
        return [json.loads(line) for line in f if line.strip()]


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def write_json(path, obj):
    Path(path).write_text(json.dumps(obj, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')


def key(a, b):
    a, b = str(a).strip(), str(b).strip()
    if not a or not b or a == b:
        raise ValueError(f'Некорректная пара: {a!r}, {b!r}')
    return tuple(sorted((a, b)))


def pair_id(pair):
    return 'P-' + hashlib.sha256(json.dumps(pair, ensure_ascii=False).encode()).hexdigest()[:16]


def safe_url(value):
    return isinstance(value, str) and urlsplit(value).scheme in {'http', 'https'} and bool(urlsplit(value).netloc)


def clean(x):
    if isinstance(x, (list, tuple, dict)):
        return json.dumps(x, ensure_ascii=False)
    return str(x or '').strip()


def text(c, field):
    return clean(c.get('raw', {}).get(field) or c.get('norm', {}).get(field) or c.get(field))


def sheet_text(value):
    # Prevent external card text from being interpreted as an Excel formula.
    value = clean(value)
    return '\'' + value if value.lstrip().startswith(('=', '+', '-', '@')) else value


def fold(value):
    return ' '.join(re.findall(r'[\w]+', value.casefold().replace('ё', 'е')))


def similarity(a, b):
    a, b = fold(a), fold(b)
    return SequenceMatcher(None, a, b).ratio() if a and b else 0.0


def compact_brand(c):
    name = text(c, 'name').split(',')[0]
    return re.sub(r'[^\w]+', '', fold(name))


def domain(c):
    value = text(c, 'own_domain').casefold().strip()
    return value.removeprefix('https://').removeprefix('http://').removeprefix('www.').split('/')[0]


def catalogue(c):
    hosts = ('2gis.ru', 'yandex.ru', 'yandex.com', 'google.com', 'vk.com', 'zoon.ru', 'profi.ru', 'flamp.ru')
    for d in (domain(c), (urlsplit(c['url']).hostname or '').removeprefix('www.')):
        for host in hosts:
            if d == host or d.endswith('.'+host):
                return host
    return ''


def name_variants(c):
    generic = {'фитнес','клуб','клубы','центр','сеть','спортивный','спортивных','тренажерный','зал','fitness','fit','club','clubs','gym','спб','санкт','петербург','официальный','сайт','главная'}
    variants = []
    for part in text(c, 'name').split('|'):
        words = [w for w in fold(part.split(',')[0]).split() if w not in generic]
        if words:
            variants.append(''.join(words))
    return variants or [compact_brand(c)]


def risk(a, b):
    # Heuristics only prioritize manual reading. They are NOT labels.
    name = max(similarity(x,y) for x in name_variants(a) for y in name_variants(b))
    av = (a.get('norm', {}).get('address') or text(a,'address')).split('|')
    bv = (b.get('norm', {}).get('address') or text(b,'address')).split('|')
    address = max(similarity(x,y) for x in av for y in bv)
    shared_house = any(set(re.findall(r'\d+',x)) & set(re.findall(r'\d+',y)) and similarity(x,y) >= .65 for x in av for y in bv)
    shared_domain = domain(a) and domain(a) == domain(b)
    return 3*name + 2.0*address + 0.9*shared_house + 0.65*bool(shared_domain) + .25*(a.get('source') != b.get('source'))


def apply_replacements(path, ordered, chosen, peer, by_url):
    """Заменить пары на тех же местах, сохранив распределение независимых проверок."""
    changes = {}
    added = set()
    for row in read_csv(path):
        old = key(row['left_id'], row['right_id'])
        new = key(row['left_new'], row['right_new'])
        if row['pair_id'] != pair_id(old) or row['replacement_id'] != pair_id(new):
            raise ValueError('ID замены расходится с URL пары')
        if old not in chosen or old in changes:
            raise ValueError(f'Повтор замены или пара вне выборки: {old}')
        if new in chosen or new in added or any(url not in by_url for url in new):
            raise ValueError(f'Новая пара повторяется или содержит неизвестный URL: {new}')
        changes[old] = new
        added.add(new)
    if not changes:
        raise ValueError('Файл замен пуст')
    for old, new in changes.items():
        del chosen[old]
        chosen[new] = 'replacement'
    return [changes.get(pair, pair) for pair in ordered], {changes.get(pair, pair) for pair in peer}


def build_packets(csv_path, cards_path, pairs_path, gold_path, output, target, names, seed=24,
                  include_path=None, replacements=None):
    paths = {'source.csv': Path(csv_path), 'cards.jsonl': Path(cards_path), 'pairs.jsonl': Path(pairs_path), 'original_gold.csv': Path(gold_path)}
    if replacements is not None:
        paths['replacements.csv'] = Path(replacements)
    output = Path(output)
    if output.exists():
        raise ValueError('Каталог уже существует. Выберите новый --output, чтобы не потерять разметку.')
    if not (80 <= target <= 150):
        raise ValueError('Цель: 100–150; допустимый минимум — 80.')
    names = [name.strip() for name in names]
    if len(names) < 2 or len(names) > target or any(not re.fullmatch(r'[\w-]+', name) for name in names) or len({n.casefold() for n in names}) != len(names):
        raise ValueError('Укажите минимум двух разных участников без пробелов в именах.')
    before = {name: digest(path) for name, path in paths.items()}
    cards = read_jsonl(cards_path)
    by_url, id_to_url = {}, {}
    for c in cards:
        url = c.get('url')
        cid = str(c.get('card_id', '')).strip()
        if not safe_url(url) or not cid or url in by_url or cid in id_to_url:
            raise ValueError(f'Неоднозначный ID или URL карточки: {cid}, {url}')
        by_url[url] = c
        id_to_url[cid] = url
    if len(by_url)*(len(by_url)-1)//2 < target:
        raise ValueError('Недостаточно карточек для выбранного объёма.')

    def to_url(value):
        value = str(value).strip()
        if value in by_url:
            return value
        if value in id_to_url:
            return id_to_url[value]
        raise ValueError(f'Неизвестный ID: {value}')

    candidates = set()
    for row in read_jsonl(pairs_path):
        if 'label' in row or 'model_answer' in row or 'error' in row:
            raise ValueError('Передайте пары-кандидаты, а не ответы модели.')
        p = key(to_url(row['left_id']), to_url(row['right_id']))
        if p in candidates:
            raise ValueError(f'Повтор пары-кандидата: {p}')
        candidates.add(p)
        for side in ('left', 'right'):
            if side in row and row[side] != by_url[to_url(row[f'{side}_id'])]:
                raise ValueError('Вложенные карточки не совпадают с cards.jsonl. Нужен один снимок данных.')
    original = {}
    for row in read_csv(gold_path):
        p = key(to_url(row['left_id']), to_url(row['right_id']))
        if p in original or row['expected_label'] not in LABELS or not row.get('reason', '').strip():
            raise ValueError(f'Некорректная исходная разметка: {row}')
        original[p] = row
    chosen = {p: 'original_gold' for p in original}
    if include_path:
        for row in read_csv(include_path):
            p = key(to_url(row['left_id']), to_url(row['right_id']))
            chosen.setdefault(p, 'manual_search')
    if len(chosen) > target:
        raise ValueError('Обязательных пар больше, чем целевой объём.')

    # Deterministic sample, deliberately including pairs outside the candidate set.
    rng = random.Random(seed)
    all_pairs = list(itertools.combinations(sorted(by_url), 2))
    scores = {p: risk(by_url[p[0]], by_url[p[1]]) for p in all_pairs}
    def take(pool, n, tag, ranked=False):
        pool = sorted(p for p in pool if p not in chosen)
        if ranked:
            pool.sort(key=lambda p: (-scores[p], p))
        else:
            rng.shuffle(pool)
        for p in pool[:max(0, min(n, target-len(chosen)))]:
            chosen[p] = tag

    needed = target - len(chosen)
    outside = [p for p in all_pairs if p not in candidates]
    inside = sorted(candidates)
    take((p for p in all_pairs if catalogue(by_url[p[0]]) and catalogue(by_url[p[0]]) == catalogue(by_url[p[1]])), max(1, needed//10), 'catalogue_domain', True)
    take(outside, round(needed*.30), 'outside_similar', True)
    take(outside, round(needed*.15), 'outside_random')
    take((p for p in inside if similarity(compact_brand(by_url[p[0]]), compact_brand(by_url[p[1]])) >= .55 and text(by_url[p[0]], 'address') and text(by_url[p[1]], 'address') and fold(text(by_url[p[0]], 'address')) != fold(text(by_url[p[1]], 'address'))), round(needed*.20), 'similar_name_different_address', True)
    take(inside, round(needed*.20), 'candidate_similar', True)
    take(inside, max(0, target-len(chosen)), 'candidate_random')
    take(outside, max(0, target-len(chosen)), 'outside_random')
    if len(chosen) != target:
        raise ValueError('Не удалось набрать целевой объём.')

    ordered = sorted(chosen)
    rng.shuffle(ordered)
    # Spread the independent overlap across participants and sampling groups.
    # Prefer new pairs: historical gold has already been discussed by the team.
    peer_count = (target+3)//4
    peer = set()
    for i, annotator in enumerate(names):
        quota = peer_count//len(names) + (i < peer_count % len(names))
        own = [p for j,p in enumerate(ordered) if j % len(names) == i]
        fresh = [p for p in own if chosen[p] != 'original_gold']
        strata = defaultdict(list)
        for p in fresh if len(fresh) >= quota else own:
            strata[chosen[p]].append(p)
        for items in strata.values():
            rng.shuffle(items)
        taken = 0
        while taken < quota:
            for tag in sorted(strata):
                if strata[tag] and taken < quota:
                    peer.add(strata[tag].pop())
                    taken += 1
    assert len(peer) == peer_count
    if replacements is not None:
        ordered, peer = apply_replacements(replacements, ordered, chosen, peer, by_url)
    manifest_rows, packets = [], defaultdict(list)

    def card_columns(c, side):
        values = {f'{side}_{f}': sheet_text(text(c, f)) for f in CARD_FIELDS}
        values.update({f'{side}_card_id': str(c['card_id']), f'{side}_url': c['url'], f'{side}_source': clean(c.get('source')), f'{side}_flags': clean(c.get('flags'))})
        return values

    for i, p in enumerate(ordered):
        primary = names[i % len(names)]
        secondary = names[(i + 1) % len(names)] if p in peer else ''
        pid = pair_id(p)
        old = original.get(p, {})
        manifest_rows.append({'pair_id': pid, 'left_id': p[0], 'right_id': p[1], 'left_card_id': str(by_url[p[0]]['card_id']), 'right_card_id': str(by_url[p[1]]['card_id']), 'candidate_selected': p in candidates, 'sampling_group': chosen[p], 'old_label': old.get('expected_label', ''), 'old_reason': old.get('reason', ''), 'primary_annotator': primary, 'secondary_annotator': secondary})
        base = {'pair_id': pid, 'left_id': p[0], 'right_id': p[1], **card_columns(by_url[p[0]], 'left'), **card_columns(by_url[p[1]], 'right'), 'label': '', 'reason': '', 'confirmation_source': ''}
        packets[('primary', primary)].append({**base, 'annotator': primary})
        if secondary:
            packets[('secondary', secondary)].append({**base, 'annotator': secondary})

    output.mkdir(parents=True)
    (output/'snapshot').mkdir()
    (output/'packets').mkdir()
    for name, path in paths.items():
        shutil.copyfile(path, output/'snapshot'/name)
        if digest(output/'snapshot'/name) != before[name]:
            raise ValueError(f'Файл изменился во время подготовки: {path}')
    files = []
    for (role, annotator), rows in sorted(packets.items()):
        filename = f'{role}_{annotator}.csv'
        write_csv(output/'packets'/filename, rows, WORK_FIELDS)
        files.append({'file': filename, 'role': role, 'annotator': annotator, 'pair_ids': [r['pair_id'] for r in rows]})
    manifest = {'schema': 1, 'seed': seed, 'target': target, 'minimum_peer_reviews': peer_count, 'source_sha256': before, 'card_count': len(cards), 'candidate_count': len(candidates), 'annotators': names, 'pairs': manifest_rows, 'packets': files}
    write_json(output/'manifest.json', manifest)
    # Coordinator-only: no labels. Useful for independent search BEFORE sending packets.
    outside_rows = []
    for p in sorted(outside, key=lambda p: (-scores[p], p)):
        outside_rows.append({'left_id': p[0], 'right_id': p[1], 'left_name': sheet_text(text(by_url[p[0]], 'name')), 'right_name': sheet_text(text(by_url[p[1]], 'name')), 'left_address': sheet_text(text(by_url[p[0]], 'address')), 'right_address': sheet_text(text(by_url[p[1]], 'address')), 'selected_for_annotation': p in chosen})
    write_csv(output/'outside_pairs.csv', outside_rows, ['left_id','right_id','left_name','right_name','left_address','right_address','selected_for_annotation'])
    print(f'Подготовлено пар: {target}. Назначено независимых проверок: {peer_count}; вне отбора: {sum(p not in candidates for p in chosen)}')
    print('Пакеты:', output/'packets')
    return manifest


def load_manifest(output):
    output = Path(output)
    manifest = json.loads((output/'manifest.json').read_text(encoding='utf-8'))
    for name, expected in manifest['source_sha256'].items():
        if digest(output/'snapshot'/name) != expected:
            raise ValueError(f'Изменился исходный снимок: {name}')
    return manifest


def verified_answer(row, where):
    label = (row.get('label') or '').strip()
    reason = (row.get('reason') or '').strip()
    source = (row.get('confirmation_source') or '').strip()
    if label not in LABELS or not reason or not source or not re.search(r'https?://\S+', source):
        raise ValueError(f'{where}: нужна допустимая метка, аргумент и ссылка на проверенный источник.')
    return label, reason, source


def read_answers(output, *, allow_incomplete=False):
    output = Path(output)
    manifest = load_manifest(output)
    by_pid = {r['pair_id']: r for r in manifest['pairs']}
    answers = {}
    for packet in manifest['packets']:
        actual = set()
        for row in read_csv(output/'packets'/packet['file']):
            pid = row['pair_id']
            if pid not in packet['pair_ids'] or pid in actual:
                raise ValueError(f"Неожиданный или повторный ID в {packet['file']}: {pid}")
            expected = by_pid[pid]
            if row['annotator'] != packet['annotator'] or any(row[f] != expected[f] for f in ('left_id', 'right_id', 'left_card_id', 'right_card_id')) or row['left_url'] != expected['left_id'] or row['right_url'] != expected['right_id']:
                raise ValueError(f'Изменены идентификаторы или участник в паре {pid}')
            actual.add(pid)
            role = packet['role']
            if role not in ('primary', 'secondary') or row['annotator'] != expected[f'{role}_annotator']:
                raise ValueError(f'Назначение участника изменено для пары {pid}')
            if allow_incomplete and not all(clean(row.get(field)) for field in (
                'label', 'reason', 'confirmation_source'
            )):
                continue
            answers[pid, role] = verified_answer(row, f"{packet['file']} / {pid}")
        if actual != set(packet['pair_ids']):
            raise ValueError(f"Пропущены пары в {packet['file']}")
    return manifest, answers


def progress(output):
    """Подсчитать заполненные ответы без публикации меток и запуска согласования."""
    manifest, answers = read_answers(output, allow_incomplete=True)
    primary = {pid for pid, role in answers if role == 'primary'}
    secondary = {pid for pid, role in answers if role == 'secondary'}
    independent = sum(
        row['pair_id'] in primary and row['pair_id'] in secondary
        and row['primary_annotator'] != row['secondary_annotator']
        for row in manifest['pairs']
    )
    return {
        'total_pairs': len(manifest['pairs']),
        'primary_completed': len(primary),
        'secondary_completed': len(secondary),
        'independent_pairs': independent,
        'minimum_peer_reviews': manifest['minimum_peer_reviews'],
    }


def collect(output):
    manifest, answers = read_answers(output)
    audit = []
    for row in manifest['pairs']:
        p = row['pair_id']
        primary = answers[p, 'primary']
        secondary = answers.get((p, 'secondary'), ('', '', ''))
        if row['secondary_annotator'] and (not secondary[0] or row['primary_annotator'] == row['secondary_annotator']):
            raise ValueError(f'Нет независимой проверки {p}')
        audit.append({**row, 'primary_label': primary[0], 'primary_reason': primary[1], 'primary_source': primary[2], 'secondary_label': secondary[0], 'secondary_reason': secondary[1], 'secondary_source': secondary[2]})
    if sum(bool(r['secondary_label']) for r in audit) < (len(audit)+3)//4:
        raise ValueError('Недостаточно повторных проверок.')
    return manifest, audit


def compare(output):
    output = Path(output)
    _, audit = collect(output)
    conflicts = [r for r in audit if r['secondary_label'] and r['primary_label'] != r['secondary_label']]
    path = output/'disagreements.csv'
    if path.exists():
        raise ValueError('disagreements.csv уже существует: не перезаписываю результаты обсуждения.')
    write_csv(path, conflicts, CONFLICT_FIELDS)
    print(f'Расхождений: {len(conflicts)}. Файл: {path}')
    return conflicts


def finalize(output):
    output = Path(output)
    manifest, audit = collect(output)
    conflicts = {r['pair_id']: r for r in audit if r['secondary_label'] and r['primary_label'] != r['secondary_label']}
    solutions = {}
    path = output/'disagreements.csv'
    if conflicts:
        if not path.exists():
            raise ValueError('Сначала выполните compare и согласуйте расхождения.')
        for row in read_csv(path):
            pid = row['pair_id']
            if pid not in conflicts or pid in solutions:
                raise ValueError(f'Некорректная запись расхождения: {pid}')
            expected = conflicts[pid]
            for field in ('left_id','right_id','primary_label','secondary_label','primary_reason','secondary_reason','primary_source','secondary_source'):
                if row[field] != expected[field]:
                    raise ValueError(f'История исходных меток изменена: {pid}')
            reviewed = row['resolved_by'].strip()
            if not reviewed:
                raise ValueError(f'{pid}: укажите, кто согласовал итог.')
            final = verified_answer({'label': row['final_label'], 'reason': row['final_reason'], 'confirmation_source': row['final_source']}, pid)
            solutions[pid] = (*final, reviewed)
        if set(solutions) != set(conflicts):
            raise ValueError('Не все расхождения согласованы.')
    gold = []
    for row in audit:
        pid = row['pair_id']
        if pid in solutions:
            label, reason, source, who = solutions[pid]
        else:
            label, reason, source, who = row['primary_label'], row['primary_reason'], row['primary_source'], row['primary_annotator']
            if row['secondary_label']:
                source += ' | ' + row['secondary_source']
                who += ' + ' + row['secondary_annotator']
        row.update(final_label=label, final_reason=reason, final_source=source, resolved_by=who)
        gold.append({**row, 'expected_label': label, 'reason': reason, 'confirmation_source': source, 'left_url': row['left_id'], 'right_url': row['right_id']})
    counts = Counter(r['expected_label'] for r in gold)
    if set(counts) != LABELS:
        raise ValueError(f'Не все четыре класса представлены: {dict(counts)}. Нужны дополнительные проверенные пары, не меняйте истинные метки.')
    missed = [r for r in audit if r['final_label']=='duplicate' and not r['candidate_selected']]
    reviewed = sum(bool(r['secondary_label']) for r in audit)
    summary = {'pairs': len(gold), 'class_counts': dict(counts), 'independent_reviews': reviewed, 'review_fraction': reviewed/len(gold), 'disagreements': len(conflicts), 'outside_candidates_reviewed': sum(not r['candidate_selected'] for r in audit), 'duplicates_outside_candidates': len(missed), 'duplicate_candidate_recall': {'numerator': counts['duplicate']-len(missed), 'denominator': counts['duplicate']}, 'outside_duplicate_pairs': [r['pair_id'] for r in missed], 'source_sha256': manifest['source_sha256'], 'note': 'Нулевое число найденных пропусков не доказывает отсутствие дублей во всех исключённых парах. Выборка целевая, не случайная по всем парам.'}
    if len(gold) < 100:
        summary['volume_note'] = 'Объём меньше целевого диапазона 100–150; использована нижняя допустимая граница задания (80 и более).'
    if not missed:
        summary['outside_duplicate_warning'] = 'Известные дубли вне отбора не найдены в проверенной выборке; продолжите независимый поиск и честно укажите результат.'
    for name in ('gold.csv','annotations_audit.csv','summary.json'):
        if (output/name).exists():
            raise ValueError(f'Уже существует {name}; не перезаписываю утверждённые результаты.')
    write_csv(output/'gold.csv', gold, GOLD_FIELDS)
    write_csv(output/'annotations_audit.csv', audit, AUDIT_FIELDS)
    write_json(output/'summary.json', summary)
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return summary


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest='command', required=True)
    a = sub.add_parser('prepare')
    a.add_argument('--csv', type=Path, default=Path('data/extracted_websites.csv'))
    a.add_argument('--cards', type=Path, default=Path('data/processed/cards.jsonl'))
    a.add_argument('--pairs', type=Path, default=Path('data/processed/pairs.jsonl'))
    a.add_argument('--gold', type=Path, default=Path('tests/fixtures/gold.csv'))
    a.add_argument('--output', type=Path, default=Path('output/gold_review'))
    a.add_argument('--target', type=int, default=100)
    a.add_argument('--annotators', nargs='+', required=True)
    a.add_argument('--seed', type=int, default=24)
    a.add_argument('--include', type=Path, help='CSV известных/интересных пар left_id,right_id (без модельных ответов)')
    a.add_argument('--replacements', type=Path, help='CSV исключённых пар и их замен')
    for command in ('progress', 'compare', 'finalize'):
        b = sub.add_parser(command)
        b.add_argument('--output', type=Path, default=Path('output/gold_review'))
    args = p.parse_args(argv)
    try:
        if args.command=='prepare':
            build_packets(args.csv, args.cards, args.pairs, args.gold, args.output, args.target,
                          args.annotators, args.seed, args.include, replacements=args.replacements)
        elif args.command == 'progress':
            print(json.dumps(progress(args.output), ensure_ascii=False, indent=2))
        elif args.command=='compare':
            compare(args.output)
        else:
            finalize(args.output)
    except (ValueError, KeyError, OSError) as exc:
        p.exit(2, f'Ошибка: {exc}\n')


if __name__ == '__main__':
    main()
