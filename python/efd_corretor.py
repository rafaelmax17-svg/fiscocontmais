# -*- coding: utf-8 -*-
"""
Corretor de EFD-Contribuições (admin) — corrige os erros de validação do PVA que são
mecânicos e registra CADA ação (antes → depois), separada por tipo de erro.

Conferido contra dois arquivos reais (C. C. de Aguiar / Lucro Presumido — 56 erros; Cacoal
/ Lucro Real — 204 erros), 02/10/2026. Princípios:
 - só corrige o que é determinístico; nunca inventa dado (ex.: CPF);
 - o que depende de decisão (natureza da receita fora da tabela) vira PENDÊNCIA;
 - todo registro incluído pelo sistema é descrito como tal no próprio arquivo e no relatório;
 - o PVA continua sendo o juiz final: revalide o arquivo corrigido.
"""
import html as _html
import re
from collections import Counter, defaultdict

try:
    from efd_tabelas_natureza_dados import TABELAS as _TABELAS_NATUREZA
except Exception:
    _TABELAS_NATUREZA = {}
_CST_PARA_TABELA = {'02': '4.3.10', '04': '4.3.10', '05': '4.3.12', '06': '4.3.13', '07': '4.3.14', '08': '4.3.15', '09': '4.3.16'}

# mesmos mapas do corretor do SPED Fiscal (fiscal_core.py), para tratar COD_NAT igual nos dois
_MAPA_COD_NAT_ACUMULADOR = {'1102': '6000', '2102': '6000', '1403': '6001', '2403': '6001', '1101': '6002', '2101': '6002'}
_MAPA_COD_NAT_POR_CFOP = {'1102': '100', '2102': '100', '1403': '103', '2403': '103', '1556': '7005', '2556': '7005',
                          '1407': '7005', '2407': '7005', '1653': '121', '2653': '121'}
_COD_NAT_NOVOS = {'7005': 'MATERIAL DE USO E CONSUMO'}
_CUMULATIVOS, _NAO_CUMULATIVOS = ('51', '52', '53', '54'), ('01', '02', '03', '04', '31', '32')

TITULOS = {
    'cpf': ('CPF inválido (registro 0150)', '#8b5cf6'),
    'c100': ('Total do C100 menor que a soma dos itens (PIS/COFINS)', '#0ea5e9'),
    'c175dup': ('C175 duplicado dentro da mesma NFC-e', '#e8632b'),
    'mdup': ('Apuração duplicada (M210/M610)', '#d4711a'),
    'msoma': ('M205/M605 diferente do M200/M600', '#0f6e56'),
    'natureza': ('Natureza da operação sem cadastro no 0400 (COD_NAT)', '#1f2a5a'),
    'm105': ('Base do crédito por natureza (M105/M505)', '#14b8a6'),
    'm410': ('Natureza da receita fora da tabela (M410/M810)', '#e23d4c'),
    'cta': ('Conta contábil em branco no detalhamento de ajuste (M115/M225/M515/M625)', '#7c3aed'),
    'cta_item': ('Conta contábil em branco nos itens de entrada (C170)', '#a855f7'),
    'cta_m400': ('Conta sintética na receita não tributada (M400/M800)', '#9333ea'),
    'c100sem': ('Documento sem item (C100 sem C170 · NFC-e sem C175)', '#b45309'),
    'a100sem': ('Nota de serviço tomado sem item (A100 sem A170)', '#0e7490'),
    'm225dup': ('Detalhamento da redução linear (M225/M625) repetido e controle de crédito (1100/1500) zerado', '#b45309'),
    'aliq_lc224': ('Alíquota de 10% (redução linear da LC 224) gravada no item: CST 06 na venda, 73 na compra', '#b45309'),
    'vlmerc': ('Valor da mercadoria do C100 menor que a soma dos itens/C175 (saída ou emissão própria)', '#2563eb'),
    'dev98': ('Devolução de venda com crédito e CST 98 (C170 · M105/M505 natureza 12)', '#0f766e'),
    'codrec': ('Código de receita do M205/M605 fora da tabela 4.4.1/4.4.2', '#4338ca'),
    'cst_ent': ('CST inválido em item de entrada (C170)', '#dc2626'),
    'cta_rec': ('Conta contábil em branco na receita (C175 · M400/M410 · M800/M810)', '#6d28d9'),
    'part_mun': ('Participante sem código do município (0150)', '#0891b2'),
    'avulsa': ('NF-e avulsa: CNPJ da chave diferente do participante (situação 08)', '#be123c'),
    'pf': ('Crédito de PIS/COFINS em compra de pessoa física', '#c2410c'),
    'extemp': ('Crédito extemporâneo (1101/1501 e notas extemporâneas)', '#b45309'),
    'r0900': ('Composição das receitas do período (0900)', '#047857'),
    'xml_itens': ('NF-e/NFC-e de saída sem item: itens e C175 incluídos pelos XMLs', '#047857'),
    'aliq_regime': ('Alíquota do CST 01 diferente do regime da empresa', '#b91c1c'),
    'apuracao': ('Apuração (M210/M610 · M400/M800) diferente dos documentos', '#9333ea'),
    'contadores': ('Contadores do arquivo (9900, x990, 9999)', '#6b7392'),
}


# ------------------------------------------------------------------ utilidades
def _num(s):
    s = (s or '').strip()
    if not s:
        return 0.0
    try:
        return float(s.replace('.', '').replace(',', '.'))
    except ValueError:
        return 0.0


def _fmt(v, casas=2):
    v = round(v + 0.0, casas)
    return f'{v:.{casas}f}'.replace('.', ',')


def _brl(v):
    return f'{(v or 0):,.2f}'.replace(',', '§').replace('.', ',').replace('§', '.')


def _esc(s):
    return _html.escape('' if s is None else str(s))


def _partes(txt):
    return txt[1:-1].split('|')


def _monta(partes):
    return '|' + '|'.join(partes) + '|'


def _reg(l):
    return l['txt'][1:5]


def _ler(texto):
    eol = '\r\n' if '\r\n' in texto else '\n'
    linhas = texto.split(eol)
    termina = bool(linhas) and linhas[-1] == ''
    if termina:
        linhas.pop()
    return [{'n': i + 1, 'txt': t, 'novo': False} for i, t in enumerate(linhas)], eol, termina


def _escrever(L, eol, termina):
    return eol.join(l['txt'] for l in L) + (eol if termina else '')


def _cpf_valido(c):
    c = re.sub(r'\D', '', c or '')
    if len(c) != 11 or len(set(c)) == 1:
        return False
    for n in (9, 10):
        s = sum(int(c[i]) * (n + 1 - i) for i in range(n))
        if (s * 10) % 11 % 10 != int(c[n]):
            return False
    return True


def _ultimo_dia(L):
    p = _partes(L[0]['txt']) if L and _reg(L[0]) == '0000' else []
    return p[6] if len(p) > 6 else ''


# ------------------------------------------------------------------ detectores (antes e depois usam os mesmos)
def det_cpf(L):
    out = []
    for i, l in enumerate(L):
        if _reg(l) != '0150':
            continue
        p = _partes(l['txt'])
        cpf = p[5].strip() if len(p) > 5 else ''
        if cpf and not _cpf_valido(cpf):
            cod = p[1]
            usos = [x['n'] for x in L if _reg(x) != '0150' and f'|{cod}|' in x['txt']]
            out.append({'i': i, 'cod': cod, 'nome': p[2], 'cpf': cpf, 'usos': usos})
    return out


def det_c100(L):
    out, estado = [], {'cur': None, 'acc': None}

    def fecha():
        cur, acc = estado['cur'], estado['acc']
        if cur is None:
            return
        p = _partes(L[cur]['txt'])
        for campo, pos, chave in (('VL_PIS', 25, 'pis'), ('VL_COFINS', 26, 'cof')):
            atual = _num(p[pos]) if len(p) > pos else 0.0
            if atual + 0.005 < acc[chave]:
                out.append({'i': cur, 'campo': campo, 'pos': pos, 'atual': atual, 'esperado': round(acc[chave], 2), 'num': p[7], 'chv': p[8]})
    for i, l in enumerate(L):
        r = _reg(l)
        if r == 'C100':
            fecha()
            estado['cur'], estado['acc'] = i, {'pis': 0.0, 'cof': 0.0}
        elif r == 'C170' and estado['cur'] is not None:
            p = _partes(l['txt'])
            if len(p) > 35:
                if p[24] not in ('05', '75'):
                    estado['acc']['pis'] += _num(p[29])
                if p[30] not in ('05', '75'):
                    estado['acc']['cof'] += _num(p[35])
        elif not r.startswith('C') and estado['cur'] is not None:
            fecha()
            estado['cur'] = None
    fecha()
    return out


def _chave_c175(p):
    # chave do PVA: CFOP, CST_PIS, ALIQ_PIS, CST_COFINS, ALIQ_COFINS, ALIQ_PIS_QUANT, ALIQ_COFINS_QUANT, COD_CTA
    return (p[1], p[4], _num(p[6]), p[10], _num(p[12]), _num(p[8]), _num(p[14]), p[16])


def det_c175dup(L):
    grupos, cur, vistos = [], None, {}

    def fecha():
        for idxs in vistos.values():
            if len(idxs) > 1:
                grupos.append({'c100': cur, 'idxs': idxs})
    for i, l in enumerate(L):
        r = _reg(l)
        if r == 'C100':
            fecha()
            cur = i
            vistos.clear()
        elif r == 'C175' and cur is not None:
            p = _partes(l['txt'])
            if len(p) > 16:
                vistos.setdefault(_chave_c175(p), []).append(i)
    fecha()
    return grupos


def _m2xx_grupos(L, reg):
    g = defaultdict(list)
    for i, l in enumerate(L):
        if _reg(l) == reg:
            p = _partes(l['txt'])
            g[(p[1], _num(p[7]), _num(p[9]))].append(i)
    return [{'reg': reg, 'chave': k, 'idxs': v} for k, v in g.items() if len(v) > 1]


def det_mdup(L):
    return _m2xx_grupos(L, 'M210') + _m2xx_grupos(L, 'M610')


def _somas_m205(L, reg205):
    s = defaultdict(float)
    for l in L:
        if _reg(l) == reg205:
            p = _partes(l['txt'])
            s[p[1]] += _num(p[3])
    return s


def det_msoma(L):
    out = []
    for trib, r200, r205 in (('PIS', 'M200', 'M205'), ('COFINS', 'M600', 'M605')):
        m = next((i for i, l in enumerate(L) if _reg(l) == r200), None)
        if m is None:
            continue
        p = _partes(L[m]['txt'])
        somas = _somas_m205(L, r205)
        for campo, pos in (('08', 7), ('12', 11)):
            ref = _num(p[pos])
            if abs(somas.get(campo, 0.0) - ref) > 0.005 and (campo in somas or ref):
                out.append({'trib': trib, 'r200': r200, 'r205': r205, 'campo': campo, 'm200': ref, 'm205': somas.get(campo, 0.0), 'i200': m})
    return out


def _cods_0400(L):
    return {_partes(l['txt'])[1] for l in L if _reg(l) == '0400'}


def det_natureza(L):
    cods = _cods_0400(L)
    return [{'i': i, 'cod': _partes(l['txt'])[11], 'cfop': _partes(l['txt'])[10], 'item': _partes(l['txt'])[2], 'descr': _partes(l['txt'])[3]}
            for i, l in enumerate(L)
            if _reg(l) == 'C170' and len(_partes(l['txt'])) > 35 and _partes(l['txt'])[11] and _partes(l['txt'])[11] not in cods]


def _onde_existe(cod):
    return [f"{t} (CST {'/'.join(v['csts'])})" for t, v in _TABELAS_NATUREZA.items() if cod in v['itens']]


def det_m410(L):
    out, cst = [], ''
    for i, l in enumerate(L):
        r = _reg(l)
        if r in ('M400', 'M800'):
            cst = _partes(l['txt'])[1]
        elif r in ('M410', 'M810'):
            p = _partes(l['txt'])
            tab = _CST_PARA_TABELA.get(cst.zfill(2))
            if tab and tab in _TABELAS_NATUREZA and p[1] not in _TABELAS_NATUREZA[tab]['itens']:
                out.append({'i': i, 'reg': r, 'cst': cst, 'nat': p[1], 'valor': _num(p[2]), 'tabela': tab, 'existe_em': _onde_existe(p[1])})
    return out


def _esperados_contadores(L):
    corpo = [l for l in L if not _reg(l).startswith('9')]
    cont = Counter(_reg(l) for l in corpo)
    por_bloco = Counter(_reg(l)[0] for l in corpo)
    return cont, por_bloco


def det_contadores(L):
    cont, por_bloco = _esperados_contadores(L)
    out = []
    for l in L:
        r = _reg(l)
        p = _partes(l['txt'])
        if r.endswith('990') and not r.startswith('9') and len(p) > 1 and int(_num(p[1])) != por_bloco.get(r[0], 0):
            out.append({'reg': r, 'antes': int(_num(p[1])), 'depois': por_bloco.get(r[0], 0)})
        elif r == '9900' and len(p) > 2 and p[1] in cont and int(_num(p[2])) != cont[p[1]]:
            out.append({'reg': '9900 ' + p[1], 'antes': int(_num(p[2])), 'depois': cont[p[1]]})
    return out


def det_atencao_aliquota(L):
    """Linhas C175 (CST 01) com PIS/COFINS lançado diferente de base × alíquota declarada — sinal de tributação
    calculada por outra alíquota (ex.: 1,65%/7,6% em empresa com 0,65%/3%). Só informa, não altera."""
    out, cur, oper = [], None, None
    for i, l in enumerate(L):
        r = _reg(l)
        if r == 'C100':
            cur, oper = i, _partes(l['txt'])[1]
        elif r == 'C175' and oper == '1':
            p = _partes(l['txt'])
            if len(p) > 16 and p[4] == '01':
                bc, aq, pis, bcc, aqc, cof = _num(p[5]), _num(p[6]), _num(p[9]), _num(p[11]), _num(p[12]), _num(p[15])
                esp_p, esp_c = round(bc * aq / 100, 2), round(bcc * aqc / 100, 2)
                if abs(pis - esp_p) > 0.011 or abs(cof - esp_c) > 0.011:
                    out.append({'n': l['n'], 'bc': bc, 'aq': aq, 'pis': pis, 'esp_p': esp_p, 'aqc': aqc, 'cof': cof, 'esp_c': esp_c})
    return out


# ------------------------------------------------------------------ correções
def _fix_cpf(L, acoes, pend, ctx):
    remover = set()
    for f in det_cpf(L):
        if f['usos']:
            por_reg = Counter(_reg(next(x for x in L if x['n'] == n)) for n in f['usos'])
            uso = ', '.join(f'{q} × {r}' for r, q in por_reg.most_common())
            pend.append({'cat': 'cpf', 'linha': L[f['i']]['n'], 'titulo': f"CPF inválido ({f['cpf']}) no participante {f['cod']} — {f['nome']}",
                         'detalhe': f"O participante é usado em {len(f['usos'])} registro(s) ({uso}; ex.: linhas {', '.join(map(str, f['usos'][:5]))}), por isso não pode ser removido. "
                                    f"O sistema não inventa CPF: informe o CPF correto no cadastro do cliente (Domínio) e gere o SPED de novo.",
                         'usos': len(f['usos'])})
            continue
        remover.add(f['i'])
        acoes.append({'cat': 'cpf', 'tipo': 'removido', 'linha': L[f['i']]['n'], 'registro': '0150', 'antes': L[f['i']]['txt'], 'depois': '(registro removido)',
                      'motivo': f"CPF {f['cpf']} é inválido e o participante {f['cod']} não é usado em nenhum documento.", 'cod': f['cod'], 'nome': f['nome'], 'cpf': f['cpf']})
    return [l for i, l in enumerate(L) if i not in remover]


def _fix_c100(L, acoes, pend, ctx):
    for f in det_c100(L):
        l = L[f['i']]
        p = _partes(l['txt'])
        antes = l['txt']
        p[f['pos']] = _fmt(f['esperado'])
        l['txt'] = _monta(p)
        acoes.append({'cat': 'c100', 'tipo': 'alterado', 'linha': l['n'], 'registro': 'C100', 'antes': antes, 'depois': l['txt'],
                      'motivo': f"{f['campo']} do C100 estava menor que a soma dos itens (CST ≠ 05/75): passou de {_brl(f['atual'])} para {_brl(f['esperado'])}.",
                      'num': f['num'], 'chv': f['chv'], 'campo': f['campo'], 'v_antes': f['atual'], 'v_depois': f['esperado']})
    return L


def _fix_c175dup(L, acoes, pend, ctx):
    remover = set()
    for g in det_c175dup(L):
        idxs = g['idxs']
        ps = [_partes(L[i]['txt']) for i in idxs]
        base = list(ps[0])
        soma = lambda k: sum(_num(p[k]) for p in ps)
        for k in (2, 3, 5, 9, 11, 15):                      # VL_OPR, VL_DESC, BC PIS, VL_PIS, BC COFINS, VL_COFINS
            base[k] = _fmt(soma(k))
        for k in (7, 13):                                   # quantidades (só se informadas)
            if any(p[k].strip() for p in ps):
                base[k] = _fmt(soma(k), 3)
        antes = [L[i]['txt'] for i in idxs]
        novo = _monta(base)
        L[idxs[0]]['txt'] = novo
        remover.update(idxs[1:])
        c100 = _partes(L[g['c100']]['txt'])
        acoes.append({'cat': 'c175dup', 'tipo': 'agrupado', 'linha': [L[i]['n'] for i in idxs], 'registro': 'C175', 'antes': antes, 'depois': novo,
                      'motivo': f"{len(idxs)} linhas C175 com a mesma chave (CFOP {ps[0][1]}, CST {ps[0][4]}, alíquotas {ps[0][6]}/{ps[0][12]}) viraram uma, somando os valores.",
                      'doc': c100[7], 'c100_linha': L[g['c100']]['n'], 'cfop': ps[0][1], 'cst': ps[0][4],
                      'op': [_num(p[2]) for p in ps], 'pis': [_num(p[9]) for p in ps], 'cof': [_num(p[15]) for p in ps],
                      'op_dep': _num(base[2]), 'pis_dep': _num(base[9]), 'cof_dep': _num(base[15])})
    return [l for i, l in enumerate(L) if i not in remover]


# (removido: não usado)


def _ajustes_do_grupo(L, ultimo_idx, r220):
    r225 = 'M225' if r220 == 'M220' else 'M625'
    ac = rd = 0.0
    j = ultimo_idx + 1
    while j < len(L) and _reg(L[j]) in (r220, r225):
        if _reg(L[j]) == r220:
            p = _partes(L[j]['txt'])
            if p[1] == '1':
                ac += _num(p[2])
            else:
                rd += _num(p[2])
        j += 1
    return round(ac, 2), round(rd, 2)


def _fix_mdup(L, acoes, pend, ctx):
    remover = set()
    for g in det_mdup(L):
        reg, idxs = g['reg'], g['idxs']
        r220 = 'M220' if reg == 'M210' else 'M620'
        ps = [_partes(L[i]['txt']) for i in idxs]
        mesma_base = all(p[2:8] == ps[0][2:8] and p[10] == ps[0][10] for p in ps)
        ac, rd = _ajustes_do_grupo(L, idxs[-1], r220)
        corretas = [k for k, p in enumerate(ps) if abs(_num(p[11]) - ac) < 0.005 and abs(_num(p[12]) - rd) < 0.005]
        if not mesma_base or len(corretas) != 1:
            pend.append({'cat': 'mdup', 'qtd': len(idxs), 'linha': L[idxs[0]]['n'], 'titulo': f'{reg} duplicado (COD_CONT {g["chave"][0]})',
                         'detalhe': 'As linhas não são iguais na base ou nenhuma bate com os ajustes lançados: revisão manual.'})
            continue
        manter = corretas[0]
        for k, i in enumerate(idxs):
            if k != manter:
                remover.add(i)
                acoes.append({'cat': 'mdup', 'tipo': 'removido', 'linha': L[i]['n'], 'registro': reg, 'antes': L[i]['txt'], 'depois': '(registro removido)',
                              'motivo': f"Duplicado do {reg} da linha {L[idxs[manter]]['n']}: mesma base, mas sem os ajustes ({r220}: acréscimos {_brl(ac)} / reduções {_brl(rd)}) que estão na linha mantida.",
                              'mantida': L[idxs[manter]]['n'], 'v_per_removida': _num(ps[k][15]), 'v_per_mantida': _num(ps[manter][15]), 'cod': g['chave'][0]})
    ctx['mdup_removidos'] = len(remover)
    return [l for i, l in enumerate(L) if i not in remover]


def _recalc_m200(L, trib, ctx, motivo):
    r200, r210 = ('M200', 'M210') if trib == 'PIS' else ('M600', 'M610')
    m = next((i for i, l in enumerate(L) if _reg(l) == r200), None)
    if m is None:
        return
    p = _partes(L[m]['txt'])
    linhas210 = [_partes(l['txt']) for l in L if _reg(l) == r210]
    nc_l = [x for x in linhas210 if x[1] in _NAO_CUMULATIVOS]
    cum_l = [x for x in linhas210 if x[1] in _CUMULATIVOS]
    novo = list(p)
    if nc_l:                                  # só recalcula a parte que tem apuração (M210/M610) correspondente
        novo[1] = _fmt(sum(_num(x[15]) for x in nc_l))
        novo[4] = _fmt(_num(novo[1]) - _num(novo[2]) - _num(novo[3]))
        novo[7] = _fmt(_num(novo[4]) - _num(novo[5]) - _num(novo[6]))
    if cum_l:
        novo[8] = _fmt(sum(_num(x[15]) for x in cum_l))
        novo[11] = _fmt(_num(novo[8]) - _num(novo[9]) - _num(novo[10]))
    novo[12] = _fmt(_num(novo[7]) + _num(novo[11]))
    if [_num(x) for x in novo[1:]] == [_num(x) for x in p[1:]]:
        return
    antes = L[m]['txt']
    L[m]['txt'] = _monta(novo)
    nomes = ['', 'VL_TOT_CONT_NC_PER', 'VL_TOT_CRED_DESC', 'VL_TOT_CRED_DESC_ANT', 'VL_TOT_CONT_NC_DEV', 'VL_RET_NC', 'VL_OUT_DED_NC', 'VL_CONT_NC_REC',
             'VL_TOT_CONT_CUM_PER', 'VL_RET_CUM', 'VL_OUT_DED_CUM', 'VL_CONT_CUM_REC', 'VL_TOT_CONT_REC']
    campos = [{'campo': nomes[k], 'antes': _num(p[k]), 'depois': _num(novo[k])} for k in range(1, 13) if _num(p[k]) != _num(novo[k])]
    ctx.setdefault('recalc', []).append({'trib': trib, 'registro': r200, 'linha': L[m]['n'], 'campos': campos, 'antes': antes, 'depois': L[m]['txt'], 'motivo': motivo})


def _fix_msoma(L, acoes, pend, ctx):
    if ctx.get('mdup_removidos'):
        for trib in ('PIS', 'COFINS'):
            _recalc_m200(L, trib, ctx, 'Recalculado a partir do M210/M610 depois de remover a apuração duplicada.')
    for trib, campo in [(f['trib'], f['campo']) for f in det_msoma(L)]:
        f = next((x for x in det_msoma(L) if x['trib'] == trib and x['campo'] == campo), None)
        if f is None:
            continue
        r210, r220 = ('M210', 'M220') if trib == 'PIS' else ('M610', 'M620')
        codigos = _CUMULATIVOS if campo == '12' else _NAO_CUMULATIVOS
        alvos = [i for i, l in enumerate(L) if _reg(l) == r210 and _partes(l['txt'])[1] in codigos]
        if len(alvos) != 1:
            pend.append({'cat': 'msoma', 'linha': L[f['i200']]['n'], 'titulo': f"{f['r205']} ({trib}) difere de {f['r200']}",
                         'detalhe': f"{f['r205']} soma {_brl(f['m205'])} e {f['r200']} traz {_brl(f['m200'])}, mas não há um único {r210} para receber o ajuste automático."})
            continue
        i = alvos[0]
        dif = round(f['m205'] - f['m200'], 2)
        ind = '1' if dif > 0 else '0'
        valor = abs(dif)
        p = _partes(L[i]['txt'])
        antes_m = L[i]['txt']
        if ind == '1':
            p[11] = _fmt(_num(p[11]) + valor)
        else:
            p[12] = _fmt(_num(p[12]) + valor)
        p[15] = _fmt(_num(p[15]) + dif)
        L[i]['txt'] = _monta(p)
        fim_dt = _ultimo_dia(L)
        descr = (f"Ajuste incluido pelo FiscoCont+ ({ctx['hoje']}): diferenca entre o {f['r205']} ({_brl(f['m205'])}) e a apuracao do {r210} ({_brl(f['m200'])})")
        novo_rec = _monta([r220, ind, _fmt(valor), '06', '', descr, fim_dt])
        j = i + 1
        while j < len(L) and _reg(L[j]) in (r220, 'M225' if r220 == 'M220' else 'M625', 'M211', 'M230'):
            j += 1
        L.insert(j, {'n': None, 'txt': novo_rec, 'novo': True})
        ctx['ajustes'].append({'tributo': trib, 'registro': r220, 'ind': ind, 'valor': valor, 'cod': '06', 'descr': descr, 'dt': fim_dt, 'texto': novo_rec,
                               'pai': r210, 'pai_linha': L[i]['n'], 'campo': f"VL_CONT_{'CUM' if campo == '12' else 'NC'}_REC",
                               'm200': f['m200'], 'm205': f['m205'], 'pai_antes': antes_m, 'pai_depois': L[i]['txt']})
        acoes.append({'cat': 'msoma', 'tipo': 'incluido', 'linha': None, 'registro': r220, 'antes': '(não existia)', 'depois': novo_rec,
                      'motivo': f"{f['r205']} ({trib}) soma {_brl(f['m205'])} e a apuração do {r210} dava {_brl(f['m200'])}: incluído ajuste de {'acréscimo' if ind == '1' else 'redução'} de {_brl(valor)} (código 06) no {r220}.",
                      'trib': trib, 'm200': f['m200'], 'm205': f['m205'], 'valor': valor, 'ind': ind})
        acoes.append({'cat': 'msoma', 'tipo': 'alterado', 'linha': L[i]['n'], 'registro': r210, 'antes': antes_m, 'depois': L[i]['txt'],
                      'motivo': f"{r210}: ajuste de {'acréscimo' if ind == '1' else 'redução'} e contribuição do período atualizados com o ajuste incluído.", 'trib': trib})
    for trib in ('PIS', 'COFINS'):
        _recalc_m200(L, trib, ctx, 'Recalculado a partir do M210/M610 depois do ajuste incluído.' if ctx['ajustes'] else 'Recalculado a partir do M210/M610.')
    return L


# ------------------------------------------------------------------ COD_CTA em branco no detalhamento dos ajustes
# M115/M225/M515/M625: REG, DET_VALOR_AJ, CST, DET_BC, DET_ALIQ, DT_OPER_AJ, DESC_AJ, COD_CTA (p[7]), INFO_COMPL.
# O PVA exige a conta analítica cadastrada no 0500 (Guia Prático da EFD-Contribuições, registros M225/M625).
_REG_DET_AJ = ('M115', 'M225', 'M515', 'M625')


def _contas_0500(L):
    out = {}
    for l in L:
        if _reg(l) == '0500':
            p = _partes(l['txt'])
            if len(p) > 6:
                out[p[5].strip()] = {'nome': p[6].strip(), 'analitica': p[3].strip().upper() == 'A'}
    return out


def det_cta(L):
    out = []
    for i, l in enumerate(L):
        if _reg(l) in _REG_DET_AJ:
            p = _partes(l['txt'])
            if len(p) > 7 and not p[7].strip():
                out.append({'i': i, 'reg': p[0], 'cst': p[2], 'valor': _num(p[1]), 'desc': p[6]})
    return out


def _contas_por_chave(L):
    """chave da NF-e -> {CST: {COD_CTA}} a partir do C170 (PIS e COFINS) e do C175."""
    m, chave = defaultdict(lambda: defaultdict(set)), None
    for l in L:
        r = _reg(l)
        p = _partes(l['txt'])
        if r == 'C100':
            chave = p[8].strip() if len(p) > 8 else None
        elif r == 'C170' and chave and len(p) > 36 and p[36].strip():
            m[chave][p[24]].add(p[36].strip())
            m[chave][p[30]].add(p[36].strip())
        elif r == 'C175' and chave and len(p) > 16 and p[16].strip():
            m[chave][p[4]].add(p[16].strip())
            m[chave][p[10]].add(p[16].strip())
        elif r[0] != 'C':
            chave = None
    return m


def _fix_cta(L, acoes, pend, ctx):
    achados = det_cta(L)
    if not achados:
        return L
    contas = _contas_0500(L)
    analiticas = {k for k, v in contas.items() if v['analitica']}
    por_chave = _contas_por_chave(L)
    usadas = {_partes(l['txt'])[7].strip() for l in L if _reg(l) in _REG_DET_AJ and len(_partes(l['txt'])) > 7} - {''}
    unica_usada = next(iter(usadas)) if len(usadas) == 1 and usadas <= analiticas else None
    informada = (ctx.get('conta_ajuste') or '').strip()
    if informada and informada not in analiticas:
        pend.append({'cat': 'cta', 'qtd': 0, 'linha': L[achados[0]['i']]['n'],
                     'titulo': f'A conta {informada} não está cadastrada como analítica no 0500',
                     'detalhe': 'Cadastre a conta no plano de contas (registro 0500) no sistema de origem e gere o arquivo de novo, ou informe outra conta.'})
        informada = ''
    for f in achados:
        chaves = re.findall(r'\d{44}', f['desc'] or '')
        conta, regra = None, ''
        cand = set()
        for ch in chaves:
            cand |= por_chave.get(ch, {}).get(f['cst'], set())
        cand &= analiticas
        if len(cand) == 1:
            conta, regra = next(iter(cand)), 'conta dos itens da nota da chave informada no ajuste (mesmo CST)'
        elif unica_usada:
            conta, regra = unica_usada, 'mesma conta dos outros detalhamentos de ajuste do arquivo'
        elif informada:
            conta, regra = informada, 'conta informada na tela do Corretor'
        if not conta:
            lista = ', '.join(f'{k} ({contas[k]["nome"]})' for k in sorted(analiticas)[:10]) or 'nenhuma conta analítica no 0500'
            pend.append({'cat': 'cta', 'linha': L[f['i']]['n'], 'titulo': f"{f['reg']} sem conta contábil (CST {f['cst']}, R$ {_brl(f['valor'])})",
                         'detalhe': f'Não dá para saber a conta pelo arquivo. Informe a conta no campo "Conta dos ajustes" e corrija de novo. Contas analíticas do 0500: {lista}.'})
            continue
        p = _partes(L[f['i']]['txt'])
        antes = L[f['i']]['txt']
        p[7] = conta
        L[f['i']]['txt'] = _monta(p)
        acoes.append({'cat': 'cta', 'tipo': 'alterado', 'linha': L[f['i']]['n'], 'registro': f['reg'], 'antes': antes, 'depois': L[f['i']]['txt'],
                      'motivo': f'COD_CTA em branco: preenchido com {conta} ({contas[conta]["nome"]}) — {regra}.',
                      'cst': f['cst'], 'valor': f['valor'], 'conta': conta, 'nome_conta': contas[conta]['nome'], 'regra': regra})
    return L


# ------------------------------------------------------------------ COD_CTA em branco nos itens de ENTRADA (C170)
# C170: REG, NUM_ITEM, COD_ITEM, DESCR_COMPL, QTD, UNID, VL_ITEM, VL_DESC, IND_MOV, CST_ICMS, CFOP (p[10]) … COD_CTA (p[36]).
# Regra do escritório (Rafael, 26/10/2026): uso e consumo (CFOP 1556, 1407, 2556, 2407) → conta 359; demais entradas → 55.
# As contas vêm da tela (podem ser trocadas) e só são usadas se forem analíticas no 0500.
CFOP_USO_CONSUMO = ('1556', '1407', '2556', '2407')


def det_cta_item(L):
    out, ind_oper = [], None
    for i, l in enumerate(L):
        r = _reg(l)
        if r == 'C100':
            p = _partes(l['txt'])
            ind_oper = p[1] if len(p) > 1 else None
        elif r == 'C170' and ind_oper == '0':
            p = _partes(l['txt'])
            if len(p) > 36 and not p[36].strip():
                out.append({'i': i, 'cfop': p[10].strip(), 'item': p[2].strip(), 'valor': _num(p[6])})
        elif r[0] != 'C':
            ind_oper = None
    return out


# Plano de contas do escritório (Domínio) para as contas que o Corretor usa nos itens de entrada. Quando a opção
# "Incluir a conta no 0500" está marcada e a conta não existe no 0500 do arquivo, o 0500 é incluído com estes dados
# (iguais aos 0500 que o Domínio gera — ex.: |0500|...|01|A|5|55|MERCADORIAS PARA REVENDA|1.01.03.01.01||).
# Conta fora desta lista não é inventada: continua pendência.
PLANO_CONTAS_ENTRADA = {
    '55': {'nat': '01', 'nivel': '5', 'nome': 'MERCADORIAS PARA REVENDA', 'ref': '1.01.03.01.01'},
    '359': {'nat': '04', 'nivel': '5', 'nome': 'MATERIAL DE ESCRITÓRIO', 'ref': '3.01.01.09.01.99'},
}


def _fix_0500(L, acoes, pend, ctx):
    """Inclui no 0500 a conta de entradas / uso e consumo que vai ser usada nos C170 sem conta e ainda não existe."""
    if not ctx.get('incluir_0500'):
        return L
    achados = det_cta_item(L)
    if not achados:
        return L
    contas = _contas_0500(L)
    usadas = []
    if any(f['cfop'] in CFOP_USO_CONSUMO for f in achados):
        usadas.append((ctx.get('conta_uso') or '').strip())
    if any(f['cfop'] not in CFOP_USO_CONSUMO for f in achados):
        usadas.append((ctx.get('conta_entrada') or '').strip())
    p0 = _partes(L[0]['txt']) if L and _reg(L[0]) == '0000' else []
    dt = p0[5] if len(p0) > 5 and len(p0[5]) == 8 else ''
    for conta in [c for c in dict.fromkeys(usadas) if c]:
        if conta in contas:
            continue                                   # já existe (se for sintética, a pendência sai no _fix_cta_itens)
        pl = PLANO_CONTAS_ENTRADA.get(conta)
        if not pl or not dt:
            continue
        rec = _monta(['0500', dt, pl['nat'], 'A', pl['nivel'], conta, pl['nome'], pl['ref'], ''])
        # posição: depois do último 0500; sem 0500, antes do 0600/0900/0990 (ordem do bloco 0 do leiaute)
        ult = [i for i, l in enumerate(L) if _reg(l) == '0500']
        if ult:
            j = ult[-1] + 1
        else:
            j = next((i for i, l in enumerate(L) if _reg(l) in ('0600', '0900', '0990')), None)
            if j is None:
                continue
        L.insert(j, {'n': None, 'txt': rec, 'novo': True})
        acoes.append({'cat': 'cta_item', 'tipo': 'incluido', 'linha': None, 'registro': '0500', 'antes': '(não existia)', 'depois': rec,
                      'motivo': f'Conta {conta} ({pl["nome"]}) incluída no 0500 (plano de contas do escritório), para os itens de entrada sem conta.',
                      'cfop': '', 'valor': 0, 'conta': conta, 'nome_conta': pl['nome'], 'regra': 'inclusão no 0500'})
    return L


def _fix_cta_itens(L, acoes, pend, ctx):
    achados = det_cta_item(L)
    if not achados:
        return L
    contas = _contas_0500(L)
    analit = {k for k, v in contas.items() if v['analitica']}
    uso, outras = (ctx.get('conta_uso') or '').strip(), (ctx.get('conta_entrada') or '').strip()
    faltou = set()
    for f in achados:
        eh_uso = f['cfop'] in CFOP_USO_CONSUMO
        conta = uso if eh_uso else outras
        if not conta or conta not in analit:
            faltou.add((conta, eh_uso))
            continue
        p = _partes(L[f['i']]['txt'])
        antes = L[f['i']]['txt']
        p[36] = conta
        L[f['i']]['txt'] = _monta(p)
        regra = 'uso e consumo (CFOP 1556/1407/2556/2407)' if eh_uso else 'demais entradas'
        acoes.append({'cat': 'cta_item', 'tipo': 'alterado', 'linha': L[f['i']]['n'], 'registro': 'C170', 'antes': antes, 'depois': L[f['i']]['txt'],
                      'motivo': f"COD_CTA em branco no item de entrada (CFOP {f['cfop']}): preenchido com {conta} ({contas[conta]['nome']}) — regra do escritório para {regra}.",
                      'cfop': f['cfop'], 'valor': f['valor'], 'conta': conta, 'nome_conta': contas[conta]['nome'], 'regra': regra})
    for conta, eh_uso in sorted(faltou, key=lambda x: (x[0] or '', x[1])):
        qtd = sum(1 for f in achados if (f['cfop'] in CFOP_USO_CONSUMO) == eh_uso)
        tipo = 'uso e consumo (CFOP 1556/1407/2556/2407)' if eh_uso else 'demais entradas'
        pend.append({'cat': 'cta_item', 'qtd': qtd, 'linha': L[achados[0]['i']]['n'],
                     'titulo': f'{qtd} item(ns) de {tipo} sem conta contábil',
                     'detalhe': (f'A conta {conta} não está cadastrada como analítica no 0500 deste arquivo.' if conta else 'Nenhuma conta informada na tela.')
                     + (' Marque “Incluir a conta no 0500” na tela (vale para as contas 55 e 359 do plano do escritório) ou informe a conta certa e corrija de novo.'
                            if conta in PLANO_CONTAS_ENTRADA and not ctx.get('incluir_0500') else ' Informe a conta certa na tela do Corretor e corrija de novo.')})
    return L


# ------------------------------------------------------------------ M400/M800 com conta sintética
# M400/M800: REG, CST, VL_TOT_REC, COD_CTA (p[3]), DESC_COMPL. A conta precisa ser analítica no 0500 (PVA).
def det_cta_m400(L):
    contas = _contas_0500(L)
    out = []
    for i, l in enumerate(L):
        if _reg(l) in ('M400', 'M800'):
            p = _partes(l['txt'])
            c = p[3].strip() if len(p) > 3 else ''
            if c and not contas.get(c, {}).get('analitica'):
                out.append({'i': i, 'reg': p[0], 'cst': p[1], 'conta': c})
    return out


def _fix_cta_m400(L, acoes, pend, ctx):
    achados = det_cta_m400(L)
    if not achados:
        return L
    contas = _contas_0500(L)
    for f in achados:
        filho = 'M410' if f['reg'] == 'M400' else 'M810'
        usadas = set()
        for l in L[f['i'] + 1:]:
            r = _reg(l)
            if r != filho:
                break
            p = _partes(l['txt'])
            if len(p) > 3 and p[3].strip():
                usadas.add(p[3].strip())
        usadas = {c for c in usadas if contas.get(c, {}).get('analitica')}
        if len(usadas) != 1:
            pend.append({'cat': 'cta_m400', 'linha': L[f['i']]['n'], 'titulo': f"{f['reg']} (CST {f['cst']}) com a conta {f['conta']}, que é sintética no 0500",
                         'detalhe': 'Os detalhamentos (M410/M810) não mostram uma conta analítica única. Informe a conta analítica certa no sistema de origem.'})
            continue
        conta = next(iter(usadas))
        p = _partes(L[f['i']]['txt'])
        antes = L[f['i']]['txt']
        p[3] = conta
        L[f['i']]['txt'] = _monta(p)
        acoes.append({'cat': 'cta_m400', 'tipo': 'alterado', 'linha': L[f['i']]['n'], 'registro': f['reg'], 'antes': antes, 'depois': L[f['i']]['txt'],
                      'motivo': f"A conta {f['conta']} ({contas.get(f['conta'], {}).get('nome', '')}) é sintética no 0500; trocada pela conta analítica {conta} ({contas[conta]['nome']}), a mesma dos detalhamentos {filho}.",
                      'conta': conta, 'nome_conta': contas[conta]['nome'], 'regra': f'mesma conta dos {filho}'})
    return L


# ------------------------------------------------------------------ C100 sem C170 (só aponta: não cria item sozinho)
def det_c100sem(L):
    out = []
    for i, l in enumerate(L):
        if _reg(l) != 'C100':
            continue
        p = _partes(l['txt'])
        if len(p) > 5 and p[5] in ('02', '03', '04', '05'):         # cancelada, denegada, inutilizada
            continue
        tem = False
        for l2 in L[i + 1:]:
            r = _reg(l2)
            if r == 'C170' or r == 'C175':
                tem = True
                break
            if r == 'C100' or r[0] != 'C':
                break
        if not tem:
            out.append({'i': i, 'oper': p[1], 'emit': p[2], 'part': p[3], 'mod': p[4], 'num': p[7], 'chave': p[8], 'data': p[9], 'valor': _num(p[11])})
    return out


COD_ITEM_SEM = 'DOCSEMITEM'

# Serviço tomado (bloco A) — padrão do escritório, igual ao lançado no PVA (decisão do Rafael, 06/11/2026):
#   0200 |0200|SERV|SERVIÇOS|||||09||||| (tipo 09 = serviços)
#   0500 |0500|01012005|04|A|5|362|SERVIÇOS PRESTADOS POR TERCEIROS||| (resultado, analítica, nível 5)
#   A170 item 1 · SERV · valor do documento · origem 0 (mercado interno) · CST PIS/COFINS 73 (aquisição a alíquota zero) · conta 362
COD_ITEM_SERV = 'SERV'
REG_0200_SERV = ['0200', 'SERV', 'SERVIÇOS', '', '', '', '09', '', '', '', '', '']
CONTA_SERV = '362'
REG_0500_SERV = ['0500', '01012005', '04', 'A', '5', '362', 'SERVIÇOS PRESTADOS POR TERCEIROS', '', '']
CST_SERV_TOMADO = '73'


CST_ENTRADA_OK = {f'{n:02d}' for n in list(range(50, 67)) + list(range(70, 76))} | {'98', '99'}
CST_VALIDOS = CST_ENTRADA_OK | {f'{n:02d}' for n in range(1, 10)} | {'49'}


def _blocos_c100(L):
    """(índice do C100, partes do C100, [índices dos C170])."""
    out, cur = [], None
    for i, l in enumerate(L):
        r = _reg(l)
        if r == 'C100':
            cur = (i, _partes(l['txt']), [])
            out.append(cur)
        elif r == 'C170' and cur:
            cur[2].append(i)
        elif r and r[0] != 'C':
            cur = None
    return out


def det_vlmerc(L):
    """VL_MERC do C100 menor que a soma dos itens: C170 (VL_ITEM) ou, na NFC-e, C175 (VL_OPR) — regra do PVA
    "O valor do campo deve ser maior ou igual à soma dos valores das operações (VL_OPR) dos Registros C175" (2.6.6)."""
    out, c175 = [], {}
    cur = None
    for i, l in enumerate(L):
        r = _reg(l)
        if r == 'C100':
            cur = i
        elif r == 'C175' and cur is not None:
            c175[cur] = c175.get(cur, 0.0) + _num(_partes(l['txt'])[2])
        elif r and r[0] != 'C':
            cur = None
    for i, pc, its in _blocos_c100(L):
        if (pc[1] != '1' and pc[2] != '0') or pc[5] in ('02', '03', '04', '05'):   # saída ou emissão própria
            continue
        if its:
            soma = round(sum(_num(_partes(L[j]['txt'])[6]) for j in its), 2)
        elif i in c175:
            soma = round(c175[i], 2)
        else:
            continue
        if _num(pc[15]) + 0.009 < soma:
            out.append({'i': i, 'num': pc[7], 'soma': soma, 'merc': _num(pc[15]), 'doc': _num(pc[11]), 'mod': pc[4]})
    return out


def _fix_vlmerc(L, acoes, pend, ctx):
    """NF-e de saída (ou de emissão própria) com VL_MERC menor que a soma dos itens (o PVA exige >=). Acontece com nota que vem do sistema de origem
    com a mercadoria zerada. VL_MERC passa a ser a soma dos itens; o total do documento não muda."""
    for f in det_vlmerc(L):
        pc = _partes(L[f['i']]['txt'])
        antes = L[f['i']]['txt']
        pc[15] = _fmt(f['soma'])
        L[f['i']]['txt'] = _monta(pc)
        acoes.append({'cat': 'vlmerc', 'tipo': 'alterado', 'linha': L[f['i']]['n'], 'registro': 'C100', 'antes': antes, 'depois': L[f['i']]['txt'],
                      'motivo': f"{'NFC-e' if f.get('mod') == '65' else 'NF-e'} {f['num']}: VL_MERC de R$ {_brl(f['merc'])} para R$ {_brl(f['soma'])} "
                                f"({'soma dos C175' if f.get('mod') == '65' else 'soma dos itens'}). Total do documento mantido (R$ {_brl(f['doc'])})."})
    return L


_CFOP_SEM_CREDITO = {'556': 'uso e consumo', '407': 'uso e consumo com ST', '653': 'combustível/lubrificante para consumo'}


def det_cst_ent(L):
    out = []
    for i, pc, its in _blocos_c100(L):
        if pc[1] != '0':
            continue
        for j in its:
            q = _partes(L[j]['txt'])
            if len(q) > 30 and (q[24] not in CST_ENTRADA_OK or q[30] not in CST_ENTRADA_OK):
                out.append({'i': j, 'num': pc[7], 'cfop': q[10], 'cst_pis': q[24], 'cst_cof': q[30]})
    return out


def _fix_cst_ent(L, acoes, pend, ctx):
    """Item de ENTRADA com CST que não é de entrada (ex.: "00", que nem existe na tabela). CFOP de "outras entradas"
    (x9xx: comodato, remessa, retorno, brinde, amostra…) → CST 98 (outras operações de entrada), sem base nem crédito.
    Uso e consumo (x.556, x.407) e combustível/lubrificante para consumo (x.653) → CST 70 (aquisição sem direito a
    crédito), sem base nem crédito — regra do escritório (Rafael, 10/11/2026).
    Outro CFOP → pendência: pode ser entrada com direito a crédito, o CST depende da nota."""
    for f in det_cst_ent(L):
        q = _partes(L[f['i']]['txt'])
        if f['cfop'][:1] in ('1', '2', '3') and f['cfop'][1:] in _CFOP_SEM_CREDITO:
            antes = L[f['i']]['txt']
            _zera_pis_cofins(q, '70')
            L[f['i']]['txt'] = _monta(q)
            acoes.append({'cat': 'cst_ent', 'tipo': 'alterado', 'linha': L[f['i']]['n'], 'registro': 'C170', 'antes': antes, 'depois': L[f['i']]['txt'],
                          'motivo': f"NF {f['num']}, CFOP {f['cfop']} ({_CFOP_SEM_CREDITO[f['cfop'][1:]]}): CST {f['cst_pis']}/{f['cst_cof']} não é de entrada → 70 (aquisição sem direito a crédito), sem base e sem crédito."})
        elif f['cfop'][:1] in ('1', '2', '3') and f['cfop'][1:2] == '9':
            antes = L[f['i']]['txt']
            for k in (24, 30):                       # CST PIS / CST COFINS
                if q[k] not in CST_ENTRADA_OK:
                    q[k] = '98'
            for k in (25, 29, 31, 35):               # bases e valores
                q[k] = '0,00'
            for k in (26, 32):                       # alíquotas
                q[k] = '0,0000'
            for k in (27, 28, 33, 34):               # quantidade e alíquota em reais
                q[k] = ''
            L[f['i']]['txt'] = _monta(q)
            acoes.append({'cat': 'cst_ent', 'tipo': 'alterado', 'linha': L[f['i']]['n'], 'registro': 'C170', 'antes': antes, 'depois': L[f['i']]['txt'],
                          'motivo': f"NF {f['num']}, CFOP {f['cfop']} (outras entradas): CST {f['cst_pis']}/{f['cst_cof']} não é de entrada → 98 (outras operações de entrada), sem base e sem crédito."})
        else:
            pend.append({'cat': 'cst_ent', 'linha': L[f['i']]['n'], 'titulo': f"NF {f['num']}, CFOP {f['cfop']}: CST {f['cst_pis']}/{f['cst_cof']} inválido em entrada",
                         'detalhe': 'Entrada aceita CST 50 a 66, 70 a 75, 98 ou 99. Confira se a compra dá direito a crédito e corrija o CST no sistema de origem.'})
    return L


def _conta_receita_unica(L):
    """Conta analítica de receita, quando o arquivo usa UMA só (C175, C170 de saída, F100 de receita, M410/M810)."""
    contas = _contas_0500(L)
    usadas = Counter()
    cur_saida = False
    for l in L:
        r = _reg(l)
        p = None
        if r == 'C100':
            cur_saida = _partes(l['txt'])[1] == '1'
        elif r == 'C175':
            p = _partes(l['txt']); c = p[16] if len(p) > 16 else ''
        elif r == 'C170' and cur_saida:
            p = _partes(l['txt']); c = p[36] if len(p) > 36 else ''
        elif r == 'F100':
            p = _partes(l['txt']); c = p[16] if len(p) > 16 and p[1] in ('1', '2') else ''
        elif r in ('M410', 'M810'):
            p = _partes(l['txt']); c = p[3] if len(p) > 3 else ''
        if p is not None and c.strip():
            usadas[c.strip()] += 1
    analit = [c for c in usadas if c in contas and contas[c]['analitica']]
    return analit[0] if len(analit) == 1 else None, sorted(usadas)


_POS_CTA_REC = {'C175': 16, 'M400': 3, 'M800': 3, 'M410': 3, 'M810': 3}


def det_cta_rec(L):
    out = []
    for i, l in enumerate(L):
        r = _reg(l)
        if r in _POS_CTA_REC:
            p = _partes(l['txt'])
            k = _POS_CTA_REC[r]
            if len(p) > k and not p[k].strip():
                out.append({'i': i, 'reg': r, 'p': p})
    return out


def _fix_cta_rec(L, acoes, pend, ctx):
    achados = det_cta_rec(L)
    if not achados:
        return L
    conta_geral, usadas = _conta_receita_unica(L)
    contas0500 = _contas_0500(L)
    for f in achados:
        conta = conta_geral
        if f['reg'] in ('M400', 'M800'):
            filho = 'M410' if f['reg'] == 'M400' else 'M810'
            dos_filhos = set()
            for l in L[f['i'] + 1:]:
                if _reg(l) != filho:
                    break
                c = _partes(l['txt'])[3].strip() if len(_partes(l['txt'])) > 3 else ''
                if c:
                    dos_filhos.add(c)
            if len(dos_filhos) == 1 and contas0500.get(next(iter(dos_filhos)), {}).get('analitica'):
                conta = next(iter(dos_filhos))           # a mesma conta dos detalhamentos
        if not conta:
            pend.append({'cat': 'cta_rec', 'linha': L[f['i']]['n'], 'titulo': f"{f['reg']} sem conta contábil",
                         'detalhe': ('O arquivo usa mais de uma conta de receita (' + ', '.join(usadas) + '): informe a conta certa no sistema de origem.') if usadas
                         else 'Nenhuma conta de receita analítica no arquivo para usar.'})
            continue
        antes = L[f['i']]['txt']
        f['p'][_POS_CTA_REC[f['reg']]] = conta
        L[f['i']]['txt'] = _monta(f['p'])
        acoes.append({'cat': 'cta_rec', 'tipo': 'alterado', 'linha': L[f['i']]['n'], 'registro': f['reg'], 'antes': antes, 'depois': L[f['i']]['txt'],
                      'motivo': f"Conta {conta} ({_contas_0500(L)[conta]['nome']}) — a única conta de receita usada no arquivo."})
    L = _junta_m400(L, 'M400', 'M410', acoes)
    L = _junta_m400(L, 'M800', 'M810', acoes)
    return L


def _junta_m400(L, pai, filho, acoes):
    """Depois de preencher a conta, dois M400 (ou M800) podem ficar com a mesma chave CST + conta + descrição — o PVA
    acusa "Duplicidade de ocorrência da chave". Junta os dois (soma a receita) e junta também os M410/M810 repetidos
    (mesma natureza + conta + descrição)."""
    idx = [i for i, l in enumerate(L) if _reg(l) in (pai, filho)]
    if not idx:
        return L
    ini, fim = idx[0], idx[-1]
    if any(_reg(L[k]) not in (pai, filho) for k in range(ini, fim + 1)):
        return L                                            # bloco não contíguo: não mexe
    grupos = []
    for k in range(ini, fim + 1):
        p = _partes(L[k]['txt'])
        if p[0] == pai:
            grupos.append({'l': L[k], 'p': p, 'f': []})
        elif grupos:
            grupos[-1]['f'].append({'l': L[k], 'p': p})
    chave = lambda p: (p[1], p[3].strip(), (p[4] if len(p) > 4 else '').strip())
    vistos, novos, juntou = {}, [], False
    for g in grupos:
        k = chave(g['p'])
        if k in vistos:
            alvo = vistos[k]
            antes = alvo['l']['txt']
            alvo['p'][2] = _fmt(_num(alvo['p'][2]) + _num(g['p'][2]))
            alvo['f'] += g['f']
            acoes.append({'cat': 'cta_rec', 'tipo': 'agrupado', 'linha': [alvo['l']['n'], g['l']['n']], 'registro': pai, 'antes': antes + ' + ' + g['l']['txt'],
                          'depois': '', 'motivo': f"{pai} CST {k[0]} com a conta {k[1]} repetido: juntado em um só (receita somada)."})
            juntou = True
        else:
            vistos[k] = g
            novos.append(g)
    if not juntou:
        return L
    linhas = []
    for g in novos:
        g['l']['txt'] = _monta(g['p'])
        linhas.append(g['l'])
        fv = {}
        for c in g['f']:
            kk = chave(c['p'])
            if kk in fv:
                fv[kk]['p'][2] = _fmt(_num(fv[kk]['p'][2]) + _num(c['p'][2]))
            else:
                fv[kk] = c
        for c in fv.values():
            c['l']['txt'] = _monta(c['p'])
            linhas.append(c['l'])
    for a in acoes:
        if a.get('registro') == pai and a.get('tipo') == 'agrupado' and not a['depois']:
            k0 = a['antes'].split(' + ')[0]
            a['depois'] = next((g['l']['txt'] for g in novos if _partes(k0)[1] == g['p'][1] and _partes(k0)[3] == g['p'][3]), '')
    return L[:ini] + linhas + L[fim + 1:]


def det_part_mun(L):
    out = []
    for i, l in enumerate(L):
        if _reg(l) == '0150':
            p = _partes(l['txt'])
            if len(p) > 7 and p[3] in ('', '1058', '01058') and not p[7].strip():
                out.append({'i': i, 'p': p})
    return out


def _fix_part_mun(L, acoes, pend, ctx):
    # 0150 campo 08 (COD_MUN): obrigatório para participante domiciliado no Brasil (tabela IBGE). Sem o código no cadastro de
    # origem, o sistema preenche sozinho com o município da própria empresa (0000 campo 11) — pedido do Rafael, 23/11/2026.
    # Só mexe onde o campo está VAZIO; município já informado nunca é trocado.
    p0 = _partes(L[0]['txt']) if L and _reg(L[0]) == '0000' else []
    mun = p0[10] if len(p0) > 10 else ''
    for f in det_part_mun(L):
        nome = f['p'][2]
        if len(mun) == 7 and mun.isdigit():
            antes = L[f['i']]['txt']
            f['p'][7] = mun
            L[f['i']]['txt'] = _monta(f['p'])
            pj = len(re.sub(r'\D', '', f['p'][4] or '')) == 14
            motivo = (f'Participante "{nome}" sem município no cadastro: preenchido com o município da empresa ({mun}).'
                      + (' Participante com CNPJ — confira a cidade dele no cadastro do Domínio.' if pj else ''))
            acoes.append({'cat': 'part_mun', 'tipo': 'alterado', 'linha': L[f['i']]['n'], 'registro': '0150', 'antes': antes, 'depois': L[f['i']]['txt'],
                          'motivo': motivo})
        else:
            pend.append({'cat': 'part_mun', 'linha': L[f['i']]['n'], 'titulo': f'Participante {f["p"][1]} ({nome}) sem código do município',
                         'detalhe': 'O registro 0000 também está sem o município da empresa. Corrija o cadastro no sistema de origem.'})
    return L


def det_avulsa(L):
    part = {}
    for l in L:
        if _reg(l) == '0150':
            p = _partes(l['txt'])
            part[p[1]] = (p[4] or p[5], p[2])
    out = []
    for i, pc, _its in _blocos_c100(L):
        ch = pc[8] if len(pc) > 8 else ''
        if len(ch) == 44 and pc[2] == '1' and pc[4] == '55' and pc[5] != '08' and '890' <= ch[22:25] <= '899':
            doc, nome = part.get(pc[3], ('', ''))
            if doc and ch[6:20] != doc.zfill(14):
                out.append({'i': i, 'num': pc[7], 'serie': ch[22:25], 'cnpj_chave': ch[6:20], 'part': nome, 'cst': ''})
    return out


def _zera_pis_cofins(q, cst):
    """C170 (partes): CST de PIS e COFINS = cst, sem base, alíquota nem valor."""
    q[24] = q[30] = cst
    for k in (25, 29, 31, 35):
        q[k] = '0,00'
    for k in (26, 32):
        q[k] = '0,0000'
    for k in (27, 28, 33, 34):
        q[k] = ''


def _fix_avulsa(L, acoes, pend, ctx):
    """NF-e avulsa (série 890–899, emitida pelo Fisco): a chave traz o CNPJ da SEFAZ, não o do fornecedor (PF/MEI), e o
    PVA acusa "O CNPJ da chave do documento eletrônico não confere com o CNPJ ou CPF do participante".
    Regra do escritório (Rafael, 06/11/2026): situação do documento 08 (emitido com base em regime especial ou norma
    específica) e itens com CST 70 de PIS/COFINS (aquisição sem direito a crédito), sem base nem crédito."""
    blocos = {i: its for i, _pc, its in _blocos_c100(L)}
    tirados_todos = []
    for f in det_avulsa(L):
        tirados = []
        pc = _partes(L[f['i']]['txt'])
        antes = L[f['i']]['txt']
        pc[5] = '08'
        L[f['i']]['txt'] = _monta(pc)
        itens_mudados = 0
        for j in blocos.get(f['i'], []):
            q = _partes(L[j]['txt'])
            if len(q) <= 35:
                continue
            ja = q[24] == '70' and q[30] == '70' and _num(q[29]) == 0 and _num(q[35]) == 0
            if not ja:
                antes_it = L[j]['txt']
                tirados += _credito_do_c170(q)
                _zera_pis_cofins(q, '70')
                L[j]['txt'] = _monta(q)
                itens_mudados += 1
                acoes.append({'cat': 'avulsa', 'tipo': 'alterado', 'linha': L[j]['n'], 'registro': 'C170', 'antes': antes_it, 'depois': L[j]['txt'],
                              'motivo': f"NF-e avulsa {f['num']}: item {q[1]} com CST 70 (aquisição sem direito a crédito), sem base nem crédito."})
        if tirados:
            pc = _partes(L[f['i']]['txt'])
            _baixa_c100(pc, tirados)
            L[f['i']]['txt'] = _monta(pc)
            tirados_todos += tirados
        c = f['cnpj_chave']
        acoes.append({'cat': 'avulsa', 'tipo': 'alterado', 'linha': L[f['i']]['n'], 'registro': 'C100', 'antes': antes, 'depois': L[f['i']]['txt'],
                      'motivo': f"NF-e avulsa {f['num']} (série {f['serie']}) · {f['part']}: a chave traz o CNPJ do Fisco "
                                f"({c[:2]}.{c[2:5]}.{c[5:8]}/{c[8:12]}-{c[12:]}) → situação 08 (regime especial ou norma específica)."
                                + (f' {itens_mudados} item(ns) passaram para CST 70.' if itens_mudados else ' Itens já estavam com CST 70.')})
    return _tira_credito(L, tirados_todos, acoes, pend, ctx, 'avulsa')


# ------------------------------------------------------------------ crédito em compra de pessoa física
# Lei 10.637/2002 (PIS) e Lei 10.833/2003 (COFINS), art. 3º, §3º, I: o direito ao crédito aplica-se exclusivamente aos bens
# e serviços adquiridos de PESSOA JURÍDICA domiciliada no País. Compra de pessoa física (produtor rural, NF-e avulsa da
# SEFAZ, nota de produtor) não gera crédito básico (CST 50 a 56). Exceção: crédito presumido da agroindústria
# (Lei 10.925/2004, art. 8º; IN RFB 2.121/2022), lançado com CST 60 a 66 — esse fica como está.
_CST_BASICO = ('50', '51', '52', '53', '54', '55', '56')
_CST_RATEIO = ('53', '54', '55', '56')
_DIG_CRED = {'50': '1', '51': '2', '52': '3'}             # 1º dígito do COD_CRED do M100/M500 (receita tributada / não tributada / exportação)
_CFOP_REVENDA = {'102', '403', '113', '117', '118', '121', '652'}


def _nat_cfop(cfop):
    """Natureza da base do crédito (M105/M505) pelo CFOP: 01 bens para revenda · 02 bens utilizados como insumo."""
    return '01' if (cfop or '')[1:] in _CFOP_REVENDA else '02'


def _credito_do_c170(q):
    """Crédito básico (CST 50 a 56) do item C170 (partes) → [{trib, cst, nat, aliq, base, valor}]."""
    out = []
    for trib, k in (('PIS', 24), ('COFINS', 30)):
        if len(q) > k + 5 and q[k] in _CST_BASICO and (_num(q[k + 1]) or _num(q[k + 5])):
            out.append({'trib': trib, 'cst': q[k], 'nat': _nat_cfop(q[10]), 'aliq': _num(q[k + 2]), 'base': _num(q[k + 1]), 'valor': _num(q[k + 5])})
    return out


def _baixa_c100(pc, tirados):
    """C100 (partes): VL_PIS / VL_COFINS menos o crédito que saiu dos itens."""
    for trib, pos in (('PIS', 25), ('COFINS', 26)):
        v = sum(t['valor'] for t in tirados if t['trib'] == trib)
        if v and len(pc) > pos:
            pc[pos] = _fmt(max(0.0, _num(pc[pos]) - v))


def _participantes(L):
    part = {}
    for l in L:
        if _reg(l) == '0150':
            p = _partes(l['txt'])
            if len(p) > 5:
                part[p[1]] = (re.sub(r'\D', '', p[4]), re.sub(r'\D', '', p[5]), p[2])
    return part


def det_pf(L):
    """Entradas de pessoa física (0150 com CPF e sem CNPJ; ou chave de NF-e emitida por CPF, séries 920 a 969) com
    crédito básico de PIS/COFINS no item: C100/C170 e serviço tomado A100/A170."""
    part = _participantes(L)
    avulsa = {x['i'] for x in det_avulsa(L)}                 # essas a regra da NF-e avulsa já resolve (situação 08 + CST 70)
    out = []
    for i, pc, its in _blocos_c100(L):
        if len(pc) < 9 or pc[1] != '0' or pc[5] in ('02', '03', '04', '05') or i in avulsa:
            continue
        cnpj, cpf, nome = part.get(pc[3], ('', '', ''))
        ch = pc[8]
        pf = (cpf and not cnpj) or (not cnpj and len(ch) == 44 and '920' <= ch[22:25] <= '969' and ch[6:9] == '000')
        if not pf:
            continue
        itens = [j for j in its if _credito_do_c170(_partes(L[j]['txt']))]
        if itens:
            out.append({'i': i, 'reg': 'C100', 'num': pc[7], 'serie': pc[6], 'part': nome, 'cpf': cpf or ch[9:20], 'itens': itens})
    for i, l in enumerate(L):
        if _reg(l) != 'A100':
            continue
        p = _partes(l['txt'])
        if len(p) < 18 or p[1] != '0' or p[4] in ('02', '03', '04', '05'):
            continue
        cnpj, cpf, nome = part.get(p[3], ('', '', ''))
        if not cpf or cnpj:
            continue
        itens = []
        for j in range(i + 1, len(L)):
            r = _reg(L[j])
            if r == 'A170':
                q = _partes(L[j]['txt'])
                if len(q) > 15 and (q[8] in _CST_BASICO or q[12] in _CST_BASICO) and (_num(q[11]) or _num(q[15]) or _num(q[9]) or _num(q[13])):
                    itens.append(j)
            elif r not in ('A110', 'A111', 'A120'):
                break
        if itens:
            out.append({'i': i, 'reg': 'A100', 'num': p[7], 'serie': p[5], 'part': nome, 'cpf': cpf, 'itens': itens})
    return out


def _fix_pf(L, acoes, pend, ctx):
    """Crédito básico de PIS/COFINS em compra de pessoa física sai: item com CST 70 (aquisição sem direito a crédito), sem
    base nem crédito; total do C100/A100 acompanha; apuração (M105/M100/M200/M205 e M505/M500/M600/M605) refeita.
    CST 60 a 66 (crédito presumido da agroindústria, Lei 10.925/2004, art. 8º) não é mexido."""
    tirados_todos = []
    for f in det_pf(L):
        tirados = []
        doc = 'NF' if f['reg'] == 'C100' else 'Nota de serviço'
        for j in f['itens']:
            q = _partes(L[j]['txt'])
            antes = L[j]['txt']
            if f['reg'] == 'C100':
                t = _credito_do_c170(q)
                for trib, k in (('PIS', 24), ('COFINS', 30)):
                    if any(x['trib'] == trib for x in t):
                        q[k] = '70'
                        q[k + 1] = q[k + 5] = '0,00'
                        q[k + 2] = '0,0000'
                        q[k + 3] = q[k + 4] = ''
                cst_antes = '/'.join(sorted({x['cst'] for x in t}))
            else:
                t = []
                for trib, k in (('PIS', 8), ('COFINS', 12)):
                    if q[k] in _CST_BASICO:
                        t.append({'trib': trib, 'cst': q[k], 'nat': q[6] or '03', 'aliq': _num(q[k + 2]), 'base': _num(q[k + 1]), 'valor': _num(q[k + 3])})
                        q[k] = '70'; q[k + 1] = q[k + 3] = '0,00'; q[k + 2] = '0,0000'
                cst_antes = '/'.join(sorted({x['cst'] for x in t}))
            L[j]['txt'] = _monta(q)
            tirados += t
            v = {x['trib']: x['valor'] for x in t}
            acoes.append({'cat': 'pf', 'tipo': 'alterado', 'linha': L[j]['n'], 'registro': _reg(L[j]), 'antes': antes, 'depois': L[j]['txt'],
                          'motivo': f"{doc} {f['num']} de pessoa física ({f['part']}, CPF {f['cpf']}): item {q[1]} com CST {cst_antes} → 70 "
                                    f"(aquisição sem direito a crédito). Crédito retirado: PIS R$ {_brl(v.get('PIS', 0))} · COFINS R$ {_brl(v.get('COFINS', 0))}. "
                                    'Lei 10.637/2002 e Lei 10.833/2003, art. 3º, §3º, I: só dá crédito o que é comprado de pessoa jurídica.'})
        p = _partes(L[f['i']]['txt'])
        antes = L[f['i']]['txt']
        if f['reg'] == 'C100':
            _baixa_c100(p, tirados)
        else:
            for trib, kb, kv in (('PIS', 14, 15), ('COFINS', 16, 17)):
                b = sum(x['base'] for x in tirados if x['trib'] == trib)
                v = sum(x['valor'] for x in tirados if x['trib'] == trib)
                p[kb] = _fmt(max(0.0, _num(p[kb]) - b)); p[kv] = _fmt(max(0.0, _num(p[kv]) - v))
        L[f['i']]['txt'] = _monta(p)
        if L[f['i']]['txt'] != antes:
            acoes.append({'cat': 'pf', 'tipo': 'alterado', 'linha': L[f['i']]['n'], 'registro': f['reg'], 'antes': antes, 'depois': L[f['i']]['txt'],
                          'motivo': f"{doc} {f['num']}: total de PIS/COFINS do documento sem o crédito retirado dos itens."})
        tirados_todos += tirados
    return _tira_credito(L, tirados_todos, acoes, pend, ctx, 'pf')


def _tira_credito(L, tirados, acoes, pend, ctx, cat):
    """Refaz a apuração depois de retirar crédito básico de itens: M105/M505 (base por natureza e CST), M100/M500 (crédito,
    disponível, descontado e saldo), M200/M600 (crédito descontado e contribuição a recolher), M205/M605 (DARF) e o 1100/1500
    do próprio período. Com rateio (CST 53 a 56) a base se divide entre receitas e não dá para refazer com segurança no
    arquivo: o item sai corrigido e fica pendência para gerar a apuração de novo."""
    if not tirados:
        return L
    p0 = _partes(L[0]['txt']) if L and _reg(L[0]) == '0000' else []
    per = (p0[5][2:8] if len(p0) > 5 and len(p0[5]) == 8 else '')
    remover = set()
    for trib in ('PIS', 'COFINS'):
        lst = [t for t in tirados if t['trib'] == trib]
        if not lst:
            continue
        r100, r105, r200, r205, r1100, cod = (('M100', 'M105', 'M200', 'M205', '1100', '6912') if trib == 'PIS'
                                               else ('M500', 'M505', 'M600', 'M605', '1500', '5856'))
        total = round(sum(t['valor'] for t in lst), 2)
        if any(t['cst'] in _CST_RATEIO for t in lst):
            pend.append({'cat': cat, 'linha': None, 'titulo': f'Apuração de {trib}: gerar de novo',
                         'detalhe': f'Saiu R$ {_brl(total)} de crédito de {trib} de item com rateio (CST 53 a 56). Os itens já estão corrigidos; '
                                    f'gere a apuração ({r100}/{r105}/{r200}) de novo no Domínio ou no PVA.'})
            continue
        # M100 e filhos
        blocos = []
        for i, l in enumerate(L):
            r = _reg(l)
            if r == r100:
                blocos.append({'i': i, 'f': []})
            elif blocos and r in (r105, 'M110' if trib == 'PIS' else 'M510', 'M115' if trib == 'PIS' else 'M515') and i == (blocos[-1]['f'][-1] if blocos[-1]['f'] else blocos[-1]['i']) + 1:
                blocos[-1]['f'].append(i)
        d105, d100, falha = {}, {}, ''
        for t in lst:
            dig = _DIG_CRED[t['cst']]
            cand = [b for b in blocos if _partes(L[b['i']]['txt'])[1][:1] == dig and abs(_num(_partes(L[b['i']]['txt'])[4]) - t['aliq']) < 0.00005]
            filhos = [(b, j) for b in cand for j in b['f'] if _reg(L[j]) == r105 and _partes(L[j]['txt'])[2] == t['cst']]
            if len(filhos) > 1:
                filhos = [x for x in filhos if _partes(L[x[1]]['txt'])[1] == t['nat']] or filhos
            if len(filhos) != 1:
                falha = f"não achei um único {r105} para CST {t['cst']}, natureza {t['nat']} e alíquota {_fmt(t['aliq'], 4)}"
                break
            b, j = filhos[0]
            d105[j] = d105.get(j, 0.0) + t['base']
            x = d100.setdefault(b['i'], {'base': 0.0, 'valor': 0.0, 'b': b})
            x['base'] += t['base']; x['valor'] += t['valor']
        if not falha:
            for j, v in d105.items():
                if _num(_partes(L[j]['txt'])[3]) + 0.005 < v:
                    falha = f'a base do {r105} é menor que o crédito retirado'
        if falha:
            pend.append({'cat': cat, 'linha': None, 'titulo': f'Apuração de {trib}: gerar de novo',
                         'detalhe': f'Saiu R$ {_brl(total)} de crédito de {trib} dos itens, mas {falha}. Os itens já estão corrigidos; '
                                    f'gere a apuração ({r100}/{r105}/{r200}) de novo no Domínio ou no PVA.'})
            continue
        for j, v in d105.items():
            q = _partes(L[j]['txt']); antes = L[j]['txt']
            for k in (3, 5, 6):                                  # VL_BC_TOT, VL_BC_NC, VL_BC (sem rateio: tudo não cumulativo)
                q[k] = _fmt(max(0.0, _num(q[k]) - v))
            if _num(q[3]) == 0:
                remover.add(j)
                acoes.append({'cat': cat, 'tipo': 'removido', 'linha': L[j]['n'], 'registro': r105, 'antes': antes, 'depois': '(registro removido)',
                              'motivo': f'Sem o crédito retirado, a natureza {q[1]} / CST {q[2]} ficou sem base.'})
            else:
                L[j]['txt'] = _monta(q)
                acoes.append({'cat': cat, 'tipo': 'alterado', 'linha': L[j]['n'], 'registro': r105, 'antes': antes, 'depois': L[j]['txt'],
                              'motivo': f'Base do crédito da natureza {q[1]} / CST {q[2]}: − R$ {_brl(v)}.'})
        menos_desc = 0.0
        for i, x in d100.items():
            q = _partes(L[i]['txt']); antes = L[i]['txt']
            disp_antes, desc_antes, sld_antes = _num(q[11]), _num(q[13]), _num(q[14])
            q[3] = _fmt(max(0.0, _num(q[3]) - x['base']))
            q[7] = _fmt(max(0.0, _num(q[7]) - x['valor']))
            disp = round(_num(q[7]) + _num(q[8]) - _num(q[9]) - _num(q[10]), 2)
            desc = round(min(desc_antes, max(0.0, disp)), 2)
            q[11], q[13], q[14] = _fmt(max(0.0, disp)), _fmt(desc), _fmt(max(0.0, disp - desc))
            menos_desc += desc_antes - desc
            vivos = [j for j in x['b']['f'] if j not in remover]
            if not vivos and all(_num(q[k]) == 0 for k in (3, 7, 8, 9, 11, 13, 14)):
                remover.add(i)
                acoes.append({'cat': cat, 'tipo': 'removido', 'linha': L[i]['n'], 'registro': r100, 'antes': antes, 'depois': '(registro removido)',
                              'motivo': f'Sem o crédito retirado, o crédito {q[1]} ficou zerado.'})
            else:
                L[i]['txt'] = _monta(q)
                acoes.append({'cat': cat, 'tipo': 'alterado', 'linha': L[i]['n'], 'registro': r100, 'antes': antes, 'depois': L[i]['txt'],
                              'motivo': f"Crédito {q[1]} sem o valor retirado: crédito − R$ {_brl(x['valor'])}, descontado R$ {_brl(desc_antes)} → R$ {_brl(desc)}"
                                        + (f", saldo R$ {_brl(sld_antes)} → R$ {_brl(_num(q[14]))}" if sld_antes or _num(q[14]) else '') + '.'})
            # 1100/1500 deste período (crédito com saldo para os próximos meses)
            if abs(_num(q[14]) - sld_antes) > 0.004 or abs(disp - disp_antes) > 0.004:
                for k, l in enumerate(L):
                    if _reg(l) != r1100:
                        continue
                    c = _partes(l['txt'])
                    if len(c) < 18 or c[1] != per or c[4] != q[1]:
                        continue
                    antes_c = l['txt']
                    dd = disp_antes - max(0.0, disp)
                    for kk in (5, 7, 11):
                        c[kk] = _fmt(max(0.0, _num(c[kk]) - dd))
                    c[12] = _fmt(desc)
                    c[17] = _fmt(max(0.0, _num(c[11]) - _num(c[12]) - sum(_num(c[kk]) for kk in (13, 14, 15, 16))))
                    l['txt'] = _monta(c)
                    acoes.append({'cat': cat, 'tipo': 'alterado', 'linha': l['n'], 'registro': r1100, 'antes': antes_c, 'depois': l['txt'],
                                  'motivo': f'Controle do crédito {q[1]} de {per[:2]}/{per[2:]}: crédito apurado − R$ {_brl(dd)}, saldo final refeito.'})
        menos_desc = round(menos_desc, 2)
        if menos_desc > 0.004:
            m = next((i for i, l in enumerate(L) if _reg(l) == r200), None)
            if m is not None:
                p = _partes(L[m]['txt']); antes = L[m]['txt']
                p[2] = _fmt(max(0.0, _num(p[2]) - menos_desc))
                p[4] = _fmt(_num(p[1]) - _num(p[2]) - _num(p[3]))
                p[7] = _fmt(_num(p[4]) - _num(p[5]) - _num(p[6]))
                p[12] = _fmt(_num(p[7]) + _num(p[11]))
                L[m]['txt'] = _monta(p)
                ctx.setdefault('recalc', []).append({'trib': trib, 'registro': r200, 'linha': L[m]['n'],
                                                     'campos': [{'campo': 'VL_TOT_CRED_DESC', 'antes': _num(_partes(antes)[2]), 'depois': _num(p[2])},
                                                                {'campo': 'VL_TOT_CONT_REC', 'antes': _num(_partes(antes)[12]), 'depois': _num(p[12])}],
                                                     'antes': antes, 'depois': L[m]['txt'], 'motivo': f'Crédito de {trib} retirado: R$ {_brl(menos_desc)} a mais a recolher.'})
                acoes.append({'cat': cat, 'tipo': 'alterado', 'linha': L[m]['n'], 'registro': r200, 'antes': antes, 'depois': L[m]['txt'],
                              'motivo': f'O crédito de {trib} que deixou de ser descontado (R$ {_brl(menos_desc)}) volta para a contribuição a recolher.'})
                alvos = [i for i, l in enumerate(L) if _reg(l) == r205]
                if alvos:
                    alvo = next((i for i in alvos if _partes(L[i]['txt'])[2].startswith(cod)), next((i for i in alvos if _partes(L[i]['txt'])[1] == '08'), alvos[0]))
                    q = _partes(L[alvo]['txt']); antes2 = L[alvo]['txt']
                    q[3] = _fmt(_num(q[3]) + menos_desc)
                    L[alvo]['txt'] = _monta(q)
                    acoes.append({'cat': cat, 'tipo': 'alterado', 'linha': L[alvo]['n'], 'registro': r205, 'antes': antes2, 'depois': L[alvo]['txt'],
                                  'motivo': f'Débito a recolher do código {q[2]} acompanha o {r200}: + R$ {_brl(menos_desc)}.'})
                else:
                    sub = '691201' if trib == 'PIS' else '585601'
                    L.insert(m + 1, {'n': None, 'txt': _monta([r205, '08', sub, _fmt(menos_desc)]), 'novo': True})
                    remover = {k + 1 if k > m else k for k in remover}
                    acoes.append({'cat': cat, 'tipo': 'incluido', 'linha': None, 'registro': r205, 'antes': '(não existia)', 'depois': L[m + 1]['txt'],
                                  'motivo': f'Contribuição a recolher passou a existir: código {sub}, R$ {_brl(menos_desc)}.'})
    if remover:
        L = [l for k, l in enumerate(L) if k not in remover]
    return _limpa_1100(L, acoes, cat)          # 2.6.9: 1100/1500 do período que ficou zerado sai


# 0900 (escrituração entregue depois do prazo): receita por bloco, do jeito que o PVA confere ("somatório dos registros
# geradores de receita"): valor BRUTO da operação (sem tirar desconto) dos registros com CST de receita (01 a 09) —
# bloco A: A170 de serviço prestado · bloco C: C170 de saída e C175 · bloco F: F100 de receita. CST 49/99 não entra.
# Conferido com o PVA 6.2.0 (Espaço do Espeto, jul/2026). Parcela "não receita bruta" = 0.
CST_RECEITA = {f'{n:02d}' for n in range(1, 10)}


def calc_0900(L):
    tot = {'A': 0.0, 'C': 0.0, 'D': 0.0, 'F': 0.0, 'I': 0.0, '1': 0.0}
    saida_c = saida_a = False
    for l in L:
        r = _reg(l)
        if r not in ('A100', 'A170', 'C100', 'C170', 'C175', 'F100'):
            continue
        p = _partes(l['txt'])
        if r == 'A100':
            saida_a = p[1] == '1' and p[4] not in ('02', '03', '04', '05')
        elif r == 'A170' and saida_a and len(p) > 8 and p[8] in CST_RECEITA:
            tot['A'] += _num(p[4])
        elif r == 'C100':
            saida_c = p[1] == '1' and p[5] not in ('02', '03', '04', '05')
        elif r == 'C170' and saida_c and len(p) > 24 and p[24] in CST_RECEITA:
            tot['C'] += _num(p[6])
        elif r == 'C175' and saida_c and len(p) > 4 and p[4] in CST_RECEITA:
            tot['C'] += _num(p[2])
        elif r == 'F100' and p[1] in ('1', '2') and len(p) > 6 and p[6] in CST_RECEITA:
            tot['F'] += _num(p[5])
    return {k: round(v, 2) for k, v in tot.items()}


# ------------------------------------------------------------------ crédito extemporâneo
_SUB_1100 = {'1100': ('1101', '1102'), '1500': ('1501', '1502')}


def det_extemp(L):
    """1101/1102 e 1501/1502 (crédito extemporâneo) em escrituração a partir de 08/2013 — o PVA não aceita mais esses
    registros ("Estrutura da linha inválida") — e C100 de entrada extemporâneo (situação 01) com crédito no C170."""
    p0 = _partes(L[0]['txt']) if L and _reg(L[0]) == '0000' else []
    ini = p0[5] if len(p0) > 5 else ''
    a_partir_2013 = len(ini) == 8 and (ini[4:] + ini[2:4]) >= '201308'
    out = []
    if a_partir_2013:
        out += [{'i': i, 'tipo': 'reg', 'reg': _reg(l)} for i, l in enumerate(L) if _reg(l) in ('1101', '1102', '1501', '1502')]
    for i, pc, its in _blocos_c100(L):
        if len(pc) > 5 and pc[1] == '0' and pc[5] == '01':
            com = [j for j in its if len(_partes(L[j]['txt'])) > 35 and (_partes(L[j]['txt'])[24] in _CST_CRED or _partes(L[j]['txt'])[30] in _CST_CRED)]
            if com:
                out.append({'i': i, 'tipo': 'c100', 'itens': com, 'num': pc[7]})
    return out


_CST_CRED = tuple(str(x) for x in range(50, 67))


def _fix_extemp(L, acoes, pend, ctx):
    """Regra do escritório (Rafael, 10/11/2026): crédito de nota extemporânea sai deste arquivo.
    • 1101/1102 e 1501/1502: o PVA não valida nem permite registros de operação extemporânea para períodos a partir de
      08/2013 (o crédito extemporâneo deve ir pela retificação da escrituração do período da nota). Os registros saem;
      o 1100/1500 pai deixa de ter o valor extemporâneo (campo 07) e o que foi descontado nesta escrituração (campo 13)
      volta para o M200/M600 (campo 04, crédito de períodos anteriores) — a contribuição a recolher aumenta nesse valor e
      o M205/M605 acompanha. 1100/1500 sem saldo nenhum depois disso também sai.
    • C100 de entrada com situação 01 (extemporâneo) e crédito no C170: itens com CST 70 (aquisição sem direito a
      crédito), sem base nem crédito."""
    achados = det_extemp(L)
    if not achados:
        return L
    remover = set()
    volta = {'PIS': 0.0, 'COFINS': 0.0}
    regs = {a['i'] for a in achados if a['tipo'] == 'reg'}
    if regs:
        pai = None
        for i, l in enumerate(L):
            r = _reg(l)
            if r in _SUB_1100:
                pai = i
            elif r in ('1101', '1102', '1501', '1502') and i in regs:
                remover.add(i)
                acoes.append({'cat': 'extemp', 'tipo': 'removido', 'linha': L[i]['n'], 'registro': r, 'antes': L[i]['txt'], 'depois': '(registro removido)',
                              'motivo': 'Crédito extemporâneo: o PVA não aceita o registro em escrituração a partir de 08/2013. O crédito deve ir pela retificação do período da nota.'})
        for i, l in enumerate(L):
            r = _reg(l)
            if r not in _SUB_1100:
                continue
            # só os filhos imediatos deste pai
            filhos = []
            for j in range(i + 1, len(L)):
                if _reg(L[j]) in _SUB_1100[r]:
                    filhos.append(j)
                else:
                    break
            if not any(j in remover for j in filhos):
                continue
            p = _partes(L[i]['txt'])
            if len(p) < 18:
                continue
            antes = L[i]['txt']
            n = [_num(x) for x in p]
            desc_antes = n[12]
            n[6] = 0.0                                       # VL_CRED_EXT_APU
            n[7] = n[5] + n[6]                               # VL_TOT_CRED_APU
            n[11] = max(0.0, round(n[7] - n[8] - n[9] - n[10], 2))   # SD_CRED_DISP_EFD
            n[12] = min(n[12], n[11])                        # VL_CRED_DESC_EFD
            resto = n[11] - n[12]
            for k in (13, 14, 15, 16):                       # per/dcomp/trans/out: cabem no que sobrou
                n[k] = min(n[k], max(0.0, resto)); resto -= n[k]
            n[17] = max(0.0, round(resto, 2))                # SLD_CRED_FIM
            trib = 'PIS' if r == '1100' else 'COFINS'
            volta[trib] += round(desc_antes - n[12], 2)
            for k in (5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17):
                p[k] = _fmt(n[k])
            if all(n[k] == 0 for k in (11, 12, 13, 14, 15, 16, 17)):
                remover.add(i)
                acoes.append({'cat': 'extemp', 'tipo': 'removido', 'linha': L[i]['n'], 'registro': r, 'antes': antes, 'depois': '(registro removido)',
                              'motivo': f'Sem o crédito extemporâneo, o controle de crédito de {p[1][:2]}/{p[1][2:]} fica sem saldo nenhum neste período.'})
            else:
                L[i]['txt'] = _monta(p)
                acoes.append({'cat': 'extemp', 'tipo': 'alterado', 'linha': L[i]['n'], 'registro': r, 'antes': antes, 'depois': L[i]['txt'],
                              'motivo': 'Controle de crédito sem o valor extemporâneo (campo 07) e com o saldo refeito.'})
    # crédito descontado nesta escrituração volta para a contribuição (M200/M600 campo 04 e M205/M605)
    for trib, valor in volta.items():
        if valor <= 0.004:
            continue
        r200, r205, cod = ('M200', 'M205', '6912') if trib == 'PIS' else ('M600', 'M605', '5856')
        m = next((i for i, l in enumerate(L) if _reg(l) == r200), None)
        if m is None:
            continue
        p = _partes(L[m]['txt'])
        antes = L[m]['txt']
        p[3] = _fmt(max(0.0, _num(p[3]) - valor))
        p[4] = _fmt(_num(p[1]) - _num(p[2]) - _num(p[3]))
        p[7] = _fmt(_num(p[4]) - _num(p[5]) - _num(p[6]))
        p[12] = _fmt(_num(p[7]) + _num(p[11]))
        L[m]['txt'] = _monta(p)
        ctx.setdefault('recalc', []).append({'trib': trib, 'registro': r200, 'linha': L[m]['n'],
                                             'campos': [{'campo': 'VL_TOT_CRED_DESC_ANT', 'antes': _num(_partes(antes)[3]), 'depois': _num(p[3])},
                                                        {'campo': 'VL_TOT_CONT_REC', 'antes': _num(_partes(antes)[12]), 'depois': _num(p[12])}],
                                             'antes': antes, 'depois': L[m]['txt'], 'motivo': f'Crédito extemporâneo de {trib} retirado: {_brl(valor)} a mais a recolher.'})
        acoes.append({'cat': 'extemp', 'tipo': 'alterado', 'linha': L[m]['n'], 'registro': r200, 'antes': antes, 'depois': L[m]['txt'],
                      'motivo': f'O crédito extemporâneo de {trib} descontado nesta escrituração ({_brl(valor)}) volta para a contribuição a recolher.'})
        alvos = [i for i, l in enumerate(L) if _reg(l) == r205]
        if alvos:
            alvo = next((i for i in alvos if _partes(L[i]['txt'])[2].startswith(cod)), next((i for i in alvos if _partes(L[i]['txt'])[1] == '08'), alvos[0]))
            q = _partes(L[alvo]['txt'])
            antes2 = L[alvo]['txt']
            q[3] = _fmt(_num(q[3]) + valor)
            L[alvo]['txt'] = _monta(q)
            acoes.append({'cat': 'extemp', 'tipo': 'alterado', 'linha': L[alvo]['n'], 'registro': r205, 'antes': antes2, 'depois': L[alvo]['txt'],
                          'motivo': f'Débito a recolher do código {q[2]} acompanha o {r200}: + {_brl(valor)}.'})
    # notas de entrada extemporâneas (situação 01) com crédito no C170 → CST 70
    for a in achados:
        if a['tipo'] != 'c100':
            continue
        for j in a['itens']:
            q = _partes(L[j]['txt'])
            antes = L[j]['txt']
            _zera_pis_cofins(q, '70')
            L[j]['txt'] = _monta(q)
            acoes.append({'cat': 'extemp', 'tipo': 'alterado', 'linha': L[j]['n'], 'registro': 'C170', 'antes': antes, 'depois': L[j]['txt'],
                          'motivo': f"Nota extemporânea {a['num']} (situação 01): item {q[1]} com CST 70 (aquisição sem direito a crédito), sem base nem crédito."})
        pend.append({'cat': 'extemp', 'linha': L[a['i']]['n'], 'titulo': f"NF {a['num']} extemporânea",
                     'detalhe': 'O crédito saiu deste arquivo; recalcule a apuração (M100/M105/M500/M505) no Domínio ou pela retificação do período da nota.'})
    # 1001: bloco 1 sem nenhum registro passa a "sem dados"
    if remover:
        L = [l for k, l in enumerate(L) if k not in remover]
        tem = any(_reg(l)[0] == '1' and _reg(l) not in ('1001', '1990') for l in L if _reg(l))
        for l in L:
            if _reg(l) == '1001':
                q = _partes(l['txt'])
                if not tem and q[1] != '1':
                    antes = l['txt']; q[1] = '1'; l['txt'] = _monta(q)
                    acoes.append({'cat': 'extemp', 'tipo': 'alterado', 'linha': l['n'], 'registro': '1001', 'antes': antes, 'depois': l['txt'],
                                  'motivo': 'Bloco 1 ficou sem registros: indicador de movimento passa para 1 (sem dados).'})
    return L


def _fix_0900(L, acoes, pend, ctx):
    if not ctx.get('incluir_0900'):
        return L
    existente = next((i for i, l in enumerate(L) if _reg(l) == '0900'), None)
    t = calc_0900(L)
    total = round(sum(t.values()), 2)
    rec = _monta(['0900', _fmt(t['A']), '0,00', _fmt(t['C']), '0,00', _fmt(t['D']), '0,00', _fmt(t['F']), '0,00',
                  _fmt(t['I']), '0,00', _fmt(t['1']), '0,00', _fmt(total), '0,00'])
    if existente is not None:
        if L[existente]['txt'] == rec:
            return L
        antes = L[existente]['txt']
        L[existente]['txt'] = rec
        acoes.append({'cat': 'r0900', 'tipo': 'alterado', 'linha': L[existente]['n'], 'registro': '0900', 'antes': antes, 'depois': rec,
                      'motivo': f"0900 recalculado — A: R$ {_brl(t['A'])} · C: R$ {_brl(t['C'])} · F: R$ {_brl(t['F'])} · total R$ {_brl(total)} "
                                '(valor bruto das operações com CST de receita 01 a 09, como o PVA confere).'})
        return L
    j = next((i for i, l in enumerate(L) if _reg(l) == '0990'), None)
    if j is None:
        return L
    # comparação com a apuração (PIS): receita bruta do M210 + receita não tributada do M400
    apur = round(sum(_num(_partes(l['txt'])[2]) for l in L if _reg(l) == 'M210') + sum(_num(_partes(l['txt'])[2]) for l in L if _reg(l) == 'M400'), 2)
    dif = round(total - apur, 2)
    L.insert(j, {'n': None, 'txt': rec, 'novo': True})
    acoes.append({'cat': 'r0900', 'tipo': 'incluido', 'linha': None, 'registro': '0900', 'antes': '(não existia)', 'depois': rec,
                  'motivo': f"Receita por bloco — A: R$ {_brl(t['A'])} · C: R$ {_brl(t['C'])} · F: R$ {_brl(t['F'])} · total R$ {_brl(total)}. "
                            + (f"Apuração do PIS (M210 + M400): R$ {_brl(apur)} — diferença de R$ {_brl(dif)}. " if apur else '')
                            + ('Valor bruto das operações com CST de receita (01 a 09): A170 de serviço prestado, C170 de saída, C175 e F100 de receita — como o PVA confere. Parcela não classificada como receita bruta = 0.')})
    return L


def det_a100sem(L):
    out = []
    for i, l in enumerate(L):
        if _reg(l) != 'A100':
            continue
        p = _partes(l['txt'])
        if len(p) < 13 or p[4] in ('02', '03', '04', '05'):            # cancelada etc.
            continue
        tem = False
        for l2 in L[i + 1:]:
            r = _reg(l2)
            if r == 'A170':
                tem = True
                break
            if r in ('A100', 'A010', 'A990') or r[0] != 'A':
                break
        if not tem:
            out.append({'i': i, 'oper': p[1], 'num': p[7], 'data': p[9], 'valor': _num(p[11]), 'desc': _num(p[13]) if len(p) > 13 else 0})
    return out


def _fix_a100sem(L, acoes, pend, ctx):
    """A100 de serviço TOMADO (IND_OPER 0) sem A170: inclui 0200 SERV e 0500 362 (se faltarem) e o A170 padrão do escritório.
    Serviço PRESTADO (IND_OPER 1) sem A170 só vira pendência: é receita, o CST e a base dependem da nota."""
    achados = det_a100sem(L)
    if not achados:
        return L
    contas = _contas_0500(L)
    c = contas.get(CONTA_SERV)
    if c and not c['analitica']:
        for f in achados:
            pend.append({'cat': 'a100sem', 'linha': L[f['i']]['n'], 'titulo': f"NFS-e {f['num']} sem item (A170)",
                         'detalhe': f'A conta {CONTA_SERV} existe no 0500 como sintética; o item precisa de conta analítica.'})
        return L
    tomados = [f for f in achados if f['oper'] == '0']
    for f in achados:
        if f['oper'] != '0':
            pend.append({'cat': 'a100sem', 'linha': L[f['i']]['n'], 'titulo': f"NFS-e {f['num']} (serviço prestado, R$ {_brl(f['valor'])}) sem item (A170)",
                         'detalhe': 'Serviço prestado é receita: o CST e a base de PIS/COFINS dependem da nota. Confira e lance o item no sistema de origem.'})
    if not tomados:
        return L
    for f in sorted(tomados, key=lambda x: -x['i']):                  # de baixo para cima: não desloca as próximas
        vl = round(f['valor'], 2)
        item = ['A170', '1', COD_ITEM_SERV, '', _fmt(vl), _fmt(f['desc']) if f['desc'] else '', '', '0',
                CST_SERV_TOMADO, '', '', '', CST_SERV_TOMADO, '', '', '', CONTA_SERV, '']
        novo = {'n': L[f['i']]['n'], 'txt': _monta(item), 'novo': True}
        L.insert(f['i'] + 1, novo)
        acoes.append({'cat': 'a100sem', 'tipo': 'incluido', 'linha': L[f['i']]['n'], 'registro': 'A170', 'antes': '', 'depois': novo['txt'],
                      'motivo': f"NFS-e {f['num']} ({f['data'][:2]}/{f['data'][2:4]}) sem item: incluído o item SERV de R$ {_brl(vl)}, CST {CST_SERV_TOMADO} (aquisição a alíquota zero), conta {CONTA_SERV}.",
                      'num': f['num'], 'valor': vl})
    if not any(_reg(l) == '0200' and _partes(l['txt'])[1] == COD_ITEM_SERV for l in L):
        ult = max(i for i, l in enumerate(L) if _reg(l) in ('0150', '0190', '0200'))
        r0200 = {'n': None, 'txt': _monta(REG_0200_SERV), 'novo': True}
        L.insert(ult + 1, r0200)
        acoes.append({'cat': 'a100sem', 'tipo': 'incluido', 'linha': None, 'registro': '0200', 'antes': '(não existia)', 'depois': r0200['txt'],
                      'motivo': 'Cadastro do item SERV (tipo 09 – serviços) usado nas notas de serviço tomado sem item.', 'num': '', 'valor': 0})
    if not c:
        ult = [i for i, l in enumerate(L) if _reg(l) == '0500']
        j = ult[-1] + 1 if ult else next((i for i, l in enumerate(L) if _reg(l) in ('0600', '0900', '0990')), None)
        if j is not None:
            r0500 = {'n': None, 'txt': _monta(REG_0500_SERV), 'novo': True}
            L.insert(j, r0500)
            acoes.append({'cat': 'a100sem', 'tipo': 'incluido', 'linha': None, 'registro': '0500', 'antes': '(não existia)', 'depois': r0500['txt'],
                          'motivo': f'Conta {CONTA_SERV} (SERVIÇOS PRESTADOS POR TERCEIROS) incluída no 0500 para os itens de serviço tomado.', 'num': '', 'valor': 0})
    return L


def _fix_c100sem(L, acoes, pend, ctx):
    """Por padrão só aponta. Com a opção "Notas sem item" ligada na tela (decisão do Rafael, 26/10/2026), inclui um
    item único que não gera contribuição nem crédito: ENTRADA → CST 70 (aquisição sem direito a crédito);
    SAÍDA → CST 49 (outras operações de saída: CST de entrada como o 70 não é aceito em nota de saída).
    CFOP: 5929 quando há NFC-e do mesmo cliente, dia e valor (NF-e que acoberta a NFC-e); senão 5949 / 1949, a conferir."""
    achados = det_c100sem(L)
    if not achados:
        return L
    nfce, contas_nfce = defaultdict(list), defaultdict(Counter)
    chave_atual = None
    for l in L:
        r = _reg(l)
        if r == 'C100':
            p = _partes(l['txt'])
            chave_atual = (p[3], p[9], round(_num(p[11]), 2)) if len(p) > 11 and p[4] == '65' else None
            if chave_atual:
                nfce[chave_atual].append(p[7])
        elif r == 'C175' and chave_atual:
            p = _partes(l['txt'])
            if len(p) > 16 and p[16].strip():
                contas_nfce[chave_atual][p[16].strip()] += 1
    contas = _contas_0500(L)
    analit = {k for k, v in contas.items() if v['analitica']}
    saida_geral = Counter()
    for l in L:
        if _reg(l) == 'C175':
            p = _partes(l['txt'])
            if len(p) > 16 and p[16].strip() in analit:
                saida_geral[p[16].strip()] += 1
    gerar = bool(ctx.get('itens_genericos'))
    incluidos = []
    receita_918 = 0.0
    cta06 = Counter()
    for l in L:
        if _reg(l) == 'C175':
            q = _partes(l['txt'])
            if len(q) > 16 and q[4] == '06' and q[16].strip():
                cta06[q[16].strip()] += 1
    for f in sorted(achados, key=lambda x: -x['i']):        # de baixo para cima: incluir linhas não desloca as próximas
        k = (f['part'], f['data'], round(f['valor'], 2))
        tipo = 'saída' if f['oper'] == '1' else 'entrada'
        if f['mod'] == '65' and ctx.get('nfce_918'):
            # 2.6.5 (decisão do Rafael, 22/12/2026): NFC-e sem C175 e sem XML → um C175 com CST 06 (alíquota zero) e a receita no
            # M400/M410 e M800/M810 com a natureza 918 da Tabela 4.3.13 (bebidas frias vendidas pelo varejista)
            pc = _partes(L[f['i']]['txt'])
            vdoc, vdesc_nf, icms = _num(pc[11]), _num(pc[13]) if len(pc) > 13 else 0.0, _num(pc[21]) if len(pc) > 21 else 0.0
            vopr = round(vdoc + vdesc_nf, 2)
            vdesc = round(min(vopr, vdesc_nf + icms), 2)
            cfop = '5102' if icms > 0 else '5405'
            cta = cta06.most_common(1)[0][0] if cta06 else ''
            c175 = _monta(['C175', cfop, _fmt(vopr), _fmt(vdesc), '06', _fmt(vopr - vdesc), '', '', '', '0,00', '06', _fmt(vopr - vdesc), '', '', '', '0,00', cta, ''])
            j = f['i'] + 1
            while j < len(L) and _reg(L[j]) in ('C110', 'C111', 'C112', 'C113', 'C114', 'C115', 'C116', 'C120'):
                j += 1
            L.insert(j, {'n': L[f['i']]['n'], 'txt': c175, 'novo': True})
            antes_c100 = L[f['i']]['txt']
            if len(pc) > 26 and (_num(pc[25]) or _num(pc[26])):
                pc[25], pc[26] = '0,00', '0,00'
                L[f['i']]['txt'] = _monta(pc)
            receita_918 += vopr
            acoes.append({'cat': 'c100sem', 'tipo': 'incluido', 'linha': L[f['i']]['n'], 'registro': 'C175', 'antes': antes_c100, 'depois': c175,
                          'motivo': f"NFC-e {f['num']} sem registro analítico e sem XML: C175 com CST 06 (alíquota zero), CFOP {cfop}, "
                                    f"natureza 918 (bebidas frias – varejista), R$ {_brl(vopr)} — opção marcada na tela"})
            continue
        if f['mod'] == '65':
            # NFC-e (modelo 65) não aceita C170 — o PVA recusa ("não deve ser informado para o modelo de documento do
            # Registro Pai"). O detalhe da NFC-e é o C175, com o CST real da venda: não dá para inventar, só apontar.
            pend.append({'cat': 'c100sem', 'linha': L[f['i']]['n'],
                         'titulo': f"NFC-e {f['num']} (R$ {_brl(f['valor'])}, {f['data'][:2]}/{f['data'][2:4]}) sem registro analítico (C175)",
                         'detalhe': 'NFC-e não aceita item (C170): o detalhe dela é o C175, com o CFOP e o CST de PIS/COFINS reais da venda. '
                                    'Selecione os XMLs das NFC-e no botão "XMLs das notas de saída" e corrija de novo: o corretor monta o C175 pelo XML '
                                    'e a receita entra na apuração.' + (' (O XML desta NFC-e não estava no lote selecionado.)' if ctx.get('xml_lidos') else '')})
            continue
        par = [n for n in nfce.get(k, []) if n != f['num']]   # outra NFC-e do mesmo cliente, dia e valor (nunca a própria nota)
        if not gerar:
            if par and f['oper'] == '1':
                det = (f"Mesmo cliente, mesmo dia e mesmo valor da NFC-e nº {', '.join(par)}: parece NF-e emitida para acobertar a NFC-e (CFOP 5929/6929). "
                       'A receita já está na NFC-e (C175); lançar de novo duplicaria o PIS/COFINS. Confirme pelo XML antes de incluir o item.')
            else:
                det = 'Todo C100 precisa de pelo menos um C170 (Guia Prático da EFD-Contribuições). Confira o XML e lance o item no sistema de origem.'
            pend.append({'cat': 'c100sem', 'linha': L[f['i']]['n'],
                         'titulo': f"NF-e {f['num']} ({tipo}, R$ {_brl(f['valor'])}, {f['data'][:2]}/{f['data'][2:4]}) sem item (C170)", 'detalhe': det})
            continue
        pc = _partes(L[f['i']]['txt'])
        vl_item = round(_num(pc[11]) - _num(pc[17]) - _num(pc[18]) - _num(pc[19]) + _num(pc[13]), 2)
        if vl_item <= 0:
            vl_item = round(_num(pc[11]), 2)
        if f['oper'] == '1':
            cst = '49'
            cfop = '5929' if par else '5949'
            cand = contas_nfce.get(k) or saida_geral
            conta = next((c for c, _ in cand.most_common() if c in analit), '')
        else:
            cst = '70'
            cfop = '1949'
            conta = (ctx.get('conta_entrada') or '').strip()
            conta = conta if conta in analit else ''
        item = ['C170', '1', COD_ITEM_SEM, 'DOCUMENTO SEM ITEM NO ARQUIVO DE ORIGEM', '1,00000', '1', _fmt(vl_item), _fmt(_num(pc[13])), '0', '090', cfop, '',
                '0,00', '0,00', '0,00', '0,00', '0,00', '0,00', '', '', '', '0,00', '0,00', '0,00',
                cst, '0,00', '0,0000', '', '', '0,00', cst, '0,00', '0,0000', '', '', '0,00', conta]
        j = f['i'] + 1
        while j < len(L) and _reg(L[j]) in ('C110', 'C111', 'C112', 'C113', 'C114', 'C115', 'C116', 'C120'):
            j += 1
        novo = {'n': L[f['i']]['n'], 'txt': _monta(item), 'novo': True}
        L.insert(j, novo)
        incluidos.append(novo)
        obs = (f"CFOP 5929: mesmo cliente, dia e valor da NFC-e nº {', '.join(par)} (a receita já está no C175)." if par
               else f"CFOP {cfop} genérico — confira o CFOP no XML.")
        acoes.append({'cat': 'c100sem', 'tipo': 'incluido', 'linha': L[f['i']]['n'], 'registro': 'C170', 'antes': '', 'depois': novo['txt'],
                      'motivo': f"NF-e {f['num']} ({tipo}) sem item: incluído 1 item de R$ {_brl(vl_item)} com CST {cst} (sem PIS/COFINS). {obs}"
                      + ('' if conta else ' Sem conta contábil analítica para preencher: confira.'),
                      'num': f['num'], 'tipo_op': tipo, 'cst': cst, 'cfop': cfop, 'valor': vl_item, 'conta': conta})
    if receita_918 > 0:
        import efd_itens_xml
        for r400, r410, limite in (('M400', 'M410', 400), ('M800', 'M810', 800)):
            efd_itens_xml._soma_rec(L, r400, r410, limite, '06', '918', round(receita_918, 2), acoes, cat='c100sem',
                                    origem='das NFC-e sem C175 incluídas com CST 06 (opção marcada na tela)')
    return L


def _limpa_1100(L, acoes, cat, codigos_sem_m100=False):
    """2.6.9: o 1100/1500 do próprio período que ficou zerado depois de tirar crédito sai do arquivo (o PVA recusa
    "SD_CRED_DISP_EFD: valor informado deve ser maior que zero"), com os 1101/1102 · 1501/1502 dele. Com
    codigos_sem_m100, sai também o de código de crédito que não tem mais M100/M500 e só ficou sobra de arredondamento."""
    per = ''
    if L and _reg(L[0]) == '0000':
        dt = _partes(L[0]['txt'])[5]                 # DT_INI ddmmaaaa
        per = dt[2:8]
    if not per:
        return L
    tem = {'1100': {_partes(l['txt'])[1] for l in L if _reg(l) == 'M100'}, '1500': {_partes(l['txt'])[1] for l in L if _reg(l) == 'M500'}}
    sai = set()
    for i, l in enumerate(L):
        r = _reg(l)
        if r not in ('1100', '1500'):
            continue
        q = _partes(l['txt'])
        if len(q) < 18 or q[1] != per:              # REG, PER_APU_CRED, ORIG, CNPJ_SUC, COD_CRED, 13 valores
            continue
        valores = [_num(x) for x in q[5:18]]
        zerado = all(abs(v) < 0.005 for v in valores)
        sobra = codigos_sem_m100 and q[4] not in tem[r] and _num(q[11]) < 0.10
        if not (zerado or sobra):
            continue
        sai.add(i)
        j = i + 1
        while j < len(L) and _reg(L[j]) in _SUB_1100[r]:
            sai.add(j)
            j += 1
        acoes.append({'cat': cat, 'tipo': 'removido', 'linha': l['n'], 'registro': r, 'antes': l['txt'], 'depois': '(registro removido)',
                      'motivo': (f'Controle do crédito {q[4]} do período ficou zerado depois de retirar o crédito dos itens (o PVA não aceita saldo zero).'
                                 if zerado else f'Crédito {q[4]} não existe mais no {"M100" if r == "1100" else "M500"}: sobrou só arredondamento de R$ {_brl(_num(q[11]))}.')})
    return [l for k, l in enumerate(L) if k not in sai] if sai else L


# ------------------------------------------------------------------ M225/M625 repetidos e 1100/1500 zerado (2.6.9)
# Arquivo que já veio (ou já saiu de uma correção anterior) com dois detalhamentos da redução linear para o mesmo documento:
# o PVA recusa "Duplicidade de ocorrência da chave CST, DET_ALIQ, DESC_AJ, COD_CTA, INFO_COMPL". Os repetidos são somados
# no primeiro (valor e base) — o total do M220/M620 não muda. O 1100/1500 do período zerado sai (com 1101/1102).
def _chave_m225(q):
    return (q[2].strip(), round(_num(q[4]), 4), q[6].strip(), q[7].strip(), (q[8] if len(q) > 8 else '').strip())


def det_m225dup(L):
    out, vistos, grupo = [], {}, None
    for i, l in enumerate(L):
        r = _reg(l)
        if r in ('M220', 'M620'):
            grupo, vistos = i, {}
        elif r in ('M225', 'M625') and grupo is not None:
            k = _chave_m225(_partes(l['txt']))
            if k in vistos:
                out.append({'i': i, 'primeiro': vistos[k], 'reg': r})
            else:
                vistos[k] = i
        elif r[:2] != 'M2' and r[:2] != 'M6':
            grupo = None
        elif r not in ('M225', 'M625'):
            grupo = None if r not in ('M220', 'M620') else grupo
    per = _partes(L[0]['txt'])[5][2:8] if L and _reg(L[0]) == '0000' else ''
    for i, l in enumerate(L):
        if _reg(l) in ('1100', '1500'):
            q = _partes(l['txt'])
            if len(q) >= 18 and q[1] == per and all(abs(_num(x)) < 0.005 for x in q[5:18]):
                out.append({'i': i, 'reg': _reg(l), 'zerado': True})
    return out


def _fix_m225dup(L, acoes, pend, ctx):
    achados = [a for a in det_m225dup(L) if not a.get('zerado')]
    sai = set()
    for a in achados:
        q, p = _partes(L[a['i']]['txt']), _partes(L[a['primeiro']]['txt'])
        antes = L[a['primeiro']]['txt']
        casas = 3 if ',' in p[3] and len(p[3].split(',')[1]) == 3 else 2
        p[1] = _fmt(_num(p[1]) + _num(q[1]))
        p[3] = _fmt(_num(p[3]) + _num(q[3]), casas)
        L[a['primeiro']]['txt'] = _monta(p)
        sai.add(a['i'])
        acoes.append({'cat': 'm225dup', 'tipo': 'alterado', 'linha': L[a['primeiro']]['n'], 'registro': a['reg'], 'antes': antes, 'depois': L[a['primeiro']]['txt'],
                      'motivo': f"{p[6][:70]}: dois detalhamentos iguais da redução linear — somados neste (+ R$ {_brl(_num(q[1]))}, base + {_brl(_num(q[3]))})."})
        acoes.append({'cat': 'm225dup', 'tipo': 'removido', 'linha': L[a['i']]['n'], 'registro': a['reg'], 'antes': L[a['i']]['txt'], 'depois': '(registro removido)',
                      'motivo': 'Detalhamento repetido (mesmo documento, CST, alíquota e conta): o valor foi para o primeiro.'})
    if sai:
        L = [l for k, l in enumerate(L) if k not in sai]
    return _limpa_1100(L, acoes, 'm225dup', codigos_sem_m100=True)


# ------------------------------------------------------------------ alíquota de 10% (LC 224/2025) gravada no item (2.6.6)
# O Domínio grava a redução linear da LC 224/2025 (10% da alíquota básica: 0,1650/0,7600 no não cumulativo, 0,0650/0,3000
# no cumulativo) direto no item, com CST 02 na venda e CST 50 na compra. O PVA recusa: "Devem ser informadas alíquotas
# constantes na Tabela 4.3.10 ... ou na Tabela 4.3.17" e "Para operações com direito a crédito, devem ser informadas
# alíquotas básicas ...". Decisão do Rafael (22/12/2026): são itens de alíquota zero —
#   • VENDA (C170 de saída e C175): CST 06, sem base, alíquota nem valor; receita no M400/M800 do CST 06 (natureza pelo NCM
#     na Tabela 4.3.13; sem NCM, como na NFC-e, 918 — bebidas frias do varejista);
#   • COMPRA (C170 de entrada): CST 73 (aquisição a alíquota zero), sem crédito — o CST 06 é só de saída e o PVA não
#     aceita na entrada; a apuração do crédito (M100/M105, M500/M505) é refeita;
#   • o valor dos 10% NÃO se perde: vai para a redução linear da LC 224 como o arquivo já faz no CST 06 — M220/M620
#     código 11 com um M225/M625 por documento, com a mesma base que estava no item; o M210/M610 com a alíquota de 10%
#     sai; M200/M600 e M205/M605 refeitos.
def _aliq10(L):
    import efd_itens_xml
    reg = efd_itens_xml._regime(L)
    return reg, efd_itens_xml.ALIQ_LC224[reg]


def det_aliq_lc224(L):
    _reg_, (ap, ac) = _aliq10(L)
    out, oper, pai = [], None, None
    for i, l in enumerate(L):
        r = _reg(l)
        if r == 'C100':
            oper, pai = _partes(l['txt'])[1], i
        elif r in ('C010', 'A010', 'D010', 'F010', 'C180', 'C190', 'C380', 'C400', 'C490', 'C500', 'C600'):
            pai = None
        elif r == 'C170' and pai is not None:
            q = _partes(l['txt'])
            if len(q) > 35 and (abs(_num(q[26]) - ap) < 0.00005 or abs(_num(q[32]) - ac) < 0.00005) and _num(q[26]) > 0:
                out.append({'i': i, 'reg': 'C170', 'oper': oper, 'pai': pai})
        elif r == 'C175' and pai is not None:
            q = _partes(l['txt'])
            if len(q) > 15 and (abs(_num(q[6]) - ap) < 0.00005 or abs(_num(q[12]) - ac) < 0.00005) and _num(q[6]) > 0:
                out.append({'i': i, 'reg': 'C175', 'oper': '1', 'pai': pai})
    return out


def _fix_aliq_lc224(L, acoes, pend, ctx):
    achados = det_aliq_lc224(L)
    if not achados:
        return L
    import efd_itens_xml as ex
    reg, (ap, ac) = _aliq10(L)
    prod, est = {}, ''
    for l in L:
        r = _reg(l)
        if r == '0140':
            est = _partes(l['txt'])[3]
        elif r == '0200':
            p = _partes(l['txt'])
            prod[(est, p[1])] = re.sub(r'\D', '', p[7] if len(p) > 7 else '')
    est_de = {}
    est = ''
    for i, l in enumerate(L):
        if _reg(l) in ('C010', 'A010', 'D010', 'F010'):
            est = _partes(l['txt'])[1]
        est_de[i] = est
    tirados, pais = [], defaultdict(lambda: {'PIS': 0.0, 'COFINS': 0.0})
    docs, rec_nat = defaultdict(float), defaultdict(float)
    m02 = {'PIS': [0.0, 0.0, 0.0], 'COFINS': [0.0, 0.0, 0.0]}            # receita, base, contribuição
    for f in achados:
        q = _partes(L[f['i']]['txt'])
        antes = L[f['i']]['txt']
        pc = _partes(L[f['pai']]['txt'])
        if f['reg'] == 'C170' and f['oper'] == '0':
            t = _credito_do_c170(q)
            tirados += t
            for x in t:
                pais[f['pai']][x['trib']] += x['valor']
            cst_antes = q[24]
            _zera_pis_cofins(q, '73')
            motivo = (f"NF {pc[7]} (entrada), item {q[1]}: CST {cst_antes} com 10% da alíquota básica (redução linear da LC 224 gravada no item) — "
                      f"item de alíquota zero → CST 73 (aquisição a alíquota zero), sem base e sem crédito.")
        else:
            if f['reg'] == 'C170':
                vi, base, vp, vc, cst_antes = _num(q[6]), _num(q[25]), _num(q[29]), _num(q[35]), q[24]
                ncm = prod.get((est_de.get(f['i'], ''), q[2]), '')
                _zera_pis_cofins(q, '06')
            else:
                vi, base, vp, vc, cst_antes, ncm = _num(q[2]), _num(q[5]), _num(q[9]), _num(q[15]), q[4], ''
                q[4] = q[10] = '06'
                q[5] = q[11] = '0,00'
                q[6] = q[7] = q[8] = q[12] = q[13] = q[14] = ''
                q[9] = q[15] = '0,00'
            nat = (ex._nat_ncm('06', ncm, pc[9]) if ncm else '') or '918'
            rec_nat[nat] += vi
            docs[f['pai']] += base
            pais[f['pai']]['PIS'] += vp
            pais[f['pai']]['COFINS'] += vc
            for trib, v in (('PIS', vp), ('COFINS', vc)):
                m02[trib][0] += vi
                m02[trib][1] += base
                m02[trib][2] += v
            motivo = (f"{'NFC-e' if pc[4] == '65' else 'NF-e'} {pc[7]}, {f['reg']}: CST {cst_antes} com 10% da alíquota básica (redução linear da LC 224 "
                      f"gravada no item) → CST 06 (alíquota zero), natureza {nat}, sem base, alíquota e valor. Os 10% (base R$ {_brl(base)}) "
                      f"vão para o M225/M625 da redução linear.")
        L[f['i']]['txt'] = _monta(q)
        acoes.append({'cat': 'aliq_lc224', 'tipo': 'alterado', 'linha': L[f['i']]['n'], 'registro': f['reg'], 'antes': antes, 'depois': L[f['i']]['txt'], 'motivo': motivo})
    # C100: PIS/COFINS sem o que saiu dos itens
    for i, v in pais.items():
        pc = _partes(L[i]['txt'])
        antes = L[i]['txt']
        for trib, pos in (('PIS', 25), ('COFINS', 26)):
            if v[trib] and len(pc) > pos:
                pc[pos] = _fmt(max(0.0, _num(pc[pos]) - v[trib]))
        if pc != _partes(antes):
            L[i]['txt'] = _monta(pc)
    lista_lc = [(_partes(L[i]['txt'])[8], _partes(L[i]['txt'])[9], round(b, 2)) for i, b in docs.items() if b > 0]
    # crédito das compras
    L = _tira_credito(L, tirados, acoes, pend, ctx, 'aliq_lc224')
    # sobra de arredondamento no crédito de 10% sem base (e sem nada descontado): sai
    sobra = set()
    for r100, al in (('M100', ap), ('M500', ac)):
        for i, l in enumerate(L):
            if _reg(l) != r100:
                continue
            q = _partes(l['txt'])
            if abs(_num(q[4]) - al) < 0.00005 and _num(q[3]) < 0.005 and _num(q[13]) < 0.005 and _num(q[7]) < 0.10 \
                    and not (i + 1 < len(L) and _reg(L[i + 1]) in ('M105', 'M505', 'M110', 'M510')):
                sobra.add(i)
                acoes.append({'cat': 'aliq_lc224', 'tipo': 'removido', 'linha': l['n'], 'registro': r100, 'antes': l['txt'], 'depois': '(registro removido)',
                              'motivo': f'Crédito com a alíquota de 10% ficou sem base (sobra de arredondamento de R$ {_brl(_num(q[7]))}, nada descontado).'})
    if sobra:
        L = [l for k, l in enumerate(L) if k not in sobra]
    L = _limpa_1100(L, acoes, 'aliq_lc224', codigos_sem_m100=True)
    # M210/M610 da alíquota de 10%: sai (ou é reduzido)
    cc = '52' if reg == 'cum' else '02'
    remover = set()
    for trib, r210, al in (('PIS', 'M210', ap), ('COFINS', 'M610', ac)):
        rv, bv, vv = (round(x, 2) for x in m02[trib])
        if not (rv or vv):
            continue
        idx = [i for i, l in enumerate(L) if _reg(l) == r210 and abs(_num(_partes(l['txt'])[7]) - al) < 0.00005]
        if not idx:
            pend.append({'cat': 'aliq_lc224', 'linha': None, 'titulo': f'{r210} com alíquota {_fmt(al, 4)} não encontrado',
                         'detalhe': f'Os itens corrigidos tinham R$ {_brl(vv)} de {trib}; confira a apuração no PVA.'})
            continue
        i = idx[0]
        p = _partes(L[i]['txt'])
        antes = L[i]['txt']
        p[2] = _fmt(max(0.0, _num(p[2]) - rv))
        p[3] = _fmt(max(0.0, _num(p[3]) - bv))
        p[6] = _fmt(max(0.0, _num(p[6]) - bv))
        p[10] = _fmt(max(0.0, _num(p[10]) - vv))
        p[15] = _fmt(max(0.0, _num(p[15]) - vv))
        filhos = i + 1 < len(L) and _reg(L[i + 1])[:2] == r210[:2] and _reg(L[i + 1])[2:] in ('11', '15', '20', '25', '30')
        if all(_num(p[k]) < 0.005 for k in (2, 3, 10, 15)) and not filhos:
            remover.add(i)
            acoes.append({'cat': 'aliq_lc224', 'tipo': 'removido', 'linha': L[i]['n'], 'registro': r210, 'antes': antes, 'depois': '(registro removido)',
                          'motivo': f'A apuração com a alíquota de 10% ({_fmt(al, 4)}) ficou sem receita: o valor passou para a redução linear (M220/M225).'})
        else:
            L[i]['txt'] = _monta(p)
            acoes.append({'cat': 'aliq_lc224', 'tipo': 'alterado', 'linha': L[i]['n'], 'registro': r210, 'antes': antes, 'depois': L[i]['txt'],
                          'motivo': f'Sem os itens corrigidos: − R$ {_brl(rv)} de receita e − R$ {_brl(vv)} de {trib}.'})
    if remover:
        L = [l for k, l in enumerate(L) if k not in remover]
    # receita de alíquota zero (CST 06) por natureza
    for nat, v in sorted(rec_nat.items()):
        for r400, r410, limite in (('M400', 'M410', 400), ('M800', 'M810', 800)):
            ex._soma_rec(L, r400, r410, limite, '06', nat, round(v, 2), acoes, cat='aliq_lc224', origem='dos itens que passaram para CST 06')
    # os 10% vão para a redução linear (M220/M225 e M620/M625), documento a documento
    lc = ex.lc224_inclui(L, lista_lc, reg, acoes, 'aliq_lc224', 'dos itens que tinham a alíquota de 10% gravada')
    if lista_lc and not lc:
        pend.append({'cat': 'aliq_lc224', 'linha': None, 'titulo': 'Redução linear (LC 224) não incluída',
                     'detalhe': 'A competência é anterior a 04/2026 ou não há M210/M610 do código básico: confira se a redução linear se aplica.'})
    for trib in ('PIS', 'COFINS'):
        _recalc_m200(L, trib, ctx, 'Recalculado depois de passar a alíquota de 10% (LC 224) dos itens para a redução linear.')
    ex._acerta_m205(L, reg)
    return L


# ------------------------------------------------------------------ 0200 do DOCSEMITEM em cada estabelecimento (2.4.32)
# Na EFD-Contribuições o 0200 é filho do 0140: cada estabelecimento (C010) só enxerga os itens do próprio 0140. Antes o
# cadastro ia só no último 0140 e o PVA acusava "Código do item inválido" nas notas dos outros estabelecimentos.
def _blocos_0140(L):
    """{cnpj: (índice do 0140, índice do fim do bloco)}"""
    out, cur = {}, None
    for i, l in enumerate(L):
        r = _reg(l)
        if r == '0140':
            if cur:
                out[cur[0]] = (cur[1], i - 1)
            cur = (_partes(l['txt'])[3], i)
        elif cur and r and not (r.startswith('01') or r.startswith('02') or r.startswith('04')):
            out[cur[0]] = (cur[1], i - 1)
            cur = None
    if cur:
        out[cur[0]] = (cur[1], len(L) - 1)
    return out


def det_0200_sem(L):
    usa, est = set(), ''
    for l in L:
        r = _reg(l)
        if r in ('C010', 'A010', 'D010', 'F010'):
            est = _partes(l['txt'])[1]
        elif r == 'C170' and _partes(l['txt'])[2] == COD_ITEM_SEM:
            usa.add(est)
    out = []
    for cnpj, (a, b) in _blocos_0140(L).items():
        if cnpj in usa and not (any(_reg(L[k]) == '0200' and _partes(L[k]['txt'])[1] == COD_ITEM_SEM for k in range(a, b + 1))
                                and any(_reg(L[k]) == '0190' and _partes(L[k]['txt'])[1] == '1' for k in range(a, b + 1))):
            out.append({'cnpj': cnpj, 'a': a, 'b': b})
    return out


def _fix_0200_sem(L, acoes, pend, ctx):
    for f in sorted(det_0200_sem(L), key=lambda x: -x['a']):          # de baixo para cima
        if not any(_reg(L[k]) == '0190' and _partes(L[k]['txt'])[1] == '1' for k in range(f['a'], f['b'] + 1)):
            # a unidade "1" do item genérico precisa existir no 0190 do mesmo estabelecimento
            pu = max([k for k in range(f['a'], f['b'] + 1) if _reg(L[k]) in ('0145', '0150', '0190')] or [f['a']])
            L.insert(pu + 1, {'n': L[pu]['n'], 'txt': _monta(['0190', '1', 'UNIDADE']), 'novo': True})
            f['b'] += 1
            acoes.append({'cat': 'c100sem', 'tipo': 'incluido', 'linha': L[pu]['n'], 'registro': '0190', 'antes': '', 'depois': '|0190|1|UNIDADE|',
                          'motivo': 'Unidade "1" do item das notas sem item, que não existia neste estabelecimento.', 'num': '', 'tipo_op': '', 'cst': '', 'cfop': '', 'valor': 0, 'conta': ''})
        if any(_reg(L[k]) == '0200' and _partes(L[k]['txt'])[1] == COD_ITEM_SEM for k in range(f['a'], f['b'] + 1)):
            continue
        pos = max([k for k in range(f['a'], f['b'] + 1) if _reg(L[k]) in ('0150', '0190', '0200')] or [f['a']])
        novo = {'n': L[pos]['n'], 'txt': _monta(['0200', COD_ITEM_SEM, 'DOCUMENTO SEM ITEM NO ARQUIVO DE ORIGEM', '', '', '1', '99', '', '', '', '', '']), 'novo': True}
        L.insert(pos + 1, novo)
        cn = f['cnpj']
        acoes.append({'cat': 'c100sem', 'tipo': 'incluido', 'linha': novo['n'], 'registro': '0200', 'antes': '', 'depois': novo['txt'],
                      'motivo': f'Cadastro do item das notas sem item no estabelecimento {cn[:2]}.{cn[2:5]}.{cn[5:8]}/{cn[8:12]}-{cn[12:]} (o 0200 é de cada 0140).',
                      'num': '', 'tipo_op': '', 'cst': '', 'cfop': '', 'valor': 0, 'conta': ''})
    return L


# ------------------------------------------------------------------ devolução de venda com CST 98 (2.4.32)
# Devolução de venda (CFOP x201/x202/x410/x411/x660…) com base e crédito calculados mas CST 98 ("outras operações de
# entrada"): o PVA leva para o M105/M505 com natureza 12 e CST 98, que não é CST de crédito ("Código inválido") e o M100
# deixa de bater com a soma dos M105. O crédito da devolução de venda tributada é do art. 3º, VIII, das Leis 10.637/2002
# e 10.833/2003: o CST correto é o 50 (crédito vinculado à receita tributada no mercado interno), o mesmo que a própria
# escrituração usa nas demais devoluções. O valor do crédito não muda (já estava no M100).
CFOP_DEV_VENDA = {f'{u}{s}' for u in '123' for s in ('201', '202', '203', '204', '410', '411', '660', '661', '662')}
CST_CRED = {f'{n:02d}' for n in list(range(50, 57)) + list(range(60, 67))}


def det_dev98(L):
    out = []
    for i, pc, its in _blocos_c100(L):
        if pc[1] != '0':
            continue
        for j in its:
            q = _partes(L[j]['txt'])
            if len(q) > 35 and q[10] in CFOP_DEV_VENDA and (q[24] in ('98', '99') and _num(q[29]) > 0 or q[30] in ('98', '99') and _num(q[35]) > 0):
                out.append({'i': j, 'num': pc[7], 'cfop': q[10]})
    for i, l in enumerate(L):
        if _reg(l) in ('M105', 'M505'):
            q = _partes(l['txt'])
            if q[1] == '12' and q[2] not in CST_CRED:
                out.append({'i': i, 'm105': True})
    return out


def _fix_dev98(L, acoes, pend, ctx):
    achados = det_dev98(L)
    if not achados:
        return L
    for f in [x for x in achados if not x.get('m105')]:
        q = _partes(L[f['i']]['txt'])
        antes = L[f['i']]['txt']
        if q[24] in ('98', '99') and _num(q[29]) > 0:
            q[24] = '50'
        if q[30] in ('98', '99') and _num(q[35]) > 0:
            q[30] = '50'
        L[f['i']]['txt'] = _monta(q)
        acoes.append({'cat': 'dev98', 'tipo': 'alterado', 'linha': L[f['i']]['n'], 'registro': 'C170', 'antes': antes, 'depois': L[f['i']]['txt'],
                      'motivo': f"NF-e {f['num']} (CFOP {f['cfop']}, devolução de venda) com crédito calculado e CST 98: CST 50 (Leis 10.637/2002 e 10.833/2003, art. 3º, VIII)."})
    # M105/M505 da natureza 12 com CST que não é de crédito: junta no CST 50 da mesma natureza (ou troca o CST)
    remover = set()
    for reg in ('M105', 'M505'):
        idx = [i for i, l in enumerate(L) if _reg(l) == reg]
        for i in idx:
            q = _partes(L[i]['txt'])
            if q[1] != '12' or q[2] in CST_CRED:
                continue
            alvo = next((k for k in idx if k != i and k not in remover and _partes(L[k]['txt'])[1] == '12' and _partes(L[k]['txt'])[2] == '50'), None)
            antes = L[i]['txt']
            if alvo is None:
                q[2] = '50'
                L[i]['txt'] = _monta(q)
                acoes.append({'cat': 'dev98', 'tipo': 'alterado', 'linha': L[i]['n'], 'registro': reg, 'antes': antes, 'depois': L[i]['txt'],
                              'motivo': f'{reg} da natureza 12 (devolução de venda) com CST {_partes(antes)[2]}: CST 50, como nos documentos.'})
                continue
            t = _partes(L[alvo]['txt'])
            antes_t = L[alvo]['txt']
            for k in (3, 4, 5, 6, 7, 8):
                if len(t) > k and len(q) > k and (t[k].strip() or q[k].strip()):
                    t[k] = _fmt(_num(t[k]) + _num(q[k])) if k < 7 else (str(_num(t[k]) + _num(q[k])).replace('.', ','))
            L[alvo]['txt'] = _monta(t)
            remover.add(i)
            acoes.append({'cat': 'dev98', 'tipo': 'agrupado', 'linha': [L[alvo]['n'], L[i]['n']], 'registro': reg, 'antes': antes_t + ' + ' + antes, 'depois': L[alvo]['txt'],
                          'motivo': f'{reg} da natureza 12 com CST {_partes(antes)[2]} juntado ao CST 50 da mesma natureza (a base do M100 já incluía esse valor).'})
    if remover:
        L = [l for k, l in enumerate(L) if k not in remover]
    return L


# ------------------------------------------------------------------ código de receita do M205/M605 (2.4.32)
# Tabelas 4.4.1 (PIS) e 4.4.2 (COFINS): 6 dígitos (código + extensão). O NUM_CAMPO diz de qual campo do M200/M600 vem o
# valor: 08 = contribuição não cumulativa (PIS 6912-01, COFINS 5856-01); 12 = cumulativa (PIS 8109-02, COFINS 2172-01).
# O Domínio às vezes grava só 4 dígitos ou o código do outro regime ("8109" no campo 08 de empresa não cumulativa).
_COD_REC = {('M205', '08'): '691201', ('M205', '12'): '810902', ('M605', '08'): '585601', ('M605', '12'): '217201'}
_BASES_PADRAO = {'6912', '8109', '5856', '2172'}


def det_codrec(L):
    out = []
    for i, l in enumerate(L):
        r = _reg(l)
        if r in ('M205', 'M605'):
            q = _partes(l['txt'])
            certo = _COD_REC.get((r, q[1]))
            cod = re.sub(r'\D', '', q[2])
            if certo and cod != certo and (len(cod) != 6 or cod[:4] in _BASES_PADRAO):
                out.append({'i': i, 'reg': r, 'campo': q[1], 'de': q[2], 'para': certo})
    return out


def _fix_codrec(L, acoes, pend, ctx):
    for f in det_codrec(L):
        q = _partes(L[f['i']]['txt'])
        antes = L[f['i']]['txt']
        q[2] = f['para']
        L[f['i']]['txt'] = _monta(q)
        rot = {'691201': 'PIS não cumulativo', '810902': 'PIS cumulativo', '585601': 'COFINS não cumulativo', '217201': 'COFINS cumulativo'}[f['para']]
        acoes.append({'cat': 'codrec', 'tipo': 'alterado', 'linha': L[f['i']]['n'], 'registro': f['reg'], 'antes': antes, 'depois': L[f['i']]['txt'],
                      'motivo': f"Código de receita {f['de']} → {f['para'][:4]}-{f['para'][4:]} ({rot}): o campo {f['campo']} do {'M200' if f['reg'] == 'M205' else 'M600'} é da contribuição {'não cumulativa' if f['campo'] == '08' else 'cumulativa'} (Tabela 4.4.{'1' if f['reg'] == 'M205' else '2'})."})
    return L


def _aprender_cfop(L):
    c = defaultdict(Counter)
    cods = _cods_0400(L)
    for l in L:
        if _reg(l) == 'C170':
            p = _partes(l['txt'])
            if len(p) > 35 and p[11] in cods:
                c[p[10]][p[11]] += 1
    return c


def _resolve_cod_nat(cfop, aprendido, cods):
    def topo(cf):
        cnt = aprendido.get(cf)
        if cnt:
            cod, q = cnt.most_common(1)[0]
            if q / sum(cnt.values()) >= 0.9:
                return cod, q
        return None, 0
    cod, q = topo(cfop)
    if cod:
        return cod, f'aprendido neste arquivo: itens com CFOP {cfop} já usam {cod}', False
    irmao = {'1': '2', '2': '1', '5': '6', '6': '5'}.get(cfop[:1])
    if irmao:
        cod, q = topo(irmao + cfop[1:])
        if cod:
            return cod, f'CFOP irmão {irmao + cfop[1:]} já usa {cod} neste arquivo', False
    cod = _MAPA_COD_NAT_ACUMULADOR.get(cfop)
    if cod and cod in cods:
        return cod, f'mapa de acumuladores do SPED Fiscal (CFOP {cfop} → {cod}, já cadastrado no 0400)', False
    cod = _MAPA_COD_NAT_POR_CFOP.get(cfop)
    if cod and (cod in cods or cod in _COD_NAT_NOVOS):
        return cod, f'mapa padrão do SPED Fiscal (CFOP {cfop} → {cod})', cod not in cods
    return None, '', False


def _fix_natureza(L, acoes, pend, ctx):
    achados = det_natureza(L)
    if not achados:
        return L
    cods = _cods_0400(L)
    aprendido = _aprender_cfop(L)
    novos_0400 = {}
    por_cfop = defaultdict(list)
    for f in achados:
        por_cfop[f['cfop']].append(f)
    for cfop, lista in por_cfop.items():
        cod, regra, criar = _resolve_cod_nat(cfop, aprendido, cods)
        if not cod:
            pend.append({'cat': 'natureza', 'qtd': len(lista), 'linha': L[lista[0]['i']]['n'], 'titulo': f'{len(lista)} item(ns) com CFOP {cfop} e natureza {lista[0]["cod"]} sem cadastro no 0400',
                         'detalhe': 'Não achei um acumulador para esse CFOP neste arquivo nem nos mapas do SPED Fiscal. Cadastre no 0400 ou informe a natureza.'})
            continue
        if criar:
            novos_0400[cod] = _COD_NAT_NOVOS[cod]
        for f in lista:
            l = L[f['i']]
            p = _partes(l['txt'])
            antes = l['txt']
            p[11] = cod
            l['txt'] = _monta(p)
            acoes.append({'cat': 'natureza', 'tipo': 'alterado', 'linha': l['n'], 'registro': 'C170', 'antes': antes, 'depois': l['txt'],
                          'motivo': f"COD_NAT {f['cod']} não existe no 0400 → {cod} ({regra}).", 'item': f['item'], 'descr': f['descr'], 'cfop': cfop,
                          'cod_antes': f['cod'], 'cod_depois': cod, 'regra': regra})
    if novos_0400:
        ult = max(i for i, l in enumerate(L) if _reg(l) == '0400')
        for k, (cod, nome) in enumerate(sorted(novos_0400.items())):
            rec = _monta(['0400', cod, nome])
            L.insert(ult + 1 + k, {'n': None, 'txt': rec, 'novo': True})
            acoes.append({'cat': 'natureza', 'tipo': 'incluido', 'linha': None, 'registro': '0400', 'antes': '(não existia)', 'depois': rec,
                          'motivo': f'Natureza {cod} ({nome}) cadastrada no 0400, igual ao corretor do SPED Fiscal.', 'cod_novo': cod})
    return L


def _fix_m105(L, acoes, pend, ctx):
    for e in ctx.get('pva', {}).get('m105', []):
        r105 = 'M105' if e['tributo'] == 'PIS' else 'M505'
        alvo = next((i for i, l in enumerate(L) if _reg(l) == r105 and _partes(l['txt'])[1] == e['nat'] and _partes(l['txt'])[2] == e['cst']), None)
        if alvo is None:
            continue
        p = _partes(L[alvo]['txt'])
        atual = _num(p[3])
        item = {'cat': 'm105', 'registro': r105, 'nat': e['nat'], 'cst': e['cst'], 'esperado': e['esperado'], 'no_arquivo': atual, 'conteudo_pva': e['conteudo'], 'linha': L[alvo]['n']}
        if abs(atual - e['esperado']) < 0.005:
            item.update({'tipo': 'ja_correto', 'antes': L[alvo]['txt'], 'depois': L[alvo]['txt'],
                         'motivo': f"O arquivo já traz o valor esperado pelo PVA ({_brl(e['esperado'])}); o relatório foi gerado de uma versão anterior (tinha {_brl(e['conteudo'])})."})
        else:
            antes = L[alvo]['txt']
            cum = _num(p[4])
            p[3], p[5], p[6] = _fmt(e['esperado']), _fmt(e['esperado'] - cum), _fmt(e['esperado'] - cum)
            L[alvo]['txt'] = _monta(p)
            item.update({'tipo': 'alterado', 'antes': antes, 'depois': L[alvo]['txt'],
                         'motivo': f"Base do crédito da natureza {e['nat']}/CST {e['cst']} ajustada de {_brl(atual)} para {_brl(e['esperado'])} (valor esperado pelo PVA)."})
        acoes.append(item)
    return L


# 2.4.47 — M410/M810 com natureza de outra tabela sob CST 02/04 (monofásico, tabela 4.3.10): quando o código identifica
# o produto sem dúvida, a natureza certa dentro da própria 4.3.10 é a de REVENDA (o CST e o valor não mudam):
#   combustíveis (GLP, diesel, QAV, etanol, biodiesel, gasolina, GNV)  → 001  Revenda de combustíveis – alíquota zero
#   perfumaria / higiene (monofásicos)                                → 002  Revenda de fármacos e perfumarias
#   veículos, autopeças, pneus                                         → 003  Revenda de veículos, máquinas e autopeças
_NAT_REVENDA_4310 = {
    '001': {('4.3.13', c) for c in ('203', '204', '216', '217', '218', '219', '220', '221', '222', '224', '225', '226', '229')}
           | {('4.3.15', c) for c in ('101', '102', '201')} | {('4.3.12', c) for c in ('401', '402', '403')},
    '002': {('4.3.12', '409')},
    '003': {('4.3.12', c) for c in ('201', '404', '405', '406')},
}
_NOME_4310 = {'001': 'Revenda de combustíveis – alíquota zero', '002': 'Revenda de fármacos e perfumarias – alíquota zero',
              '003': 'Revenda de veículos, máquinas e autopeças – alíquota zero'}


def _nat_revenda(nat):
    for novo, cods in _NAT_REVENDA_4310.items():
        if any(c == nat and t in _TABELAS_NATUREZA and nat in _TABELAS_NATUREZA[t]['itens'] for t, c in cods):
            return novo
    return ''


def _orient_m410(cst, nat, existe_em):
    """Orientação da pendência, conforme o código e o CST (o arquivo não traz os itens das NFC-e — C175 —, então a troca
    do CST precisa ser feita no cadastro do produto e o arquivo gerado de novo, ou pelos XMLs das NFC-e)."""
    c2 = cst.zfill(2)
    if nat in ('000', ''):
        return ('A natureza não foi informada no cadastro do produto (000 não existe em nenhuma tabela). Informe a natureza '
                'do produto no cadastro e gere o arquivo de novo.')
    if nat == '918':
        return ('918 é a venda de bebidas frias por varejista: alíquota zero, CST 06 (Tabela 4.3.13). A própria Tabela 4.3.10 '
                'manda escriturar a revenda de bebidas frias por varejista com o código 918 da 4.3.13 (art. 28 da Lei 13.097/2015). '
                f'Troque o CST do produto de {c2} para 06 no cadastro.')
    if nat == '914':
        return ('914 é a venda de água mineral natural (2201.10.00 Ex 01 e Ex 02): alíquota zero, CST 06 (Tabela 4.3.13). '
                f'Troque o CST do produto de {c2} para 06 no cadastro.')
    rev = _nat_revenda(nat)
    if rev and c2 not in ('02', '04'):
        return (f'O código {nat} é de produto monofásico ({_NOME_4310[rev].lower()}). Na revenda, o CST é 04 com a natureza {rev} '
                f'(Tabela 4.3.10), não {c2}. Troque o CST do produto para 04 no cadastro.')
    if nat == '003' and c2 not in ('02', '04'):
        return (f'003 é a revenda de veículos, máquinas e autopeças (monofásico): CST 04 (Tabela 4.3.10), não {c2}. '
                'Troque o CST do produto para 04 no cadastro.')
    if nat in ('001', '002') and c2 not in ('02', '04'):
        return (f'{nat} é revenda de produto monofásico ({_NOME_4310[nat].lower()}): CST 04 (Tabela 4.3.10), não {c2}. '
                'Troque o CST do produto para 04 no cadastro.')
    onde = '; '.join(existe_em) or 'nenhuma das tabelas'
    return f'O código {nat} não existe na tabela do CST {c2}. Ele existe em: {onde}. Confira o CST e a natureza no cadastro do produto.'


def _fix_m410(L, acoes, pend, ctx):
    # 1) corrige sozinho o que é certo: natureza de produto monofásico sob CST 02/04 → código de revenda da 4.3.10
    cst, bloco = '', None
    blocos = []
    for i, l in enumerate(L):
        r = _reg(l)
        if r in ('M400', 'M800'):
            cst = _partes(l['txt'])[1]
            bloco = {'cst': cst, 'pai': i, 'filhos': []}
            blocos.append(bloco)
        elif r in ('M410', 'M810') and bloco is not None:
            bloco['filhos'].append(i)
        elif r not in ('M410', 'M810'):
            bloco = None if r not in ('M400', 'M800') else bloco
    apagar = set()
    for b in blocos:
        c2 = b['cst'].zfill(2)
        if c2 not in ('02', '04'):
            continue
        itens = _TABELAS_NATUREZA.get('4.3.10', {}).get('itens', {})
        for i in b['filhos']:
            p = _partes(L[i]['txt'])
            nat = p[1]
            if nat in itens:
                continue
            novo = _nat_revenda(nat)
            if not novo:
                continue
            reg = _reg(L[i])
            antes = L[i]['txt']
            alvo = next((k for k in b['filhos'] if k != i and k not in apagar and _partes(L[k]['txt'])[1] == novo
                         and _partes(L[k]['txt'])[3:4] == p[3:4]), None)
            motivo = (f'Natureza {nat} ({_onde_existe(nat)[0] if _onde_existe(nat) else "outra tabela"}) sob CST {c2}: na revenda o código '
                      f'certo é {novo} da Tabela 4.3.10 ({_NOME_4310[novo]}). O CST e o valor não mudam.')
            if alvo is not None:
                pa = _partes(L[alvo]['txt'])
                antes_alvo = L[alvo]['txt']
                pa[2] = _fmt(_num(pa[2]) + _num(p[2]))
                L[alvo]['txt'] = _monta(pa)
                apagar.add(i)
                acoes.append({'cat': 'm410', 'tipo': 'alterado', 'linha': L[alvo]['n'], 'registro': reg, 'antes': antes + '  +  ' + antes_alvo,
                              'depois': L[alvo]['txt'], 'motivo': motivo + f' Somado à linha da natureza {novo} que já existia (mesma conta).',
                              'cst': c2, 'nat_antes': nat, 'nat_depois': novo, 'valor': _num(p[2])})
            else:
                p[1] = novo
                L[i]['txt'] = _monta(p)
                acoes.append({'cat': 'm410', 'tipo': 'alterado', 'linha': L[i]['n'], 'registro': reg, 'antes': antes, 'depois': L[i]['txt'],
                              'motivo': motivo, 'cst': c2, 'nat_antes': nat, 'nat_depois': novo, 'valor': _num(p[2])})
    if apagar:
        L = [l for k, l in enumerate(L) if k not in apagar]
    # 2) o resto fica como pendência, com a orientação certa para cada caso
    for f in det_m410(L):
        pend.append({'cat': 'm410', 'linha': L[f['i']]['n'], 'titulo': f"{f['reg']}: natureza {f['nat']} sob CST {f['cst']} (R$ {_brl(f['valor'])})",
                     'detalhe': _orient_m410(f['cst'], f['nat'], f['existe_em']),
                     'reg': f['reg'], 'cst': f['cst'], 'nat': f['nat'], 'valor': f['valor'], 'existe_em': f['existe_em']})
    return L


def _recontar(L, acoes):
    cont, por_bloco = _esperados_contadores(L)
    antigos = {}
    for l in L:
        r = _reg(l)
        p = _partes(l['txt'])
        if r == '9900' and len(p) > 2:
            antigos['9900 ' + p[1]] = int(_num(p[2]))
        elif r.endswith('990') and len(p) > 1:
            antigos[r] = int(_num(p[1]))
        elif r == '9999':
            antigos[r] = int(_num(p[1]))
    ordem = [p[1] for l in L if _reg(l) == '9900' for p in [_partes(l['txt'])] if len(p) > 2]
    corpo = [l for l in L if not _reg(l).startswith('9')]
    vistos = list(dict.fromkeys(_reg(l) for l in corpo))
    regs = [r for r in ordem if r in vistos and r not in ('9001', '9900', '9990', '9999')] + [r for r in vistos if r not in ordem]
    regs += ['9001', '9900', '9990', '9999']
    n9900 = len(regs)
    bloco9 = [{'n': None, 'txt': '|9001|0|', 'novo': False}]
    qtd = dict(cont)
    qtd.update({'9001': 1, '9900': n9900, '9990': 1, '9999': 1})
    for r in regs:
        bloco9.append({'n': None, 'txt': _monta(['9900', r, str(qtd[r])]), 'novo': False})
    bloco9.append({'n': None, 'txt': _monta(['9990', str(n9900 + 3)]), 'novo': False})
    for l in corpo:
        r = _reg(l)
        if r.endswith('990'):
            l['txt'] = _monta([r, str(por_bloco.get(r[0], 0))])
    total = len(corpo) + len(bloco9) + 1
    bloco9.append({'n': None, 'txt': _monta(['9999', str(total)]), 'novo': False})
    novos = {'9900 ' + r: qtd[r] for r in regs}
    novos.update({r: por_bloco.get(r[0], 0) for r in {_reg(l) for l in corpo if _reg(l).endswith('990')}})
    novos.update({'9990': n9900 + 3, '9999': total})
    mudou = []
    for k, v in novos.items():
        a = antigos.get(k)
        if (a is not None and a != v) or (a is None and k.startswith('9900 ')):
            mudou.append({'reg': k, 'antes': a, 'depois': v})
    for m in mudou:
        acoes.append({'cat': 'contadores', 'tipo': 'alterado', 'linha': None, 'registro': m['reg'], 'antes': m['antes'], 'depois': m['depois'],
                      'motivo': 'Contador recalculado depois das correções.'})
    return corpo + bloco9


# ------------------------------------------------------------------ PVA (PDF de erros)
def ler_erros_pva(caminho):
    import pdfplumber
    with pdfplumber.open(caminho) as pdf:
        texto = '\n'.join((p.extract_text() or '') for p in pdf.pages)
    m = re.search(r'Total de Erros\s+(\d+)', texto)
    if not m:
        raise ValueError('não parece ser o relatório "Pendências de Validação" do PVA')
    total = int(m.group(1))
    cnpj = re.search(r'CNPJ:\s*([\d./-]+)', texto)
    i = texto.find('Total de Erros')
    j = texto.find('\nERROS', i)
    resumo = texto[i:j if j > 0 else i + 3000]
    cats = [('CPF inválido', 'cpf'), ('maior ou igual à soma', 'c100'), ('Duplicidade de ocorrência', 'dup'), ('somatório dos registros M205', 'msoma'),
            ('Código da natureza inválido', 'natureza'), ('somatório dos valores das bases', 'm105'), ('Natureza da Receita inválida', 'm410'), ('conta contábil analítica', 'cta')]
    por_cat = {}
    for linha in resumo.split('\n'):
        q = re.search(r'(\d+)\s*$', linha)
        for chave, cat in cats:
            if chave in linha and q:
                por_cat[cat] = int(q.group(1))
    m105 = []
    for mm in re.finditer(r'(\d{3,8})\s+VL_BC_[A-Z_]+\s+([\d.]+,\d{2})\s+([\d.]+,\d{2})\s+M([15])05\s+\|M[15]05\|(\d{2})\|(\d{2})\|', texto):
        m105.append({'linha': int(mm.group(1)), 'tributo': 'PIS' if mm.group(4) == '1' else 'COFINS', 'esperado': _num(mm.group(2)),
                     'conteudo': _num(mm.group(3)), 'nat': mm.group(5), 'cst': mm.group(6)})
    return {'total': total, 'por_cat': por_cat, 'm105': m105, 'cnpj': re.sub(r'\D', '', cnpj.group(1)) if cnpj else ''}


# ------------------------------------------------------------------ orquestração
import efd_apuracao  # noqa: E402  (2.4.56: alíquota do regime e apuração pelos documentos)


def corrigir_efd(texto, pva=None, nome_arquivo='sped.txt', hoje='', conta_ajuste='', conta_uso='359', conta_entrada='55', itens_genericos=False, incluir_0500=False, incluir_0900=False, xmls=None, nfce_918=False):
    L, eol, termina = _ler(texto)
    ctx = {'pva': pva or {}, 'hoje': hoje or '', 'ajustes': [], 'mapa_n': {}, 'conta_ajuste': conta_ajuste or '',
           'conta_uso': conta_uso or '', 'conta_entrada': conta_entrada or '', 'itens_genericos': itens_genericos, 'nfce_918': bool(nfce_918),
           'incluir_0500': incluir_0500, 'incluir_0900': incluir_0900}
    p0 = _partes(L[0]['txt']) if L and _reg(L[0]) == '0000' else []
    empresa = {'nome': p0[7] if len(p0) > 7 else '', 'cnpj': p0[8] if len(p0) > 8 else '', 'ini': p0[5] if len(p0) > 5 else '', 'fim': p0[6] if len(p0) > 6 else ''}
    avisos = []
    if pva and pva.get('cnpj') and empresa['cnpj'] and pva['cnpj'] != empresa['cnpj']:
        avisos.append(f"O relatório do PVA é do CNPJ {pva['cnpj']}, mas o SPED é do CNPJ {empresa['cnpj']}.")
    antes = {
        'cpf': det_cpf(L), 'c100': det_c100(L), 'c175dup': det_c175dup(L), 'mdup': det_mdup(L), 'msoma': det_msoma(L),
        'natureza': det_natureza(L), 'm410': det_m410(L), 'cta': det_cta(L), 'contadores': det_contadores(L),
        'cta_item': det_cta_item(L), 'cta_m400': det_cta_m400(L), 'c100sem': det_c100sem(L), 'a100sem': det_a100sem(L),
        'cst_ent': det_cst_ent(L), 'cta_rec': det_cta_rec(L), 'part_mun': det_part_mun(L), 'avulsa': det_avulsa(L), 'r0900': [],
        'vlmerc': det_vlmerc(L), 'extemp': det_extemp(L), 'pf': det_pf(L), 'dev98': det_dev98(L), 'codrec': det_codrec(L),
        'aliq_regime': efd_apuracao.det_aliq_regime(L), 'apuracao': [], 'aliq_lc224': det_aliq_lc224(L), 'm225dup': det_m225dup(L),
    }
    atencao = det_atencao_aliquota(L)
    n_antes = len(L)
    acoes, pend = [], []
    # 2.4.56: NF-e de saída sem item → itens pelos XMLs; 2.6.5: NFC-e sem C175 → C175 pelos XMLs (antes das outras correções, que já enxergam os itens novos)
    xml_res = None
    if xmls:
        import efd_itens_xml
        notas, canc, lidos = efd_itens_xml.ler_xmls(xmls)
        ctx['xml_lidos'] = lidos
        L, xml_res = efd_itens_xml.aplicar(L, notas, canc, ctx, acoes, pend)
        xml_res['lidos'] = lidos
        antes['xml_itens'] = [None] * (len(xml_res['corrigidas']) + len(xml_res['sem_xml']) + len(xml_res['divergentes']) + len(xml_res['canceladas']))
        antes['c100sem'], antes['vlmerc'] = det_c100sem(L), det_vlmerc(L)      # o que sobrou depois dos itens pelo XML
    for fix in (_fix_extemp, _fix_cpf, _fix_c100, _fix_c175dup, _fix_mdup, _fix_msoma, _fix_codrec, _fix_natureza, _fix_dev98, _fix_m105, _fix_m410, _fix_cta,
                _fix_0500, _fix_cta_itens, _fix_cta_m400, _fix_c100sem, _fix_0200_sem, _fix_a100sem, _fix_aliq_lc224, _fix_m225dup,
                _fix_vlmerc, _fix_cst_ent, _fix_cta_rec, _fix_part_mun, _fix_avulsa, _fix_pf, _fix_0900, efd_apuracao.fix_aliq_regime):
        L = fix(L, acoes, pend, ctx)
    # 2.4.56: a apuração é conferida por último, com os documentos já corrigidos (alíquota, itens pelo XML etc.)
    antes['apuracao'] = efd_apuracao.det_apuracao(L)
    L = efd_apuracao.fix_apuracao(L, acoes, pend, ctx)
    L = _recontar(L, acoes)
    depois = {'cpf': det_cpf(L), 'c100': det_c100(L), 'c175dup': det_c175dup(L), 'mdup': det_mdup(L), 'msoma': det_msoma(L),
              'natureza': det_natureza(L), 'm410': det_m410(L), 'cta': det_cta(L), 'contadores': det_contadores(L),
              'cta_item': det_cta_item(L), 'cta_m400': det_cta_m400(L), 'c100sem': det_c100sem(L), 'a100sem': det_a100sem(L),
              'cst_ent': det_cst_ent(L), 'cta_rec': det_cta_rec(L), 'part_mun': det_part_mun(L), 'avulsa': det_avulsa(L), 'r0900': [], 'vlmerc': det_vlmerc(L), 'extemp': det_extemp(L), 'pf': det_pf(L), 'aliq_regime': efd_apuracao.det_aliq_regime(L), 'apuracao': efd_apuracao.det_apuracao(L),
              'dev98': det_dev98(L), 'codrec': det_codrec(L), 'aliq_lc224': det_aliq_lc224(L), 'm225dup': det_m225dup(L)}
    pva_cat = (pva or {}).get('por_cat', {})
    dup_total = pva_cat.get('dup')
    cats = []
    for cid in ('xml_itens', 'aliq_regime', 'aliq_lc224', 'm225dup', 'apuracao', 'cpf', 'c100', 'c175dup', 'mdup', 'msoma', 'natureza', 'm105', 'm410', 'cta', 'cta_item', 'cta_m400', 'c100sem', 'a100sem', 'vlmerc', 'dev98', 'codrec', 'cst_ent', 'cta_rec', 'part_mun', 'avulsa', 'pf', 'extemp', 'r0900', 'contadores'):
        if cid == 'xml_itens' and not xml_res:
            continue
        titulo, cor = TITULOS[cid]
        a_cat = [a for a in acoes if a['cat'] == cid]
        pendentes = sum(x.get('qtd', 1) for x in pend if x['cat'] == cid)
        if cid == 'm105':
            achados = len(ctx['pva'].get('m105', []))
            corrigidos = len([a for a in a_cat if a['tipo'] in ('alterado', 'ja_correto')])
        elif cid == 'c175dup':
            achados = sum(len(g['idxs']) for g in antes['c175dup'])
            corrigidos = sum(len(a['linha']) for a in a_cat)
            achados = max(achados, corrigidos)        # 2.4.57: a junção também acontece depois de acertar a alíquota do regime
        elif cid == 'mdup':
            achados = sum(len(g['idxs']) for g in antes['mdup'])
            corrigidos = achados - pendentes
        elif cid == 'msoma':
            achados = len(antes['msoma'])
            corrigidos = len([a for a in a_cat if a['tipo'] == 'incluido'])
        elif cid == 'natureza':
            achados = len(antes['natureza'])
            corrigidos = len([a for a in a_cat if a['tipo'] == 'alterado'])
        elif cid == 'vlmerc':
            achados = len(antes['vlmerc'])
            corrigidos = len(a_cat)
            achados = max(achados, corrigidos)        # 2.6.6: inclui as NFC-e que ganharam C175 nesta mesma correção
        elif cid == 'm225dup':
            corrigidos = len([a for a in a_cat if a['tipo'] == 'removido'])
            achados = max(len(antes['m225dup']), corrigidos)
        elif cid == 'aliq_lc224':
            achados = len(antes['aliq_lc224'])
            corrigidos = len([a for a in a_cat if a['registro'] in ('C170', 'C175')])
        elif cid == 'contadores':
            achados, corrigidos = 0, len(a_cat)
        elif cid == 'm410':
            achados, corrigidos = len(antes[cid]), len(a_cat)
        elif cid == 'c100sem':
            achados, corrigidos = len(antes[cid]), len([x for x in a_cat if x['registro'] == 'C170'])
        elif cid == 'cta_item':
            achados, corrigidos = len(antes[cid]), len([x for x in a_cat if x['registro'] == 'C170'])
        elif cid == 'a100sem':
            achados, corrigidos = len(antes[cid]), len([x for x in a_cat if x['registro'] == 'A170'])
        elif cid == 'extemp':
            achados = sum(1 for x in antes[cid] if x['tipo'] == 'reg') + sum(len(x['itens']) for x in antes[cid] if x['tipo'] == 'c100')
            corrigidos = len([x for x in a_cat if x['registro'] in ('1101', '1102', '1501', '1502', 'C170')])
        elif cid == 'avulsa':
            achados, corrigidos = len(antes[cid]), len([x for x in a_cat if x['registro'] == 'C100'])
        elif cid == 'pf':
            achados, corrigidos = len(antes[cid]), len(antes[cid]) - len(depois[cid])
        elif cid == 'r0900':
            achados, corrigidos = len(a_cat), len(a_cat)
        elif cid in ('aliq_regime', 'apuracao'):
            achados = len(antes[cid])
            corrigidos = achados - len(depois[cid])
            pendentes = len(depois[cid]) + sum(1 for y in pend if y['cat'] == cid)
        elif cid == 'xml_itens':
            achados, corrigidos = len(antes[cid]), len(xml_res['corrigidas'])
            pendentes = len(xml_res['sem_xml']) + len(xml_res['divergentes']) + len(xml_res['canceladas'])
        else:
            achados, corrigidos = len(antes[cid]), len(a_cat)
        if not achados and not a_cat and not pendentes:
            continue
        cats.append({'id': cid, 'titulo': titulo, 'cor': cor, 'achados': achados, 'corrigidos': corrigidos, 'pendentes': pendentes,
                     'acoes': a_cat, 'consequencia': cid == 'contadores'})
    verif = [
        ('CPF inválido em participante sem uso', len(antes['cpf']), len([f for f in depois['cpf'] if not f['usos']])),
        ('CST 01 com alíquota fora do regime (0110)', len(antes['aliq_regime']), len(depois['aliq_regime'])),
        ('M210/M610 e M400/M800 iguais à soma dos documentos', len(antes['apuracao']), len(depois['apuracao'])),
        ('Total do C100 menor que a soma dos itens', len(antes['c100']), len(depois['c100'])),
        ('C175 duplicado na mesma NFC-e (grupos)', len(antes['c175dup']), len(depois['c175dup'])),
        ('M210/M610 duplicado (grupos)', len(antes['mdup']), len(depois['mdup'])),
        ('M205/M605 diferente do M200/M600', len(antes['msoma']), len(depois['msoma'])),
        ('COD_NAT sem cadastro no 0400', len(antes['natureza']), len(depois['natureza'])),
        ('Natureza da receita fora da tabela (pendência)', len(antes['m410']), len(depois['m410'])),
        ('Conta contábil em branco no M115/M225/M515/M625', len(antes['cta']), len(depois['cta'])),
        ('Conta contábil em branco nos itens de entrada (C170)', len(antes['cta_item']), len(depois['cta_item'])),
        ('Conta sintética no M400/M800', len(antes['cta_m400']), len(depois['cta_m400'])),
        ('C100 sem item', len(antes['c100sem']), len(depois['c100sem'])),
        ('A100 (serviço) sem item', len(antes['a100sem']), len(depois['a100sem'])),
        ('VL_MERC menor que a soma dos itens (saída ou emissão própria)', len(antes['vlmerc']), len(depois['vlmerc'])),
        ('Devolução de venda com crédito e CST 98', len(antes['dev98']), len(depois['dev98'])),
        ('Código de receita do M205/M605 fora da tabela', len(antes['codrec']), len(depois['codrec'])),
        ('CST inválido em item de entrada', len(antes['cst_ent']), len(depois['cst_ent'])),
        ('Conta em branco na receita (C175/M400/M410/M800/M810)', len(antes['cta_rec']), len(depois['cta_rec'])),
        ('Participante sem código do município', len(antes['part_mun']), len(depois['part_mun'])),
        ('NF-e avulsa com CNPJ da chave ≠ participante', len(antes['avulsa']), len(depois['avulsa'])),
        ('Crédito de PIS/COFINS em compra de pessoa física', len(antes['pf']), len(depois['pf'])),
        ('Crédito extemporâneo (1101/1501 e notas situação 01)', len(antes['extemp']), len(depois['extemp'])),
        ('Contadores (9900/x990/9999) divergentes', len(antes['contadores']), len(depois['contadores'])),
    ]
    resumo = {
        'empresa': empresa, 'arquivo': nome_arquivo, 'hoje': hoje, 'linhas_antes': n_antes, 'linhas_depois': len(L),
        'categorias': cats, 'ajustes': ctx['ajustes'], 'pendencias': pend, 'recalc': ctx.get('recalc', []), 'atencao': det_atencao_aliquota(L),
        'verificacao': verif, 'avisos': avisos, 'pva': {'total': (pva or {}).get('total'), 'por_cat': pva_cat} if pva else None,
        'removidas': sum(1 for a in acoes if a['tipo'] in ('removido',)) + sum(len(a['linha']) - 1 for a in acoes if a['tipo'] == 'agrupado'),
        'alteradas': sum(1 for a in acoes if a['tipo'] == 'alterado' and a['cat'] != 'contadores'),
        'incluidas': sum(1 for a in acoes if a['tipo'] == 'incluido') + sum(a.get('qtd', 1) - 1 for a in acoes if a['cat'] == 'xml_itens' and a['registro'] == 'C170'),
        'xml': xml_res,
        'cst_ncm': efd_apuracao.resumo_cst_ncm(L),
    }
    return _escrever(L, eol, termina), resumo


# ------------------------------------------------------------------ relatório (HTML com dashboards animados, por tipo de erro)
_CSS_CORR = """
.aviso2{background:linear-gradient(90deg,#fdf1dc,#fff8ea);border:1px solid #efc98f;border-radius:12px;padding:11px 14px;font-size:12px;color:#633806;line-height:1.55;margin:10px 20px}
.cab-cat{display:flex;align-items:center;gap:12px;flex-wrap:wrap;margin:0 0 10px}
.cab-cat .tit{font-size:15px;font-weight:700;color:var(--ink)}
.pil{display:inline-block;border-radius:999px;padding:3px 12px;font-size:11.5px;font-weight:700;box-shadow:0 3px 8px rgba(31,42,90,.12)}
.pil.ach{background:#eef0f6;color:#232a3d}.pil.cor{background:#e1f5ee;color:#085041}.pil.pen{background:#faeeda;color:#854f0b}
.txt{font-size:12.5px;line-height:1.6;color:var(--ink);margin:6px 0}
.txt b.rot{color:var(--navy)}
.reg{font-family:Consolas,'Courier New',monospace;font-size:11px;background:#f6f8fd;border:1px solid #e3e8f4;border-radius:8px;padding:6px 9px;margin:4px 0;word-break:break-all;white-space:pre-wrap}
.reg.novo{background:#e8f8f1;border-color:#a8dcc8}
.reg.velho{background:#fdf0f0;border-color:#f0c4c4;text-decoration:line-through;text-decoration-color:rgba(180,35,24,.45)}
.destaque-aj{border:2px solid #0f6e56;background:linear-gradient(180deg,#f2fbf7,#fff)}
.kv{display:grid;grid-template-columns:200px 1fr;gap:6px 14px;font-size:12.5px;margin:10px 0}
.kv span:nth-child(odd){color:var(--ink2)}
.sel{display:inline-block;background:#0f6e56;color:#fff;border-radius:6px;padding:2px 9px;font-size:11px;font-weight:700;margin-left:8px}
.bar-grp{display:flex;flex-direction:column;align-items:center;min-width:92px}
.bar-par{display:flex;align-items:flex-end;gap:6px;height:210px}
.b2{width:34px;border-radius:7px 7px 3px 3px;height:0;transition:height 1.1s cubic-bezier(.2,.8,.2,1)}
.rot-bar{font-size:10.5px;color:var(--ink2);margin-top:6px;text-align:center;max-width:96px}
.val-bar{font-size:11px;font-weight:800;margin-bottom:4px}
.ok{color:#0f6e56;font-weight:700}.bad{color:#b42318;font-weight:700}
"""

_JS_CORR = """
(function(){
  var D=__DADOS__, CX=110, CY=110, R=92, tot=0, i;
  for(i=0;i<D.length;i++) tot+=D[i].a;
  function pt(d){var a=(d-90)*Math.PI/180;return [CX+R*Math.cos(a), CY+R*Math.sin(a)];}
  var svg=document.getElementById('corrSlices'), ang=0, html='';
  for(i=0;i<D.length;i++){
    var fr=D[i].a/tot, a1=ang+fr*360;
    if(D.length===1){ html+='<circle cx="'+CX+'" cy="'+CY+'" r="'+R+'" fill="'+D[i].c+'" stroke="#fff" stroke-width="2.5"/>'; }
    else {
      var p0=pt(ang), p1=pt(a1), g=(a1-ang)>180?1:0;
      html+='<path d="M'+CX+' '+CY+' L'+p0[0].toFixed(2)+' '+p0[1].toFixed(2)+' A'+R+' '+R+' 0 '+g+' 1 '+p1[0].toFixed(2)+' '+p1[1].toFixed(2)+' Z" fill="'+D[i].c+'" stroke="#fff" stroke-width="2.5" stroke-linejoin="round"/>';
    }
    ang=a1;
  }
  svg.innerHTML=html;
  requestAnimationFrame(function(){ setTimeout(function(){
    document.getElementById('corrPizza').style.transform='rotate(360deg)';
    var bs=document.querySelectorAll('.b2'); for(var k=0;k<bs.length;k++) bs[k].style.height=bs[k].dataset.alvo+'px';
  },150); });
  var cs=document.querySelectorAll('.cnt');
  Array.prototype.forEach.call(cs,function(el,idx){
    var alvo=parseInt(el.dataset.alvo,10), ini=null;
    function passo(ts){ if(!ini) ini=ts; var p=Math.min(1,(ts-ini)/1000), f=1-Math.pow(1-p,3); el.textContent=Math.round(alvo*f).toLocaleString('pt-BR'); if(p<1) requestAnimationFrame(passo); }
    setTimeout(function(){ requestAnimationFrame(passo); }, 120*idx);
  });
})();
"""

_EXPLICA = {
    'cpf': ('O PVA rejeita CPF com dígitos verificadores inválidos (ex.: 88888888888, usado como "genérico").',
            'Se o participante não fosse usado em nenhum documento, o registro 0150 seria removido. Quando é usado, o sistema NÃO inventa CPF: deixa como pendência.'),
    'c100': ('No C100, o VL_PIS e o VL_COFINS não podem ser menores que a soma dos itens (C170) com CST diferente de 05 e 75.',
             'O total do C100 foi acertado para a soma dos itens.'),
    'c175dup': ('Dentro de uma mesma nota, o C175 não pode ter duas linhas com a mesma chave (CFOP, CST, alíquotas e conta). O PVA aponta as duas linhas de cada par.',
                'As linhas repetidas viraram uma só, somando valor da operação, desconto, bases, PIS e COFINS. Os totais do documento não mudam.'),
    'mdup': ('O M210 (PIS) e o M610 (COFINS) só podem ter uma linha por tipo de contribuição e alíquota. A apuração foi lançada duas vezes: uma sem ajustes e outra já com os ajustes das devoluções (M220/M620), o que dobrava o M200/M600.',
             'Ficou a linha cujos ajustes batem com os M220/M620 lançados; a repetida foi removida e o M200/M600 recalculado.'),
    'msoma': ('A soma do M205/M605 (valor por código de DARF) precisa ser igual ao campo 08 ou 12 do M200/M600.',
              'Depois de remover a apuração duplicada e recalcular, o M205/M605 continuou diferente. Conforme a orientação, o sistema INCLUIU um ajuste no M220/M620 com o valor da diferença, mantendo o M205/M605 como estava.'),
    'natureza': ('Todo COD_NAT usado no C170 precisa estar cadastrado no registro 0400. O Domínio deixou COD_NAT = 0 em itens de compra.',
                 'O sistema trocou o 0 pelo acumulador do mesmo CFOP (aprendido neste arquivo; se não houver, o mapa do SPED Fiscal) e cadastrou no 0400 o que faltava.'),
    'm105': ('A base do crédito por natureza (M105/M505) precisa fechar com a soma dos documentos por natureza e CST.',
             'Os valores esperados vêm do próprio relatório do PVA. Se o arquivo já traz o valor esperado, nada é alterado.'),
    'm410': ('A natureza da receita (M410/M810) precisa existir na tabela oficial do CST do M400/M800.',
             'Quando o código identifica o produto sem dúvida (ex.: GLP, diesel, autopeças) e o CST é 04, o sistema troca pela natureza de revenda da Tabela 4.3.10 (001/002/003), sem mudar CST nem valor. Quando o CST está errado (ex.: bebidas frias e água mineral sob CST 04, autopeças sob CST 08), fica como pendência com a orientação: as NFC-e (C175) não trazem os itens, então o CST precisa ser trocado no cadastro do produto.'),
    'cta': ('No detalhamento dos ajustes da contribuição (M225/M625) e do crédito (M115/M515), a conta contábil é obrigatória e precisa ser uma conta analítica do 0500.',
            'O sistema usa a conta dos itens da nota cuja chave está na descrição do ajuste (mesmo CST). Se não houver, usa a mesma conta dos outros ajustes do arquivo ou a conta informada na tela. Sem nenhuma dessas, fica como pendência.'),
    'cta_item': ('Nos itens de entrada (C170), a conta contábil é obrigatória e precisa ser analítica no 0500.',
                 'Regra do escritório: uso e consumo (CFOP 1556, 1407, 2556, 2407) recebe a conta de uso e consumo da tela (padrão 359) e as demais entradas a conta de entradas (padrão 55). Itens que já tinham conta não foram mexidos. Se a conta não existir como analítica no 0500, fica pendência.'),
    'cta_m400': ('No M400/M800 (receita não tributada), a conta precisa ser analítica no 0500. Conta sintética (S) é rejeitada.',
                 'A conta sintética foi trocada pela conta analítica usada nos detalhamentos M410/M810 do mesmo CST.'),
    'c100sem': ('Todo C100 precisa de pelo menos um C170 (exceto nota cancelada, denegada ou inutilizada).',
                'Com a opção "Notas sem item" desligada, só aponta. Ligada, inclui um item único sem PIS/COFINS: entrada com CST 70 e saída com CST 49 (CST de entrada não é aceito em saída). CFOP 5929 quando há NFC-e do mesmo cliente, dia e valor; senão CFOP genérico (5949/1949), a conferir no XML.'),
    'a100sem': ('Toda nota de serviço (A100) precisa de pelo menos um item (A170): "Registro filho obrigatório não foi informado".',
                'Serviço tomado: incluído o item padrão do escritório — 0200 SERV (tipo 09), conta 362 SERVIÇOS PRESTADOS POR TERCEIROS no 0500 (se faltar) e A170 com o valor do documento, origem 0 e CST 73 de PIS/COFINS. Serviço prestado fica como pendência.'),
    'dev98': ('Devolução de venda (CFOP x201/x202/x410/x411/x660…) com base e crédito calculados, mas CST 98: o PVA leva para o M105/M505 natureza 12 com CST 98, que não é CST de crédito, e o M100 deixa de bater com a soma dos M105.',
              'CST 50 nos itens (crédito da devolução de venda tributada — Leis 10.637/2002 e 10.833/2003, art. 3º, VIII) e o M105/M505 com CST 98 juntado ao CST 50 da mesma natureza. O valor do crédito não muda.'),
    'codrec': ('O código de receita do M205/M605 tem 6 dígitos (Tabelas 4.4.1 e 4.4.2) e depende do campo do M200/M600: 08 = não cumulativo, 12 = cumulativo.',
               'Campo 08: PIS 6912-01 e COFINS 5856-01. Campo 12: PIS 8109-02 e COFINS 2172-01.'),
    'm225dup': ('O PVA recusa dois detalhamentos M225/M625 com a mesma chave (CST, alíquota, descrição/chave da nota, conta e informação complementar) e um controle de crédito 1100/1500 do próprio período todo zerado.',
                'Os detalhamentos repetidos foram somados no primeiro (valor e base); o total do M220/M620 não muda. O 1100/1500 do período que ficou zerado saiu, com os 1101/1102.'),
    'aliq_lc224': ('O Domínio gravou a redução linear da LC 224/2025 (10% da alíquota básica: 0,1650/0,7600) direto no item, com CST 02 na venda e CST 50 na compra. O PVA não aceita essa alíquota no documento.',
                   'Os itens são de alíquota zero: na venda (C170/C175) o CST passou para 06, sem base, alíquota nem valor, e a receita foi para o M400/M800 do CST 06 (natureza pelo NCM; NFC-e sem NCM: 918). '
                   'Na compra o CST passou para 73 (aquisição a alíquota zero), sem crédito, e o crédito (M100/M105) foi refeito. Os 10% não se perdem: foram para a redução linear da LC 224 '
                   '(M220/M620 código 11 com um M225/M625 por documento, com a mesma base), como o arquivo já faz no CST 06; o M210/M610 com a alíquota de 10% saiu e o M200/M600 foi refeito.'),
    'vlmerc': ('Na NF-e de saída ou de emissão própria, o valor da mercadoria (VL_MERC) do C100 precisa ser maior ou igual à soma dos itens (C170).',
               'O VL_MERC passou a ser a soma dos itens. O total do documento não foi alterado.'),
    'cst_ent': ('Item de entrada só aceita CST 50 a 66, 70 a 75, 98 ou 99 (e "00" nem existe na tabela de PIS/COFINS).',
                'Uso e consumo (x.556, x.407) e combustível para consumo (x.653) → CST 70 (aquisição sem direito a crédito). CFOP de outras entradas (x9xx: comodato, remessa, retorno…) → CST 98. Os dois sem base e sem crédito. Outros CFOPs ficam como pendência, porque podem dar direito a crédito.'),
    'cta_rec': ('A conta contábil analítica é obrigatória no C175 e no M400/M410/M800/M810.',
                'Quando o arquivo usa uma única conta de receita, ela é usada nos registros em branco. Com mais de uma conta, fica pendência.'),
    'part_mun': ('Participante do Brasil precisa do código do município (IBGE).',
                 'Participante do Brasil sem município recebe automaticamente o município da empresa (registro 0000). Município já informado não é alterado.'),
    'avulsa': ('NF-e avulsa (série 890 a 899) é emitida pelo Fisco: a chave traz o CNPJ da SEFAZ, e o PVA acusa diferença com o participante.',
               'Regra do escritório: a nota passa para a situação 08 (documento emitido com base em regime especial ou norma específica) e os itens ficam com CST 70 de PIS/COFINS (aquisição sem direito a crédito), sem base nem crédito. Se havia crédito, a apuração (M105/M100/M200/M205 e M505/M500/M600/M605) é refeita.'),
    'pf': ('Compra de pessoa física não gera crédito de PIS/COFINS: o crédito vale exclusivamente para bens e serviços adquiridos de pessoa jurídica domiciliada no País (Lei 10.637/2002 e Lei 10.833/2003, art. 3º, §3º, I). Vale para produtor rural com NF-e avulsa da SEFAZ (séries 890 a 899), NF-e emitida por CPF (séries 920 a 969), nota de produtor e serviço tomado de pessoa física.',
           'O item com crédito básico (CST 50 a 56) passou para CST 70 (aquisição sem direito a crédito), sem base nem crédito; o total do documento e a apuração (M105/M100/M200/M205 e M505/M500/M600/M605, e o 1100/1500 do período) foram refeitos. Crédito presumido da agroindústria (CST 60 a 66, Lei 10.925/2004, art. 8º) é permitido na compra de pessoa física e não foi mexido. Com rateio (CST 53 a 56), os itens saem corrigidos e fica pendência para gerar a apuração de novo.'),
    'extemp': ('O PVA não valida nem permite registros de crédito extemporâneo (1101/1501) em escrituração a partir de 08/2013: a linha dá "Estrutura da linha inválida" e o bloco 1 e o total do arquivo deixam de bater. O crédito extemporâneo deve ser tomado pela retificação da escrituração do período da nota.',
               'Regra do escritório: o crédito extemporâneo sai deste arquivo. Os 1101/1501 são retirados, o 1100/1500 fica sem o valor extemporâneo, e o que tinha sido descontado aqui volta para a contribuição a recolher (M200/M600 e M205/M605). Nota de entrada extemporânea (situação 01) com crédito no C170 fica com CST 70, sem base nem crédito.'),
    'r0900': ('Escrituração entregue depois do prazo precisa do 0900 (composição das receitas do período).',
              'Com a opção marcada, o 0900 é gerado com a receita de cada bloco: valor bruto das operações com CST de receita (01 a 09), como o PVA confere. Um 0900 já existente é recalculado.'),
    'aliq_regime': ('Operação com CST 01 usando a alíquota do outro regime (ex.: 1,65%/7,6% numa empresa do Lucro Presumido). O PVA exige a alíquota básica do regime informado no 0110 e o PIS/COFINS do documento fica errado.',
                    'A alíquota voltou para a do regime — cumulativo 0,65%/3% (Lei 9.718/1998, art. 8º); não cumulativo 1,65%/7,6% (Lei 10.637/2002 e Lei 10.833/2003, art. 2º) — e o PIS/COFINS de cada item foi recalculado (base × alíquota), com o total do C100.'),
    'apuracao': ('O M210/M610 (CST 01) ou o M400/M800 (receita com CST 04, 06, 07, 08 e 09) não fecha com a soma dos documentos — ou nem existe.',
                 'O M210/M610 foi criado ou refeito pela soma dos documentos (receita bruta, base e contribuição; ajustes M220/M620 mantidos); a diferença do M400/M800 foi para a natureza de maior valor do M410/M810; depois, M200/M600 e M205/M605.'),
    'xml_itens': ('Nota fiscal de saída sem item no C100 (NF-e sem C170, NFC-e sem registro analítico C175): a receita da venda fica fora da apuração. Acontece quando o Domínio não importa o cadastro de produtos do estabelecimento ou não gera o C175 da NFC-e.',
                  'Com os XMLs, cada item virou um C170 (produto, NCM, quantidade, valores, CFOP e ICMS do XML) e os produtos e unidades foram cadastrados no 0200/0190 do estabelecimento. '
                  'O CST de PIS/COFINS segue, nesta ordem: o tratamento que a empresa já dá ao mesmo NCM nas outras notas do arquivo; a tabela do monofásico (CST 04); tributado (CST 01). '
                  'Base = valor do item − desconto − ICMS próprio, como o arquivo já faz. A apuração (M210/M610, M400/M410, M800/M810, a redução linear da LC 224/2025 sobre o CST 06 e o M200/M600) foi refeita. '
                  'NFC-e: com o XML, os itens viraram C175 por CFOP e CST, no mesmo padrão das outras NFC-e do arquivo (VL_DESC = desconto + ICMS, base = valor − VL_DESC), '
                  'com o CST de PIS/COFINS declarado na própria NFC-e e a natureza da receita pelo NCM nas tabelas oficiais 4.3.10 a 4.3.16. '
                  'Nota sem XML fica como estava; XML sem nota no arquivo só é listado.'),
    'contadores': ('Depois das correções o número de linhas muda, então os contadores do arquivo ficam errados.',
                   'Os contadores 9900, x990 e 9999 foram refeitos. Não é um erro do PVA: é consequência das correções.'),
}
_CURTO = {'xml_itens': 'Itens pelo XML', 'aliq_regime': 'Alíquota CST 01', 'apuracao': 'Apuração', 'cpf': 'CPF', 'c100': 'C100', 'c175dup': 'C175 duplic.', 'mdup': 'M210/M610', 'msoma': 'M205/M605', 'natureza': 'Natureza 0400', 'm105': 'M105/M505', 'm410': 'M410/M810', 'cta': 'COD_CTA ajustes', 'cta_item': 'COD_CTA itens', 'cta_m400': 'Conta M400', 'c100sem': 'C100 s/ item', 'a100sem': 'A100 s/ item', 'vlmerc': 'VL_MERC', 'cst_ent': 'CST entrada', 'cta_rec': 'Conta receita', 'part_mun': 'Município 0150', 'avulsa': 'NF-e avulsa', 'pf': 'Compra de PF', 'extemp': 'Extemporâneo', 'r0900': '0900', 'dev98': 'Devolução CST 98', 'codrec': 'Cód. receita'}


def _mix(hexc, alvo, f):
    h = hexc.lstrip('#')
    r, g, b = (int(h[i:i + 2], 16) for i in (0, 2, 4))
    return '#%02x%02x%02x' % (int(r + (alvo[0] - r) * f), int(g + (alvo[1] - g) * f), int(b + (alvo[2] - b) * f))


def _grad_barra(cor):
    esc, claro = _mix(cor, (0, 0, 0), .35), _mix(cor, (255, 255, 255), .35)
    return f'linear-gradient(90deg,{esc} 0%,{cor} 28%,{claro} 46%,{cor} 70%,{esc} 100%)'


def _dt(s):
    return f'{s[:2]}/{s[2:4]}/{s[4:]}' if re.fullmatch(r'\d{8}', s or '') else (s or '')


def _reg_html(txt, classe=''):
    return f'<div class="reg {classe}">{_esc(txt)}</div>'


def _tab_cat(c, res):
    from efd_contribuicoes import _linhas_tabela
    a = c['acoes']
    cid = c['id']
    if cid == 'cpf':
        p = [x for x in res['pendencias'] if x['cat'] == 'cpf']
        return _linhas_tabela(['Linha', 'Situação', 'Detalhe'], [[str(x['linha']), '<span class="st dif">Pendente</span>', _esc(x['titulo'] + ' — ' + x['detalhe'])] for x in p] +
                              [[str(x['linha']), '<span class="st ok">Removido</span>', _esc(f"0150 {x['cod']} ({x['nome']}) — {x['motivo']}")] for x in a], ['l', 'c', 'l'])
    if cid == 'c100':
        return _linhas_tabela(['Linha', 'Nota nº', 'Chave (final)', 'Campo', 'Antes', 'Depois'],
                              [[str(x['linha']), _esc(x['num']), '…' + _esc(x['chv'][-8:]), x['campo'], _brl(x['v_antes']), f'<b>{_brl(x["v_depois"])}</b>'] for x in a], ['l', 'l', 'l', 'l', 'r', 'r'])
    if cid == 'c175dup':
        def soma(v):
            return ' + '.join(_brl(i) for i in v) + ' = <b>' + _brl(sum(v)) + '</b>'
        return _linhas_tabela(['Nota (linha do C100)', 'CFOP', 'CST', 'Linhas C175 unidas', 'Valor da operação', 'PIS', 'COFINS'],
                              [[f'…{_esc(x["doc"][-8:])} (linha {x["c100_linha"]})', _esc(x['cfop']), _esc(x['cst']), ' + '.join(str(n) for n in x['linha']),
                                soma(x['op']), soma(x['pis']), soma(x['cof'])] for x in a], ['l', 'l', 'l', 'l', 'r', 'r', 'r'])
    if cid == 'mdup':
        t1 = _linhas_tabela(['Registro', 'COD_CONT', 'Linha removida', 'Linha mantida', 'Contribuição do período (removida → mantida)', 'Motivo'],
                            [[x['registro'], _esc(x['cod']), str(x['linha']), str(x['mantida']), f'{_brl(x["v_per_removida"])} → <b>{_brl(x["v_per_mantida"])}</b>', _esc(x['motivo'])] for x in a],
                            ['l', 'l', 'l', 'l', 'r', 'l'])
        cadeia = defaultdict(list)
        for r in res['recalc']:
            cadeia[r['registro']].append(r)
        linhas = []
        for reg, lst in cadeia.items():
            for r in lst:
                for f in r['campos']:
                    linhas.append([f'{reg} (linha {r["linha"]})', f['campo'], _brl(f['antes']), f'<b>{_brl(f["depois"])}</b>', _esc(r['motivo'])])
        t2 = _linhas_tabela(['Registro', 'Campo recalculado', 'Antes', 'Depois', 'Etapa'], linhas, ['l', 'l', 'r', 'r', 'l'])
        return t1 + '<div style="height:12px"></div><h3 style="margin-top:6px">M200/M600 recalculados (todas as etapas)</h3>' + t2
    if cid == 'msoma':
        inc = [x for x in a if x['tipo'] == 'incluido']
        return _linhas_tabela(['Tributo', 'M205/M605 (DARF)', 'Apuração do M210/M610 (recalculada)', 'Diferença', 'Ajuste incluído', 'Registro criado'],
                              [[x['trib'], _brl(x['m205']), _brl(x['m200']), _brl(x['m205'] - x['m200']),
                                f'{"Acréscimo" if x["ind"] == "1" else "Redução"} de <b>{_brl(x["valor"])}</b> (código 06)', f'<span class="sel">NOVO</span> {x["registro"]}'] for x in inc],
                              ['l', 'r', 'r', 'r', 'l', 'l'])
    if cid == 'natureza':
        grupos = Counter((x['cfop'], x['cod_antes'], x['cod_depois'], x['regra']) for x in a if x['tipo'] == 'alterado')
        t1 = _linhas_tabela(['CFOP', 'Itens', 'COD_NAT antes', 'COD_NAT depois', 'Regra usada'],
                            [[_esc(k[0]), str(q), _esc(k[1]), f'<b>{_esc(k[2])}</b>', _esc(k[3])] for k, q in sorted(grupos.items(), key=lambda z: -z[1])], ['l', 'r', 'l', 'l', 'l'])
        inc = [x for x in a if x['tipo'] == 'incluido']
        t_inc = ''
        if inc:
            t_inc = '<h3 style="margin-top:14px">Registros incluídos no 0400</h3>' + ''.join(_reg_html(x['depois'], 'novo') + f'<div class="txt">{_esc(x["motivo"])}</div>' for x in inc)
        t2 = _linhas_tabela(['Linha', 'Item', 'Descrição', 'CFOP', 'Antes', 'Depois'],
                            [[str(x['linha']), _esc(x['item']), _esc(x['descr'][:42]), _esc(x['cfop']), _esc(x['cod_antes']), f'<b>{_esc(x["cod_depois"])}</b>'] for x in a if x['tipo'] == 'alterado'],
                            ['l', 'l', 'l', 'l', 'l', 'l'])
        return t1 + t_inc + '<h3 style="margin-top:14px">Todos os itens alterados</h3>' + t2
    if cid == 'm105':
        rot = {'alterado': '<span class="st dif">Ajustado</span>', 'ja_correto': '<span class="st ok">Já correto no arquivo</span>'}
        return _linhas_tabela(['Registro', 'Natureza / CST', 'Esperado pelo PVA', 'Constava no relatório do PVA', 'No arquivo enviado', 'Situação'],
                              [[x['registro'], f'{x["nat"]} / {x["cst"]}', _brl(x['esperado']), _brl(x['conteudo_pva']), _brl(x['no_arquivo']), rot[x['tipo']]] for x in a],
                              ['l', 'l', 'r', 'r', 'r', 'c'])
    if cid == 'm410':
        p = [x for x in res['pendencias'] if x['cat'] == 'm410']
        return _linhas_tabela(['Registro', 'Linha', 'CST', 'Natureza', 'Valor', 'Onde o código existe', 'Situação / orientação'],
                              [[x['registro'], str(x['linha'] or '—'), _esc(x['cst']), f"{_esc(x['nat_antes'])} → <b>{_esc(x['nat_depois'])}</b>", _brl(x['valor']),
                                '—', '<span class="st ok">Corrigido</span> ' + _esc(x['motivo'])] for x in a] +
                              [[x['reg'], str(x['linha']), _esc(x['cst']), _esc(x['nat']), _brl(x['valor']), _esc('; '.join(x['existe_em']) or '—'),
                                '<span class="st dif">Pendente</span> ' + _esc(x['detalhe'])] for x in p],
                              ['l', 'l', 'l', 'l', 'r', 'l', 'l'])
    if cid == 'cta':
        p = [x for x in res['pendencias'] if x['cat'] == 'cta']
        return _linhas_tabela(['Linha', 'Registro', 'CST', 'Valor', 'Conta', 'Como foi definida'],
                              [[str(x['linha']), x['registro'], _esc(x['cst']), _brl(x['valor']), f'<b>{_esc(x["conta"])}</b> {_esc(x["nome_conta"])}', _esc(x['regra'])] for x in a] +
                              [[str(x['linha']), '—', '—', '—', '<span class="st dif">Pendente</span>', _esc(x['titulo'] + ' — ' + x['detalhe'])] for x in p],
                              ['l', 'l', 'l', 'r', 'l', 'l'])
    if cid == 'cta_item':
        p = [x for x in res['pendencias'] if x['cat'] == 'cta_item']
        inc0500 = [x for x in a if x['registro'] == '0500']
        a = [x for x in a if x['registro'] == 'C170']
        grupos = Counter((x['cfop'], x['conta'], x['nome_conta']) for x in a)
        t1 = _linhas_tabela(['CFOP', 'Itens', 'Conta preenchida'], [[_esc(k[0]), str(q), f'<b>{_esc(k[1])}</b> {_esc(k[2])}'] for k, q in sorted(grupos.items())] +
                            [['—', str(x.get('qtd', 1)), '<span class="st dif">Pendente</span> ' + _esc(x['titulo'] + ' — ' + x['detalhe'])] for x in p], ['l', 'r', 'l'])
        t2 = _linhas_tabela(['Linha', 'Item', 'CFOP', 'Valor', 'Conta'], [[str(x['linha']), _esc(_partes(x['depois'])[2]), _esc(x['cfop']), _brl(x['valor']), f'<b>{_esc(x["conta"])}</b>'] for x in a],
                            ['l', 'l', 'l', 'r', 'l'])
        t0 = _linhas_tabela(['Registro incluído', 'Conta', 'Motivo'], [[f'<code>{_esc(x["depois"])}</code>', f'<b>{_esc(x["conta"])}</b> {_esc(x["nome_conta"])}', _esc(x['motivo'])] for x in inc0500], ['l', 'l', 'l']) if inc0500 else ''
        return t0 + t1 + ('<h3 style="margin-top:14px">Todos os itens alterados</h3>' + t2 if a else '')
    if cid == 'cta_m400':
        p = [x for x in res['pendencias'] if x['cat'] == 'cta_m400']
        return _linhas_tabela(['Linha', 'Registro', 'O que foi feito'], [[str(x['linha']), x['registro'], _esc(x['motivo'])] for x in a] +
                              [[str(x['linha']), '—', '<span class="st dif">Pendente</span> ' + _esc(x['titulo'] + ' — ' + x['detalhe'])] for x in p], ['l', 'l', 'l'])
    if cid == 'c100sem':
        p = [x for x in res['pendencias'] if x['cat'] == 'c100sem']
        inc = [x for x in a if x['registro'] == 'C170']
        t = _linhas_tabela(['Linha', 'Documento', 'Orientação'], [[str(x['linha']), _esc(x['titulo']), _esc(x['detalhe'])] for x in p], ['l', 'l', 'l']) if p else ''
        if inc:
            t += _linhas_tabela(['Linha do C100', 'NF-e', 'Operação', 'Item incluído', 'CFOP', 'CST PIS/COFINS', 'Conta', 'Observação'],
                                [[str(x['linha']), _esc(x['num']), x['tipo_op'], _brl(x['valor']), _esc(x['cfop']), f'<b>{x["cst"]}</b>', _esc(x['conta'] or '—'), _esc(x['motivo'])] for x in inc],
                                ['l', 'l', 'l', 'r', 'l', 'l', 'l', 'l'])
        return t
    if cid in ('a100sem', 'vlmerc', 'dev98', 'codrec', 'cst_ent', 'cta_rec', 'part_mun', 'avulsa', 'r0900'):
        p = [x for x in res['pendencias'] if x['cat'] == cid]
        return _linhas_tabela(['Linha', 'Registro', 'O que foi feito'], [[str(x['linha'] or '—'), x['registro'], _esc(x['motivo'])] for x in a] +
                              [[str(x['linha']), '—', '<span class="st dif">Pendente</span> ' + _esc(x['titulo'] + ' — ' + x['detalhe'])] for x in p], ['l', 'l', 'l'])
    if cid == 'xml_itens':
        x = res.get('xml') or {}
        dm = lambda d: f'{d[:2]}/{d[2:4]}' if len(d or '') == 8 else (d or '')
        t = _linhas_tabela(['Linha do C100', 'Nota', 'Data', 'Valor', 'Itens', 'CST', 'PIS', 'COFINS'],
                           [[str(n['linha']), _esc(('NFC-e ' if n.get('mod') == '65' else 'NF-e ') + n['num']), dm(n['data']), _brl(n['valor']), str(n['itens']), _esc(' · '.join(f'{k}: {v}' for k, v in sorted(n['cst'].items()))),
                             _brl(n['pis']), _brl(n['cofins'])] for n in x.get('corrigidas', [])], ['l', 'l', 'l', 'r', 'r', 'l', 'r', 'r'])
        cad = sum(c.get('produtos', 0) for c in (x.get('cadastros') or {}).values())
        resumo_x = (f'<div class="kv"><span>XMLs lidos</span><span>{x.get("lidos", 0)} arquivo(s) · {x.get("notas_xml", 0)} nota(s)</span>'
                    f'<span>Notas corrigidas pelo XML</span><span><b>{len(x.get("corrigidas", []))}</b> ({sum(1 for n in x.get("corrigidas", []) if n.get("mod") == "65")} NFC-e com C175 · {sum(1 for n in x.get("corrigidas", []) if n.get("mod") != "65")} NF-e com C170) · {x.get("itens", 0)} item(ns) · R$ {_brl(x.get("receita", 0))}</span>'
                    f'<span>Receita por CST</span><span>{_esc(" · ".join(f"CST {k}: R$ {_brl(v)}" for k, v in sorted((x.get("por_cst") or {}).items())))}</span>'
                    f'<span>PIS/COFINS a mais na apuração</span><span>PIS R$ {_brl(x.get("pis", 0))} · COFINS R$ {_brl(x.get("cofins", 0))}'
                    + (f' · redução linear LC 224 (CST 06): PIS R$ {_brl((x.get("lc224") or {}).get("PIS", 0))} · COFINS R$ {_brl((x.get("lc224") or {}).get("COFINS", 0))}' if x.get('lc224') else '') + '</span>'
                    f'<span>Produtos cadastrados (0200)</span><span>{cad}</span>'
                    f'<span>Notas sem XML</span><span>{len(x.get("sem_xml", []))} (ficaram como estavam)</span>'
                    f'<span>XMLs sem nota no arquivo</span><span>{len(x.get("xml_sem_nota", []))} (não incluídos — veja a lista abaixo)</span></div>')
        t = resumo_x + t
        if x.get('regras'):
            t = resumo_x + _linhas_tabela(['CST · como foi definido', 'Itens'], [[_esc(k), str(v)] for k, v in sorted(x['regras'].items(), key=lambda z: -z[1])], ['l', 'r']) + '<div style="height:10px"></div>' + t[len(resumo_x):]
        if x.get('sem_xml'):
            t += '<h3 style="margin-top:14px">Notas sem XML no lote (ficaram como estavam)</h3>' + _linhas_tabela(['Linha', 'Nota', 'Data', 'Valor'],
                 [[str(L_['i'] + 1), _esc(('NFC-e ' if L_.get('mod') == '65' else 'NF-e ') + L_['num']), dm(L_['data']), _brl(L_['valor'])] for L_ in x['sem_xml']], ['l', 'l', 'l', 'r'])
        if x.get('xml_sem_nota'):
            t += '<h3 style="margin-top:14px">XMLs da empresa sem nota no arquivo (não incluídos)</h3>' + _linhas_tabela(['NF-e', 'Data', 'Valor', 'CFOP', 'Situação'],
                 [[_esc(n['num']), _esc(n['data'][8:10] + '/' + n['data'][5:7]), _brl(n['valor']), _esc(', '.join(n['cfops'])), _esc(n['motivo'])] for n in x['xml_sem_nota'][:400]], ['l', 'l', 'r', 'l', 'l'])
        p = [y for y in res['pendencias'] if y['cat'] == 'xml_itens']
        if p:
            t += _linhas_tabela(['Linha', 'Pendência', 'Orientação'], [[str(y['linha'] or '—'), _esc(y['titulo']), _esc(y['detalhe'])] for y in p], ['l', 'l', 'l'])
        return t
    if cid == 'contadores':
        return _linhas_tabela(['Contador', 'Antes', 'Depois'], [[_esc(x['registro']), '—' if x['antes'] is None else str(x['antes']), f'<b>{x["depois"]}</b>'] for x in a], ['l', 'r', 'r'])
    return ''


def gerar_relatorio_correcao_html(res):
    from efd_contribuicoes import _CSS, _linhas_tabela
    e = res['empresa']
    cats = res['categorias']
    erro_cats = [c for c in cats if not c['consequencia']]
    ach = sum(c['achados'] for c in erro_cats)
    cor = sum(c['corrigidos'] for c in erro_cats)
    pen = sum(c['pendentes'] for c in erro_cats)
    graf = [c for c in erro_cats if c['achados'] > 0]
    dados = [{'n': _CURTO.get(c['id'], c['titulo']), 'c': c['cor'], 'a': c['achados'], 'k': c['corrigidos']} for c in graf]
    js = _JS_CORR.replace('__DADOS__', repr(dados).replace("'", '"').replace('True', 'true').replace('False', 'false'))
    cab = (f'<div class="hdr"><b>FiscoCont+ · Correção da EFD-Contribuições</b><div>{_esc(e["nome"])} · CNPJ {_esc(e["cnpj"])} · Competência {_dt(e["ini"])} a {_dt(e["fim"])}'
           f' · arquivo {_esc(res["arquivo"])} · corrigido em {_esc(res["hoje"])}</div></div>')
    kpis = (f'<div class="kpis">'
            f'<div class="kpi"><b class="cnt" data-alvo="{ach}">0</b><span>Erros encontrados{" (PVA: " + str(res["pva"]["total"]) + ")" if res.get("pva") and res["pva"].get("total") else ""}</span></div>'
            f'<div class="kpi verde"><b class="cnt" data-alvo="{cor}" style="color:#0f6e56">0</b><span>Corrigidos pelo sistema</span></div>'
            f'<div class="kpi laranja"><b class="cnt" data-alvo="{pen}" style="color:#e8632b">0</b><span>Pendências (decisão sua)</span></div>'
            f'<div class="kpi destaque"><b class="cnt" data-alvo="{res["incluidas"]}">0</b><span>Registros incluídos no arquivo</span></div></div>')
    leg = ''.join(f'<div><i style="background:linear-gradient(135deg,{_mix(c["cor"], (255, 255, 255), .3)},{c["cor"]});box-shadow:0 2px 4px rgba(31,42,90,.3)"></i>{_esc(_CURTO.get(c["id"], c["titulo"]))}'
                  f'<br><b>{c["achados"]}</b> <span style="color:var(--ink2);font-size:11px">({round(100 * c["achados"] / ach) if ach else 0}%)</span></div>' for c in graf)
    pizza = (f'<div class="card chart"><h3>Erros por tipo</h3><div style="display:flex;align-items:center;justify-content:center;gap:20px 30px;flex-wrap:wrap;padding:6px 0 4px">'
             f'<div class="pizza-wrap"><svg id="corrPizza" width="220" height="220" viewBox="0 0 220 220" style="display:block;transition:transform 1.1s cubic-bezier(.2,.8,.2,1);transform-origin:110px 110px">'
             f'<defs><radialGradient id="corrGl" cx="34%" cy="24%" r="58%"><stop offset="0" stop-color="#fff" stop-opacity=".38"/><stop offset="100%" stop-color="#fff" stop-opacity="0"/></radialGradient></defs>'
             f'<g id="corrSlices"></g><circle cx="110" cy="110" r="92" fill="url(#corrGl)" style="pointer-events:none"/></svg></div>'
             f'<div class="leg" style="min-width:210px;gap:9px">{leg}</div></div></div>')
    mx = max([c['achados'] for c in graf] + [1])
    cols = ''
    for c in graf:
        ha, hk = max(6, round(190 * c['achados'] / mx)), (max(6, round(190 * c['corrigidos'] / mx)) if c['corrigidos'] else 0)
        cols += (f'<div class="bar-grp"><div class="bar-par"><div style="display:flex;flex-direction:column;align-items:center;justify-content:flex-end;height:100%"><span class="val-bar" style="color:{c["cor"]}">{c["achados"]}</span>'
                 f'<div class="b2" data-alvo="{ha}" style="background:{_grad_barra(c["cor"])};box-shadow:0 10px 16px {c["cor"]}55,inset 0 3px 0 rgba(255,255,255,.3)"></div></div>'
                 f'<div style="display:flex;flex-direction:column;align-items:center;justify-content:flex-end;height:100%"><span class="val-bar" style="color:#0f6e56">{c["corrigidos"]}</span>'
                 f'<div class="b2" data-alvo="{hk}" style="background:{_grad_barra("#0f9d6e")};box-shadow:0 10px 16px #0f9d6e55,inset 0 3px 0 rgba(255,255,255,.3)"></div></div></div>'
                 f'<div class="rot-bar">{_esc(_CURTO.get(c["id"], c["titulo"]))}</div></div>')
    colunas = (f'<div class="card chart"><h3>Encontrados × corrigidos, por tipo <small>(cor do tipo = encontrados · verde = corrigidos)</small></h3>'
               f'<div style="overflow-x:auto"><div style="display:flex;align-items:flex-end;gap:18px;padding-top:6px;margin:0 auto;width:max-content">{cols}</div></div></div>')
    avisos = ''.join(f'<div class="aviso">{_esc(a)}</div>' for a in res['avisos'])
    resumo_arq = _linhas_tabela(['Linhas antes', 'Linhas depois', 'Linhas removidas', 'Linhas alteradas', 'Registros incluídos'],
                                [[str(res['linhas_antes']), str(res['linhas_depois']), str(res['removidas']), str(res['alteradas']), str(res['incluidas'])]], ['r', 'r', 'r', 'r', 'r'])
    # ajustes incluídos (destaque: o usuário pediu que seja informado)
    aj = ''
    for x in res['ajustes']:
        aj += (f'<div class="card destaque-aj"><h3>Ajuste incluído no {x["registro"]} ({x["tributo"]}) — <span class="sel">INCLUÍDO PELO SISTEMA</span></h3>'
               f'<div class="txt">O {"M205" if x["tributo"] == "PIS" else "M605"} (DARF) soma <b>R$ {_brl(x["m205"])}</b> e a apuração do {x["pai"]} resultava em <b>R$ {_brl(x["m200"])}</b>. '
               f'Foi incluído um ajuste de {"acréscimo" if x["ind"] == "1" else "redução"} de <b>R$ {_brl(x["valor"])}</b>, e o {x["pai"]} e o {"M200" if x["tributo"] == "PIS" else "M600"} foram atualizados para fechar com o DARF.</div>'
               f'<div class="kv"><span>Registro</span><span><b>{x["registro"]}</b> (filho do {x["pai"]} da linha {x["pai_linha"]})</span>'
               f'<span>Tipo de ajuste</span><span>{x["ind"]} — {"Ajuste de acréscimo" if x["ind"] == "1" else "Ajuste de redução"}</span>'
               f'<span>Valor do ajuste</span><span>R$ {_brl(x["valor"])}</span><span>Código do ajuste</span><span>06 — Estorno</span>'
               f'<span>Descrição</span><span>{_esc(x["descr"])}</span><span>Data de referência</span><span>{_esc(x["dt"][:2] + "/" + x["dt"][2:4] + "/" + x["dt"][4:])}</span></div>'
               f'<div class="txt"><b class="rot">Linha incluída no arquivo:</b></div>{_reg_html(x["texto"], "novo")}'
               f'<div class="txt"><b class="rot">{x["pai"]} depois do ajuste (antes → depois):</b></div>{_reg_html(x["pai_antes"], "velho")}{_reg_html(x["pai_depois"], "novo")}'
               f'<div class="txt" style="color:var(--ink2);font-size:11.5px">Usei o {x["registro"]} (ajuste da contribuição apurada) e não o M110, porque o M110 é ajuste de crédito e só existe como filho do M100; '
               f'esta empresa não tem M100, e um ajuste de crédito não altera o campo {"12" if x["campo"].endswith("CUM_REC") else "08"} do {"M200" if x["tributo"] == "PIS" else "M600"}.</div></div>')
    # seções por tipo de erro
    secoes = ''
    for c in cats:
        o_que, fez = _EXPLICA[c['id']]
        pils = (f'<span class="pil ach">{c["achados"]} encontrado(s)</span>' if not c['consequencia'] else '') + \
               f'<span class="pil cor">{c["corrigidos"]} {"alteração(ões)" if c["consequencia"] else "corrigido(s)"}</span>' + \
               (f'<span class="pil pen">{c["pendentes"]} pendente(s)</span>' if c['pendentes'] else '')
        secoes += (f'<h2 class="secao"><span class="dot" style="background:{c["cor"]}"></span>{_esc(c["titulo"])}</h2>'
                   f'<div class="card" style="border-top:4px solid {c["cor"]}"><div class="cab-cat">{pils}</div>'
                   f'<div class="txt"><b class="rot">O que era:</b> {_esc(o_que)}</div><div class="txt"><b class="rot">O que o sistema fez:</b> {_esc(fez)}</div>'
                   f'<div style="height:8px"></div>{_tab_cat(c, res)}</div>')
    pend_html = ''
    if res['pendencias']:
        pend_html = ('<h2 class="secao"><span class="dot" style="background:#e8632b"></span>Pendências — precisam da sua decisão</h2><div class="card" style="border-top:4px solid #e8632b">' +
                     ''.join(f'<div class="nota"><b>{_esc(x["titulo"])}</b>{f" (linha {x[chr(108) + chr(105) + chr(110) + chr(104) + chr(97)]})" if x.get("linha") else ""}<br>{_esc(x["detalhe"])}</div>' for x in res['pendencias']) + '</div>')
    aten = ''
    if res['atencao']:
        at = res['atencao']
        exc_p, exc_c = sum(x['pis'] - x['esp_p'] for x in at), sum(x['cof'] - x['esp_c'] for x in at)
        aten = ('<h2 class="secao"><span class="dot" style="background:#f5a524"></span>Sinal de atenção (não alterado)</h2><div class="card" style="border-top:4px solid #f5a524">'
                f'<div class="txt"><b>{len(at)} linha(s) de NFC-e (C175, CST 01)</b> têm PIS ou COFINS lançado diferente de base × alíquota declarada. '
                f'Diferença somada: PIS <b>R$ {_brl(exc_p)}</b> · COFINS <b>R$ {_brl(exc_c)}</b>. Em alguns casos o valor lançado corresponde às alíquotas do regime não cumulativo (1,65% / 7,6%) '
                f'com a alíquota informada do regime cumulativo (0,65% / 3%). O sistema não mexe nisso: pode ser cadastro de produto no Domínio com a tributação errada, e a decisão é sua.</div>' +
                _linhas_tabela(['Linha', 'Base', 'Alíq. PIS', 'PIS lançado', 'PIS por base × alíq.', 'Alíq. COFINS', 'COFINS lançada', 'COFINS por base × alíq.'],
                               [[str(x['n']), _brl(x['bc']), _brl(x['aq']) + '%', _brl(x['pis']), _brl(x['esp_p']), _brl(x['aqc']) + '%', _brl(x['cof']), _brl(x['esp_c'])] for x in at[:25]],
                               ['l', 'r', 'r', 'r', 'r', 'r', 'r', 'r']) +
                (f'<div class="txt" style="color:var(--ink2)">Mostrando as 25 primeiras de {len(at)}.</div>' if len(at) > 25 else '') + '</div>')
    cn = res.get('cst_ncm') or []
    conf = ''
    if cn:
        al = [g for g in cn if g['alerta']]
        conf = ('<h2 class="secao"><span class="dot" style="background:#0ea5e9"></span>Conferência da tributação das NF-e de saída (CST × NCM)</h2>'
                '<div class="card" style="border-top:4px solid #0ea5e9"><div class="txt">' +
                (f'<b>{len(al)} grupo(s) para conferir</b> — o CST não combina com o NCM do produto. O sistema não muda o CST sozinho aqui: use o "Corrigir monofásico" ou corrija o cadastro no Domínio.'
                 if al else '<b>Nenhuma divergência</b>: o CST de PIS/COFINS dos itens das NF-e de saída (C170) combina com o NCM de cada produto.') +
                ' As NFC-e (C175) não trazem o produto: para conferir, use os XMLs.</div>' +
                _linhas_tabela(['NCM', 'Produto', 'CST', 'Itens', 'Valor', 'O NCM indica', 'Situação'],
                               [[_esc(g['ncm'] or '—'), _esc(g['produto'][:40]), _esc(g['cst']), str(g['itens']), _brl(g['valor']), _esc(g['indica'] or '—'),
                                 (f'<span class="bad">{_esc(g["alerta"])}</span>' if g['alerta'] else '<span class="ok">✓ ok</span>')] for g in cn[:80]],
                               ['l', 'l', 'c', 'r', 'r', 'l', 'l']) + '</div>')
    verif = _linhas_tabela(['Regra do PVA verificada no arquivo corrigido', 'Antes', 'Depois', 'Resultado'],
                           [[_esc(v[0]), str(v[1]), str(v[2]), '<span class="ok">✓ ok</span>' if v[2] == 0 else '<span class="bad">pendente</span>'] for v in res['verificacao']], ['l', 'r', 'r', 'c'])
    prox = ('<div class="card"><h3>Próximos passos</h3><div class="txt">1) Importe o arquivo corrigido no PVA e valide de novo — o PVA é quem dá a palavra final. '
            '2) Resolva as pendências acima. 3) Se o PVA apontar algo novo, envie o novo relatório de erros para o sistema conferir.</div></div>')
    corpo = (cab + kpis + f'<div class="grid2"{" style=\"grid-template-columns:1fr\"" if len(graf) > 4 else ""}>{pizza}{colunas}</div>' + avisos +
             f'<div class="card"><h3>Resumo do arquivo</h3>{resumo_arq}</div>' + aj + secoes + conf + pend_html + aten +
             f'<h2 class="secao"><span class="dot" style="background:#0f6e56"></span>Verificação depois da correção</h2><div class="card">{verif}</div>' + prox)
    return (f'<!doctype html><html lang="pt-BR"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>Correção EFD-Contribuições · {_esc(e["nome"])}</title>'
            f'<style>{_CSS}{_CSS_CORR}</style></head><body>{corpo}<script>{js}</script></body></html>')


def resumo_leve(res):
    return {'empresa': res['empresa'], 'arquivo': res['arquivo'], 'linhas_antes': res['linhas_antes'], 'linhas_depois': res['linhas_depois'],
            'removidas': res['removidas'], 'alteradas': res['alteradas'], 'incluidas': res['incluidas'],
            'categorias': [{'id': c['id'], 'titulo': c['titulo'], 'achados': c['achados'], 'corrigidos': c['corrigidos'], 'pendentes': c['pendentes']} for c in res['categorias']],
            'ajustes': [{'tributo': a['tributo'], 'registro': a['registro'], 'valor': a['valor'], 'ind': a['ind']} for a in res['ajustes']],
            'pendencias': len(res['pendencias']), 'avisos': res['avisos'],
            'xml': ({k: (v if not isinstance(v, list) else len(v)) for k, v in res['xml'].items()} if res.get('xml') else None)}


def corrigir_arquivo(sped_path, pva_path=None, saida_path=None, html_path=None, json_path=None, conta_ajuste='', conta_uso='359', conta_entrada='55', itens_genericos=False, incluir_0500=False, incluir_0900=False, xmls=None, nfce_918=False):
    import datetime
    import json
    import os
    with open(sped_path, 'r', encoding='latin-1', newline='') as fh:
        texto = fh.read()
    pva, aviso_pva = None, None
    if pva_path:
        try:
            pva = ler_erros_pva(pva_path)
        except Exception as ex:
            aviso_pva = f'Não consegui ler o relatório do PVA ({ex}); a correção seguiu só com o SPED.'
    novo, res = corrigir_efd(texto, pva, os.path.basename(sped_path), datetime.date.today().strftime('%d/%m/%Y'), conta_ajuste, conta_uso, conta_entrada, itens_genericos, incluir_0500, incluir_0900, xmls, nfce_918)
    if aviso_pva:
        res['avisos'].append(aviso_pva)
    if saida_path:
        with open(saida_path, 'w', encoding='latin-1', newline='') as fh:
            fh.write(novo)
    if html_path:
        with open(html_path, 'w', encoding='utf-8') as fh:
            fh.write(gerar_relatorio_correcao_html(res))
    if json_path:
        with open(json_path, 'w', encoding='utf-8') as fh:
            json.dump(resumo_leve(res), fh, ensure_ascii=False)
    return novo, res
