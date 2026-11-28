# -*- coding: utf-8 -*-
"""Análise de Itens (Admin): SPED Fiscal do cliente × SPED Fiscal do Domínio, do mesmo estabelecimento e mês.

Entradas — item a item. As notas são ligadas pela chave de acesso (sem chave: participante, modelo, série e número) e os
itens pelo número do item na nota (C170, campo 02); sem o mesmo número, pelo valor e quantidade. De cada par de itens
compara: produto (código e descrição do 0200), NCM, unidade e quantidade, CFOP, CST e os valores de ICMS e ICMS-ST.
  • produto trocado: a descrição não se parece e/ou o NCM é de outra posição (ex.: gás 5 kg × vasilhame de água);
  • descrição diferente: o mesmo produto escrito de outro jeito, ou com letra estragada pela codificação (Ã, Â…);
  • crédito de ICMS em uso e consumo (CFOP x556, x407, x653) ou ativo (x551, x406 — crédito pelo CIAP, não no item):
    LC 87/1996, art. 33, I — uso e consumo só dá crédito a partir de 01/01/2033;
  • CFOP de compra para comercialização em produto cadastrado como uso e consumo (0200 TIPO_ITEM 07), e o contrário.
Saídas — nota a nota (as notas de emissão própria não têm C170: Guia Prático, registro C170): situação, valor, base,
ICMS, e os registros analíticos C190 (CST × CFOP × alíquota); totais por CFOP e CST dos dois arquivos.
Nos dois sentidos: notas que só estão num arquivo e notas repetidas (a mesma chave duas vezes no mesmo arquivo).
Só lê os arquivos — nada é alterado.
"""
import json
import re
import unicodedata
from collections import Counter, defaultdict
from difflib import SequenceMatcher

USO = ('556', '407', '653')
ATIVO = ('551', '406')
COMERC = ('102', '403', '652', '101', '401', '651', '117', '118', '120', '121', '122')
SIT = {'00': 'regular', '01': 'regular extemporânea', '02': 'cancelada', '03': 'cancelada extemporânea', '04': 'denegada',
       '05': 'inutilizada', '06': 'complementar', '07': 'complementar extemporânea', '08': 'regime especial'}
TIPOS = {'00': 'revenda', '01': 'matéria-prima', '02': 'embalagem', '03': 'em processo', '04': 'produto acabado',
         '05': 'subproduto', '06': 'intermediário', '07': 'uso e consumo', '08': 'ativo imobilizado', '09': 'serviço',
         '10': 'outros insumos', '99': 'outras'}


def _n(s):
    s = (s or '').strip()
    try:
        return float(s.replace('.', '').replace(',', '.')) if ',' in s else float(s or 0)
    except ValueError:
        return 0.0


def _txt(caminho):
    raw = open(caminho, 'rb').read()
    for enc in ('utf-8', 'cp1252', 'latin-1'):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode('latin-1', 'replace')


def _data(s):
    s = s or ''
    return f'{s[:2]}/{s[2:4]}/{s[4:]}' if len(s) == 8 else s


def ler(caminho):
    d = {'cab': None, 'p0200': {}, 'p0190': {}, 'p0150': {}, 'docs': []}
    cur = None
    for linha in _txt(caminho).splitlines():
        f = linha.split('|')
        if len(f) < 3:
            continue
        r = f[1]
        if r == '0000':
            d['cab'] = {'cnpj': f[7], 'nome': f[6], 'ini': f[4], 'fim': f[5], 'uf': f[9], 'ie': f[10]}
        elif r == '0150':
            d['p0150'][f[2]] = {'nome': f[3], 'doc': f[5] or f[6]}
        elif r == '0190':
            d['p0190'][f[2]] = f[3]
        elif r == '0200':
            d['p0200'][f[2]] = {'cod': f[2], 'descr': f[3], 'unid': f[6], 'tipo': f[7], 'ncm': f[8]}
        elif r in ('C100',):
            cur = {'f': f, 'itens': [], 'c190': []}
            d['docs'].append(cur)
        elif r == 'C170' and cur is not None:
            cur['itens'].append(f)
        elif r == 'C190' and cur is not None:
            cur['c190'].append(f)
        elif r[:1] in 'DEGHK19':
            cur = None
    for x in d['docs']:
        f = x['f']
        x['oper'] = f[2]
        x['chave'] = f[9] or '-'.join((f[4], f[5], f[7], f[8]))
        part = d['p0150'].get(f[4], {})
        x['resumo'] = {'oper': 'entrada' if f[2] == '0' else 'saída', 'emissao': 'própria' if f[3] == '0' else 'terceiros',
                       'mod': f[5], 'sit': f[6], 'sit_nome': SIT.get(f[6], f[6]), 'serie': f[7], 'num': f[8], 'chave': f[9],
                       'data': _data(f[10]), 'valor': _n(f[12]), 'part': part.get('nome', '') or ('' if f[3] == '0' else f[4]),
                       'part_doc': part.get('doc', '')}
    return d


# ------------------------------------------------------------------ comparação de texto
def _norm(s):
    s = ''.join(c for c in unicodedata.normalize('NFD', (s or '').upper()) if unicodedata.category(c) != 'Mn')
    return re.sub(r'[^A-Z0-9]', '', s)


def _toks(s):
    s = ''.join(c for c in unicodedata.normalize('NFD', (s or '').upper()) if unicodedata.category(c) != 'Mn')
    return set(t for t in re.split(r'[^A-Z0-9]+', s) if t)


def _estragado(s):
    """Texto com acento estragado pela codificação (UTF-8 lido como Latin-1): 'VÍTON' → 'VÃ\x8dTON'."""
    return bool(re.search(r'Ã[\x80-\xbf\u0080-¿‘-›Œ-Ÿ]|Ã.|Â[\x80-\xbf]', s or '')) and 'Ã' in (s or '')


def _parecido(a, b):
    na, nb = _norm(a), _norm(b)
    if not na or not nb:
        return 0.0
    r1 = SequenceMatcher(None, na, nb).ratio()
    ta, tb = _toks(a), _toks(b)
    r2 = len(ta & tb) / max(1, min(len(ta), len(tb)))
    return max(r1, r2)


# ------------------------------------------------------------------ notas
def _indice(d):
    idx, rep = {}, defaultdict(list)
    for x in d['docs']:
        rep[x['chave']].append(x)
        idx.setdefault((x['chave'], x['oper']), x)
    repetidas = {k: v for k, v in rep.items() if len(v) > 1}
    return idx, repetidas


def _par_itens(a, b):
    """Liga os C170 de uma nota: pelo número do item; sobra → pelo valor e quantidade."""
    pb = {i[2]: i for i in b}
    pares, sobra_a = [], []
    usados = set()
    for i in a:
        j = pb.get(i[2])
        if j is not None and id(j) not in usados:
            pares.append((i, j)); usados.add(id(j))
        else:
            sobra_a.append(i)
    resto_b = [j for j in b if id(j) not in usados]
    falta_a = []
    for i in sobra_a:
        j = next((j for j in resto_b if abs(_n(j[7]) - _n(i[7])) < 0.01 and abs(_n(j[5]) - _n(i[5])) < 0.0001), None)
        if j is not None:
            pares.append((i, j)); resto_b.remove(j)
        else:
            falta_a.append(i)
    return pares, falta_a, resto_b


def _prod(d, cod):
    p = d['p0200'].get(cod) or {'cod': cod, 'descr': '', 'unid': '', 'tipo': '', 'ncm': ''}
    return {'cod': cod, 'descr': p['descr'], 'ncm': p['ncm'], 'tipo': p['tipo'], 'tipo_nome': TIPOS.get(p['tipo'], p['tipo'])}


def _item(d, i):
    p = _prod(d, i[3])
    p.update({'n': i[2], 'qtd': _n(i[5]), 'unid': d['p0190'].get(i[6], i[6]), 'valor': _n(i[7]), 'cst': i[10], 'cfop': i[11],
              'bc': _n(i[13]), 'aliq': _n(i[14]), 'icms': _n(i[15]), 'bc_st': _n(i[16]) if len(i) > 16 else 0.0,
              'icms_st': _n(i[18]) if len(i) > 18 else 0.0})
    return p


def _fim(cfop):
    return (cfop or '')[1:]


def _nota_curta(x):
    r = x['resumo']
    return {k: r[k] for k in ('mod', 'serie', 'num', 'data', 'part', 'valor', 'chave', 'sit_nome', 'emissao', 'oper')}


def comparar(arq_cli, arq_dom):
    C, D = ler(arq_cli), ler(arq_dom)
    res = {'cliente': C['cab'], 'dominio': D['cab'], 'avisos': []}
    if not C['cab'] or not D['cab']:
        res['erro'] = 'Um dos arquivos não é um SPED Fiscal (falta o registro 0000).'
        return res
    if C['cab']['cnpj'] != D['cab']['cnpj']:
        res['erro'] = f"Os arquivos são de empresas diferentes: CNPJ {C['cab']['cnpj']} (cliente) × {D['cab']['cnpj']} (Domínio)."
        return res
    if (C['cab']['ini'], C['cab']['fim']) != (D['cab']['ini'], D['cab']['fim']):
        res['erro'] = (f"Os arquivos são de períodos diferentes: {_data(C['cab']['ini'])} a {_data(C['cab']['fim'])} (cliente) × "
                       f"{_data(D['cab']['ini'])} a {_data(D['cab']['fim'])} (Domínio).")
        return res
    ic, rep_c = _indice(C)
    idd, rep_d = _indice(D)

    # notas repetidas e notas que só estão num arquivo (entradas e saídas)
    repetidas = []
    for lado, rep in (('Domínio', rep_d), ('cliente', rep_c)):
        for ch, xs in rep.items():
            opers = [x['resumo']['oper'] for x in xs]
            repetidas.append({'arquivo': lado, 'nota': _nota_curta(xs[0]), 'vezes': len(xs),
                              'como': [f"{x['resumo']['oper']} · {x['resumo']['sit_nome']} · CFOP {', '.join(sorted({c[3] for c in x['c190']})) or '—'} · R$ {x['resumo']['valor']:.2f}" for x in xs],
                              'motivo': ('a mesma nota está como entrada e como saída' if len(set(opers)) > 1 else 'a mesma nota aparece mais de uma vez')})

    def so_um(a_idx, b_idx, rep_b, oper):
        rep_a = rep_c if a_idx is ic else rep_d
        out = []
        for (ch, op), x in a_idx.items():
            if op != oper or (ch, op) in b_idx:
                continue
            if ch in rep_a and len({y['oper'] for y in rep_a[ch]}) > 1:
                continue                      # já está em "notas repetidas" (a mesma nota como entrada e saída)
            outra = rep_b.get(ch) or [y for (c2, o2), y in b_idx.items() if c2 == ch]
            item = _nota_curta(x)
            item['itens'] = len(x['itens'])
            item['icms'] = sum(_n(i[15]) for i in x['itens']) if x['itens'] else _n(x['f'][22])
            item['obs'] = f"no outro arquivo está como {outra[0]['resumo']['oper']}" if outra else ''
            item['produtos'] = [{'cod': i[3], 'descr': (C if a_idx is ic else D)['p0200'].get(i[3], {}).get('descr', ''), 'cfop': i[11],
                                 'icms': _n(i[15])} for i in x['itens']][:30]
            out.append(item)
        out.sort(key=lambda z: (z['data'][-4:] + z['data'][3:5] + z['data'][:2], z['num']))
        return out

    # ------------------------------------------------------------ entradas, item a item
    E = {'faltam_dominio': so_um(ic, idd, rep_d, '0'), 'faltam_cliente': so_um(idd, ic, rep_c, '0'),
         'trocado': [], 'descricao': [], 'ncm': [], 'unidade': [], 'tributacao': [], 'itens_sem_par': [], 'depara': []}
    dep = {}
    n_notas = n_itens = 0
    for (ch, op), xc in ic.items():
        if op != '0' or (ch, op) not in idd:
            continue
        xd = idd[(ch, op)]
        n_notas += 1
        pares, falta_d, falta_c = _par_itens(xc['itens'], xd['itens'])
        nota = _nota_curta(xc)
        for i in falta_d:
            E['itens_sem_par'].append({'nota': nota, 'arquivo': 'só no cliente', 'item': _item(C, i)})
        for j in falta_c:
            E['itens_sem_par'].append({'nota': nota, 'arquivo': 'só no Domínio', 'item': _item(D, j)})
        for i, j in pares:
            n_itens += 1
            a, b = _item(C, i), _item(D, j)
            linha = {'nota': nota, 'cli': a, 'dom': b}
            sim = _parecido(a['descr'], b['descr'])
            ncm_outro = bool(a['ncm'] and b['ncm'] and a['ncm'][:4] != b['ncm'][:4])
            trocado = (sim < 0.45) or (ncm_outro and sim < 0.75)
            k = (a['cod'], b['cod'])
            dp = dep.setdefault(k, {'cli': {x: a[x] for x in ('cod', 'descr', 'ncm', 'tipo_nome')},
                                    'dom': {x: b[x] for x in ('cod', 'descr', 'ncm', 'tipo_nome')}, 'notas': set(), 'status': set()})
            dp['notas'].add(nota['num'])
            if trocado:
                E['trocado'].append({**linha, 'parecido': round(sim, 2)})
                dp['status'].add('produto trocado')
            elif _norm(a['descr']) != _norm(b['descr']) or _estragado(b['descr']) != _estragado(a['descr']):
                motivo = ('letra estragada no Domínio' if _estragado(b['descr']) else
                          'letra estragada no cliente' if _estragado(a['descr']) else 'escrita diferente')
                E['descricao'].append({**linha, 'motivo': motivo})
                dp['status'].add('descrição')
            if not trocado and a['ncm'] != b['ncm']:
                E['ncm'].append(linha)
                dp['status'].add('NCM')
            if a['unid'] != b['unid'] or abs(a['qtd'] - b['qtd']) > 0.0001:
                E['unidade'].append(linha)
                dp['status'].add('unidade')
            dif = []
            if a['cfop'] != b['cfop']:
                dif.append('CFOP')
            if a['cst'] != b['cst']:
                dif.append('CST')
            for campo, rot in (('bc', 'base do ICMS'), ('aliq', 'alíquota'), ('icms', 'ICMS'), ('bc_st', 'base do ICMS-ST'), ('icms_st', 'ICMS-ST')):
                if abs(a[campo] - b[campo]) > 0.009:
                    dif.append(rot)
            if dif:
                notas = []
                for lado, x, y in (('cliente', a, b), ('Domínio', b, a)):
                    if _fim(x['cfop']) in USO + ATIVO and x['icms'] > 0.009:
                        notas.append(f"{lado} toma crédito de ICMS de R$ {x['icms']:.2f} em {'uso e consumo' if _fim(x['cfop']) in USO else 'ativo (o crédito vai pelo CIAP)'} "
                                     f"(CFOP {x['cfop']}) — LC 87/1996, art. 33, I")
                if a['cfop'] != b['cfop']:
                    for lado, x in (('cliente', a), ('Domínio', b)):
                        t = x['tipo']
                        if t == '07' and _fim(x['cfop']) in COMERC:
                            notas.append(f"{lado}: CFOP {x['cfop']} é de compra para comercialização, mas o produto está cadastrado como uso e consumo")
                        elif t == '00' and _fim(x['cfop']) in USO:
                            notas.append(f"{lado}: CFOP {x['cfop']} é de uso e consumo, mas o produto está cadastrado como revenda")
                E['tributacao'].append({**linha, 'campos': dif, 'notas': notas})
                dp['status'].add('tributação')
    for (cc, cd), v in dep.items():
        E['depara'].append({'cli': v['cli'], 'dom': v['dom'], 'notas': len(v['notas']), 'status': sorted(v['status'])})
    # mesmo produto do cliente em mais de um código no Domínio, e o contrário
    por_c, por_d = defaultdict(set), defaultdict(set)
    for (cc, cd) in dep:
        por_c[cc].add(cd); por_d[cd].add(cc)
    for x in E['depara']:
        if len(por_c[x['cli']['cod']]) > 1:
            x['status'].append('cliente em vários códigos no Domínio')
        if len(por_d[x['dom']['cod']]) > 1:
            x['status'].append('vários produtos do cliente num código do Domínio')
    E['depara'].sort(key=lambda x: (not x['status'], x['cli']['descr']))
    E['notas_ligadas'], E['itens_ligados'] = n_notas, n_itens

    # ------------------------------------------------------------ saídas, nota a nota
    S = {'faltam_dominio': so_um(ic, idd, rep_d, '1'), 'faltam_cliente': so_um(idd, ic, rep_c, '1'), 'notas': [], 'totais': []}
    n_s = 0

    def grupos(x):
        g = {}
        for c in x['c190']:
            k = (c[2], c[3], round(_n(c[4]), 2))
            v = g.setdefault(k, [0.0, 0.0, 0.0])
            v[0] += _n(c[5]); v[1] += _n(c[6]); v[2] += _n(c[7])
        return g

    for (ch, op), xc in ic.items():
        if op != '1' or (ch, op) not in idd:
            continue
        xd = idd[(ch, op)]
        n_s += 1
        a, b = xc['f'], xd['f']
        dif, notas = [], []
        if a[6] != b[6]:
            dif.append('situação')
        if xc['resumo']['sit'] in ('02', '03', '04', '05') and b[6] == a[6]:
            continue
        for idx, rot in ((12, 'valor'), (21, 'base do ICMS'), (22, 'ICMS'), (24, 'ICMS-ST')):
            if len(a) > idx and len(b) > idx and abs(_n(a[idx]) - _n(b[idx])) > 0.009:
                dif.append(rot)
        ga, gb = grupos(xc), grupos(xd)
        linhas = []
        for k in sorted(set(ga) | set(gb)):
            va, vb = ga.get(k, [0, 0, 0]), gb.get(k, [0, 0, 0])
            if any(abs(p - q) > 0.009 for p, q in zip(va, vb)) or (k in ga) != (k in gb):
                linhas.append({'cst': k[0], 'cfop': k[1], 'aliq': k[2], 'cli': [round(v, 2) for v in va], 'dom': [round(v, 2) for v in vb]})
        if linhas:
            dif.append('analítico (C190)')
        for lado, g in (('cliente', ga), ('Domínio', gb)):
            for (cst, cfop, aliq), v in g.items():
                if v[1] > 0.009 and v[2] < 0.009 and aliq == 0:
                    notas.append(f'{lado}: base de cálculo de R$ {v[1]:.2f} sem ICMS (CST {cst}, CFOP {cfop})')
                if cst[1:] == '00' and v[1] > 0.009 and abs(v[0] - v[1]) > 0.009:
                    notas.append(f'{lado}: CST {cst} sem redução com valor da operação R$ {v[0]:.2f} diferente da base R$ {v[1]:.2f} (CFOP {cfop})')
        if dif:
            S['notas'].append({'nota': _nota_curta(xc), 'campos': dif, 'sit': [SIT.get(a[6], a[6]), SIT.get(b[6], b[6])],
                               'cli': {'valor': _n(a[12]), 'bc': _n(a[21]), 'icms': _n(a[22])},
                               'dom': {'valor': _n(b[12]), 'bc': _n(b[21]), 'icms': _n(b[22])}, 'grupos': linhas, 'notas': notas})
    tot = defaultdict(lambda: [0.0] * 6)
    for lado, d in ((0, C), (3, D)):
        for x in d['docs']:
            if x['oper'] != '1':
                continue
            for c in x['c190']:
                t = tot[(c[3], c[2])]
                t[lado] += _n(c[5]); t[lado + 1] += _n(c[6]); t[lado + 2] += _n(c[7])
    for (cfop, cst), v in sorted(tot.items()):
        S['totais'].append({'cfop': cfop, 'cst': cst, 'cli': [round(x, 2) for x in v[:3]], 'dom': [round(x, 2) for x in v[3:]],
                            'dif': any(abs(v[i] - v[i + 3]) > 0.009 for i in range(3))})
    S['notas_ligadas'] = n_s

    res['entradas'], res['saidas'], res['repetidas'] = E, S, repetidas
    res['resumo'] = {
        'notas_entrada': n_notas, 'itens_entrada': n_itens, 'trocado': len(E['trocado']), 'descricao': len(E['descricao']),
        'ncm': len(E['ncm']), 'unidade': len(E['unidade']), 'tributacao': len(E['tributacao']),
        'faltam_entrada': len(E['faltam_dominio']) + len(E['faltam_cliente']), 'itens_sem_par': len(E['itens_sem_par']),
        'notas_saida': n_s, 'saidas_dif': len(S['notas']), 'faltam_saida': len(S['faltam_dominio']) + len(S['faltam_cliente']),
        'repetidas': len(repetidas), 'totais_dif': sum(1 for t in S['totais'] if t['dif']),
        'docs_cli': len(C['docs']), 'docs_dom': len(D['docs']), 'p0200_cli': len(C['p0200']), 'p0200_dom': len(D['p0200'])}
    return res


def main_cli(argv):
    def opt(n, d=None):
        return argv[argv.index(n) + 1] if n in argv and argv.index(n) + 1 < len(argv) else d
    try:
        res = comparar(opt('--cliente'), opt('--dominio'))
    except Exception as e:
        res = {'erro': f'Falha ao ler os arquivos: {e}'}
    with open(opt('--json', 'analise_itens.json'), 'w', encoding='utf-8') as f:
        json.dump(res, f, ensure_ascii=False)
    return 0
