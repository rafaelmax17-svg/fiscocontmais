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
Correção (pedido do Rafael, 28/11/2026): gera um SPED NOVO do Domínio em que os itens de entrada ficam com o código e a
descrição do cliente (C170 + 0200, cadastrando o código quando falta); quando o produto foi trocado, o NCM (e o gênero)
também vem do SPED do cliente. O resto é só apontado.
Os arquivos escolhidos nunca são alterados.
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
    d = {'cab': None, 'p0200': {}, 'p0190': {}, 'p0150': {}, 'docs': [], 'linha_de': {}}
    cur = None
    ult0200 = None
    for num, linha in enumerate(_txt(caminho).splitlines()):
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
            d['p0200'][f[2]] = {'cod': f[2], 'descr': f[3], 'unid': f[6], 'tipo': f[7], 'ncm': f[8], 'linha': f, 'f0206': []}
            ult0200 = f[2]
        elif r == '0206' and ult0200:
            d['p0200'][ult0200]['f0206'].append(linha)
        elif r in ('C100',):
            cur = {'f': f, 'itens': [], 'c190': []}
            d['docs'].append(cur)
        elif r == 'C170' and cur is not None:
            cur['itens'].append(f)
            d['linha_de'][id(f)] = num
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


def comparar(arq_cli, arq_dom, _interno=False):
    C, D = ler(arq_cli), ler(arq_dom)
    plano_itens = []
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
            plano_itens.append({'linha': D['linha_de'][id(j)], 'de': j[3], 'para': i[3], 'trocado': trocado, 'nota': nota['num']})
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
    linhas_dom = _txt(arq_dom).splitlines()
    plano = planejar(C, D, plano_itens, linhas_dom)
    res['correcao'] = {k: v for k, v in plano.items() if k not in ('trocas', 'novos', 'remover')}
    res['resumo']['correcoes'] = len(plano['produtos'])
    if _interno:
        return res, plano, linhas_dom
    return res


# ------------------------------------------------------------------ correção do SPED do Domínio (código e descrição)
# Registros que citam o código do item (0200): se o código antigo do Domínio ainda aparece num deles, o 0200 dele fica.
REF_ITEM = {'C170': (3,), 'C321': (2,), 'C425': (2,), 'C470': (2,), 'C495': (2,), 'C610': (2,), 'C810': (3,), 'C870': (2,),
            'H010': (2,), 'K200': (3,), 'K220': (3, 4), 'K230': (5,), 'K235': (3,), 'K250': (3,), 'K255': (3,), 'K260': (3,),
            'K265': (3,), 'K270': (4,), 'K275': (3,), 'K280': (3,), 'K291': (2,), 'K292': (2,), 'K301': (2,), 'K302': (2,),
            '0210': (2,), '0221': (2,), '1400': (2,), '1391': (2,)}
FILHOS_0200 = ('0205', '0206', '0210', '0220', '0221')


def _familias_0200(linhas):
    """{código: [índices das linhas do 0200 e dos filhos]} e o índice da última linha do grupo 0200."""
    fam, cur, ultimo = {}, None, None
    for i, l in enumerate(linhas):
        r = l[1:5]
        if r == '0200':
            cur = l.split('|')[2]
            fam[cur] = [i]
            ultimo = i
        elif r in FILHOS_0200 and cur is not None:
            fam[cur].append(i)
            ultimo = i
        elif cur is not None and r[:1] == '0':
            cur = None
    return fam, ultimo


def planejar(C, D, plano_itens, linhas):
    """O que muda no SPED do Domínio para ficar com o CÓDIGO e a DESCRIÇÃO do cliente (o SPED do cliente é a referência).
    Mudam o código e a descrição; no produto trocado, também o NCM e o gênero (do cliente). Unidade, tipo, CEST, 0206 e
    0220 ficam como o Domínio informou.
      • C170 de entrada ligado: COD_ITEM passa a ser o código do cliente;
      • 0200: se o código antigo do Domínio só servia a este produto, o próprio 0200 troca de código e descrição (no lugar);
        se o código do cliente não existe no Domínio e o antigo continua em uso, cadastra o código do cliente copiando o 0200
        antigo (com os filhos 0206 e 0220) só com o código e a descrição novos; se já existe, só a descrição muda.
    Código que o Domínio já usa para outro produto e que continua em uso fora destes itens = conflito: não mexe e avisa."""
    fam, _ = _familias_0200(linhas)
    mudam = [p for p in plano_itens if p['de'] != p['para'] or
             D['p0200'].get(p['de'], {}).get('descr', '') != C['p0200'].get(p['para'], {}).get('descr', '')]
    linhas_mudam = {p['linha'] for p in mudam if p['de'] != p['para']}
    usos = Counter()                       # onde cada código aparece fora das linhas de C170 que vão trocar de código
    for i, l in enumerate(linhas):
        f = l.split('|')
        if len(f) < 3 or f[1] not in REF_ITEM or i in linhas_mudam:
            continue
        for k in REF_ITEM[f[1]]:
            if len(f) > k and f[k]:
                usos[f[k]] += 1
    por_destino = defaultdict(list)
    for p in mudam:
        por_destino[p['para']].append(p)
    destinos_de = defaultdict(set)
    for p in mudam:
        if p['de'] != p['para']:
            destinos_de[p['de']].add(p['para'])
    produtos, conflitos, trocas, cadastro = [], [], {}, {}
    renomeados = set()
    for y, ps in por_destino.items():
        pc = C['p0200'].get(y)
        if not pc:
            conflitos.append({'codigo': y, 'motivo': 'o código do cliente não tem cadastro (0200) no SPED do cliente'})
            continue
        base_x = Counter(p['de'] for p in ps).most_common(1)[0][0]
        existe = D['p0200'].get(y)
        if existe and base_x != y:
            mesmo = _parecido(existe['descr'], pc['descr']) >= 0.75
            if not mesmo and usos[y]:
                conflitos.append({'codigo': y, 'motivo': f"o Domínio já usa o código {y} para \"{existe['descr']}\" em outros registros",
                                  'notas': sorted({p['nota'] for p in ps})})
                continue
        if existe:
            acao = 'descrição'
        elif base_x in fam and not usos[base_x] and destinos_de[base_x] == {y} and base_x not in renomeados:
            acao = 'código trocado'
            renomeados.add(base_x)
        else:
            acao = 'novo cadastro'
        troc = any(p['trocado'] for p in ps)
        cli_l = pc.get('linha') or []
        cadastro[y] = {'base': base_x, 'descr': pc['descr'], 'acao': acao, 'trocado': troc,
                       'ncm': pc['ncm'], 'gen': cli_l[10] if len(cli_l) > 10 else ''}
        for p in ps:
            if p['de'] != y:
                trocas[p['linha']] = y
        de = sorted({p['de'] for p in ps})
        produtos.append({'para': {'cod': y, 'descr': pc['descr'], 'ncm': pc['ncm']},
                         'de': [{'cod': x, 'descr': D['p0200'].get(x, {}).get('descr', ''), 'ncm': D['p0200'].get(x, {}).get('ncm', '')} for x in de],
                         'itens': sum(1 for p in ps if p['de'] != y), 'notas': sorted({p['nota'] for p in ps}),
                         'acao': acao, 'trocado': troc,
                         'ncm_muda': troc and bool(pc['ncm']) and any(D['p0200'].get(x, {}).get('ncm', '') != pc['ncm'] for x in de)})
    # código antigo que ficou sem nenhum uso e não foi trocado no lugar: o 0200 dele sai (senão fica um cadastro órfão)
    remover = sorted(x for x in {p['de'] for p in mudam if p['linha'] in trocas}
                     if x in fam and x not in renomeados and x not in cadastro and not usos[x])
    produtos.sort(key=lambda z: (not z['trocado'], z['para']['descr']))
    return {'produtos': produtos, 'conflitos': conflitos, 'trocas': trocas, 'cadastro': cadastro, 'remover': remover,
            'itens': len(trocas), 'cadastros_removidos': remover}


# Bloco 9 e fechamentos dos blocos (mesma regra de fiscal_core._recalcula_bloco9_global / _recalcula_fechamentos_bloco,
# repetida aqui para o módulo não depender do núcleo)
_BLOCOS = (('0000', '0990', None), ('B001', 'B990', None), ('C001', 'C990', None), ('D001', 'D990', None),
           ('E001', 'E990', None), ('G001', 'G990', None), ('H001', 'H990', None), ('K001', 'K990', None),
           ('1001', '1990', None), ('9001', '9990', '9999'))


def _recontar(linhas):
    """Recontagem do Bloco 9 (9900 na mesma ordem do arquivo; tipo novo entra antes do 9900|9900) e dos fechamentos."""
    base = [l for l in linhas if l.strip() and not l.startswith(('|9900|', '|9990|', '|9999|'))]
    cont = Counter(l.split('|')[1] for l in base if l.count('|') > 1)
    ordem = [l.split('|')[2] for l in linhas if l.startswith('|9900|')]
    ordem = [r for r in ordem if r in cont or r in ('9900', '9990', '9999')]
    for r in cont:
        if r not in ordem:
            ordem.insert(ordem.index('9900') if '9900' in ordem else len(ordem), r)
    for r in ('9999', '9990', '9900'):
        if r not in ordem:
            ordem.append(r)
    n9900 = len(ordem)
    fixo = {'9999': 1, '9990': 1, '9900': n9900}
    b9 = [f'|9900|{r}|{fixo.get(r, cont[r])}|' for r in ordem]
    saida = base + b9 + ['|9990|0|', f'|9999|{len(base) + len(b9) + 2}|']
    pos = {}
    for i, l in enumerate(saida):
        pos.setdefault(l.split('|')[1], i)
    for abre, fecha, ate in _BLOCOS:
        if abre in pos and fecha in pos and (ate or fecha) in pos:
            f = saida[pos[fecha]].split('|')
            f[2] = str(pos[ate or fecha] - pos[abre] + 1)
            saida[pos[fecha]] = '|'.join(f)
    return saida


def _codifica(texto, enc):
    try:
        return texto.encode(enc)
    except UnicodeEncodeError:            # letra que não existe no Latin-1/cp1252: tira o acento; sem jeito, '?'
        sem = ''.join(c for c in unicodedata.normalize('NFD', texto) if unicodedata.category(c) != 'Mn')
        return sem.encode(enc, 'replace')


def _ncm_do_cliente(f, n):
    """Produto trocado (pedido do Rafael, 28/11/2026): o NCM vem do SPED do cliente, e o gênero (COD_GEN, os 2 primeiros
    dígitos do NCM) acompanha para o 0200 não ficar incoerente. Produto que só mudou de código/descrição mantém o NCM."""
    if not n.get('trocado') or not n.get('ncm') or len(f) < 11:
        return
    f[8] = n['ncm']
    if f[10] or n.get('gen'):
        f[10] = n.get('gen') or n['ncm'][:2]


def corrigir(arq_cli, arq_dom, saida):
    """Gera um SPED NOVO do Domínio com o código e a descrição dos itens de entrada iguais aos do cliente.
    O arquivo do Domínio escolhido nunca é alterado. Grava num temporário e só troca pelo nome final depois de conferir."""
    import os
    res, plano, linhas = comparar(arq_cli, arq_dom, _interno=True)
    if res.get('erro'):
        return {'erro': res['erro']}
    if not plano['produtos']:
        return {'erro': 'Não há código nem descrição para corrigir: os itens de entrada do Domínio já estão iguais aos do cliente.'}
    raw = open(arq_dom, 'rb').read()
    enc = 'latin-1'                       # a mesma codificação em que o arquivo foi lido (_txt)
    for cand in ('utf-8', 'cp1252'):
        try:
            raw.decode(cand)
            enc = cand
            break
        except UnicodeDecodeError:
            continue
    quebra = '\r\n' if b'\r\n' in raw[:20000] else '\n'
    final_vazio = raw.endswith(b'\n')

    novas = list(linhas)
    for i, y in plano['trocas'].items():                         # C170: só o COD_ITEM
        f = novas[i].split('|')
        f[3] = y
        novas[i] = '|'.join(f)
    fam, ultimo = _familias_0200(novas)
    apagar, inserir = set(), []
    for x in plano['remover']:
        apagar.update(fam.get(x, []))
    for y, n in plano['cadastro'].items():
        if n['acao'] == 'descrição':                             # o código já existe: só a descrição
            i0 = fam[y][0]
            f = novas[i0].split('|')
            f[3] = n['descr']
            _ncm_do_cliente(f, n)
            novas[i0] = '|'.join(f)
        elif n['acao'] == 'código trocado':                      # o 0200 antigo vira o do cliente, no mesmo lugar
            i0 = fam[n['base']][0]
            f = novas[i0].split('|')
            f[2], f[3] = y, n['descr']
            _ncm_do_cliente(f, n)
            novas[i0] = '|'.join(f)
        else:                                                    # cópia do 0200 antigo com o código e a descrição novos
            base = fam.get(n['base'])
            if not base:
                continue
            f = linhas[base[0]].split('|')
            f[2], f[3] = y, n['descr']
            _ncm_do_cliente(f, n)
            inserir.append('|'.join(f))
            inserir.extend(linhas[i] for i in base[1:] if linhas[i][1:5] in ('0206', '0220'))
    saida_l = []
    for i, l in enumerate(novas):
        if i not in apagar:
            saida_l.append(l)
        if i == ultimo:
            saida_l.extend(inserir)
    if apagar or inserir:                                        # só reconta quando entra ou sai linha
        saida_l = _recontar(saida_l)
    corpo = _codifica(quebra.join(saida_l) + (quebra if final_vazio else ''), enc)
    if len(corpo) < 100 or not saida_l[0].startswith('|0000|') or not saida_l[-1].startswith('|9999|'):
        return {'erro': 'O arquivo corrigido não ficou completo; nada foi gravado.'}
    tmp = saida + '.gerando'
    with open(tmp, 'wb') as fh:
        fh.write(corpo)
        fh.flush()
        os.fsync(fh.fileno())
    if os.path.getsize(tmp) != len(corpo):
        os.remove(tmp)
        return {'erro': 'Falha ao gravar o arquivo corrigido; nada foi gravado.'}
    os.replace(tmp, saida)
    return {'ok': True, 'arquivo': saida, 'bytes': len(corpo), 'produtos': plano['produtos'], 'conflitos': plano['conflitos'],
            'itens': plano['itens'], 'cadastros_removidos': plano['cadastros_removidos'],
            'linhas_antes': len(linhas), 'linhas_depois': len(saida_l)}


def main_cli(argv):
    def opt(n, d=None):
        return argv[argv.index(n) + 1] if n in argv and argv.index(n) + 1 < len(argv) else d
    try:
        if opt('--saida'):
            res = corrigir(opt('--cliente'), opt('--dominio'), opt('--saida'))
        else:
            res = comparar(opt('--cliente'), opt('--dominio'))
    except Exception as e:
        import traceback
        res = {'erro': f'Falha ao processar os arquivos: {e}', 'detalhe': traceback.format_exc()[-1500:]}
    import os
    destino = opt('--json', 'analise_itens.json')
    with open(destino + '.tmp', 'w', encoding='utf-8') as f:
        json.dump(res, f, ensure_ascii=False)
    os.replace(destino + '.tmp', destino)
    return 0
