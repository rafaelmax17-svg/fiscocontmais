# -*- coding: utf-8 -*-
"""Crédito presumido de CBS sobre o estoque de 31/12/2026 (estoque de abertura da CBS).

Base legal (conferida, redação vigente):
  - LC 214/2025, art. 381 (I: regime cumulativo em 31/12/2026; II: bens sujeitos, na aquisição, à substituição tributária ou à
    incidência monofásica; III: parcela sujeita à vedação parcial de creditamento — regime misto); § 1º: só bens novos adquiridos
    de pessoa jurídica no País ou importados, para revenda, produção ou prestação de serviços; fora: alíquota zero, isenção,
    suspensão, não incidência, uso pessoal, ativo imobilizado e imóveis; § 3º: 9,25% (nacionais) ou PIS/COFINS-Importação pagos
    sem o adicional (importados); § 4º: apurar e apropriar até o último dia de junho de 2027; uso em 12 parcelas mensais, só contra
    débito de CBS.  Art. 383: o direito de usar extingue-se em 5 anos.
  - Decreto 12.955/2026, arts. 605 a 613 (custo de aquisição pelas regras do IRPJ; inventário em 31/12/2026; guarda por 5 anos;
    estorno nas devoluções a partir de 01/01/2027).
  - NT EFD-Contribuições 13/2026: registro F150 (NAT_BC_CRED 18, VL_BC_MEN_EST = 1/12, ALIQ 1,65 + 7,6 para nacionais,
    CST 50 a 56, DESC_EST da tabela "Descrição do Estoque de Abertura da CBS"), escriturado uma vez entre jan e jun/2027.

Entradas: inventário (Bloco H do SPED Fiscal ou planilha), SPED Fiscal com C170 das compras (liga cada item ao XML) e os XMLs.
Nada no SPED é alterado.
"""
import csv
import json
import os
import re
import sys
import unicodedata
import xml.etree.ElementTree as ET
from collections import defaultdict
from datetime import datetime

DESC_EST = {
    '1': 'Nacionais · regime cumulativo (Lei 9.718/1998)',
    '2': 'Importados · regime cumulativo',
    '21': 'Importados · regime cumulativo · alíquota ad rem',
    '3': 'Nacionais · regime misto (vedação parcial)',
    '4': 'Importados · regime misto (vedação parcial)',
    '41': 'Importados · regime misto · alíquota ad rem',
    '5': 'Nacionais · monofásico/ST · medicamentos (Lei 10.147/2000)',
    '6': 'Nacionais · monofásico/ST · veículos, autopeças, pneus e câmaras (Lei 10.485/2002)',
    '7': 'Nacionais · monofásico/ST · motocicletas (MP 2.158-35/2001)',
    '8': 'Nacionais · monofásico/ST · cigarros (Lei 9.532/1997)',
}
TIPOS = {'00': 'Mercadoria para revenda', '01': 'Matéria-prima', '02': 'Embalagem', '03': 'Produto em processo',
         '04': 'Produto acabado', '05': 'Subproduto', '06': 'Produto intermediário', '07': 'Uso e consumo',
         '08': 'Ativo imobilizado', '09': 'Serviços', '10': 'Outros insumos', '99': 'Outras'}
TIPO_OK = {'00', '01', '02', '03', '04'}
TIPO_FORA = {'07': 'Material de uso e consumo — não entra no estoque de abertura (Decreto 12.955/2026, art. 606)',
             '08': 'Ativo imobilizado — excluído (LC 214/2025, art. 381, § 1º)',
             '09': 'Serviço — não é bem material em estoque'}
CST_FORA = {'06': 'Comprado com alíquota zero de PIS/COFINS', '07': 'Comprado com isenção de PIS/COFINS',
            '08': 'Comprado sem incidência de PIS/COFINS', '09': 'Comprado com suspensão de PIS/COFINS'}
CST_ENT_FORA = {'71': 'Entrada com isenção de PIS/COFINS', '72': 'Entrada com suspensão de PIS/COFINS',
                '73': 'Entrada com alíquota zero de PIS/COFINS', '74': 'Entrada sem incidência de PIS/COFINS'}
COMPRA_FIM = {'101', '102', '111', '113', '116', '117', '118', '120', '121', '122', '126', '128', '401', '403', '651', '652', '653'}
BASE_LEGAL = ('LC 214/2025, art. 381 · Decreto 12.955/2026, arts. 605 a 613 · '
              'NT EFD-Contribuições 13/2026 (registro F150)')


def _n(s):
    return unicodedata.normalize('NFD', str(s or '')).encode('ascii', 'ignore').decode().lower().strip()


def _f(v):
    try:
        return float(str(v).strip().replace('.', '').replace(',', '.')) if isinstance(v, str) and ',' in v else float(v or 0)
    except (TypeError, ValueError):
        return 0.0


def _fm(v):
    return 'R$ ' + f'{v:,.2f}'.replace(',', 'X').replace('.', ',').replace('X', '.')


def _r2(v):
    from decimal import Decimal, ROUND_HALF_UP
    return float(Decimal(str(v)).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP))


def _br(v, d=2):
    return f'{v:.{d}f}'.replace('.', ',')


def _mono_desc(ncm):
    """DESC_EST dos monofásicos/ST que a NT 13/2026 lista (5 a 8), pelo NCM. None = sem código confirmado."""
    n = re.sub(r'\D', '', ncm or '')
    if n[:4] in ('3001', '3002', '3003', '3004'):
        return '5'
    if n[:4] in ('8701', '8702', '8703', '8704', '8705', '8706', '8708', '4011', '4013'):
        return '6'
    if n[:4] == '8711':
        return '7'
    if n[:4] == '2402':
        return '8'
    return None


def _eh_mono_ncm(ncm):
    """NCM que costuma ser monofásico/ST de PIS/COFINS (para quando o XML do fornecedor não mostra: Simples, CST 49/99)."""
    n = re.sub(r'\D', '', ncm or '')
    return bool(_mono_desc(n)) or n[:4] in ('2710', '2711', '2207', '3303', '3304', '3305', '3307', '2201', '2202', '2203')


# ------------------------------------------------------------------ leitura do SPED Fiscal
def ler_sped(texto):
    """0000, 0150, 0200, H005/H010 e C100/C170 de entrada."""
    emp = {'nome': '', 'cnpj': '', 'ie': '', 'uf': '', 'dt_ini': '', 'dt_fin': ''}
    part, itens, inv, dt_inv, compras = {}, {}, [], '', defaultdict(list)
    c100 = None
    for ln in texto.splitlines():
        if not ln.startswith('|'):
            continue
        f = ln.split('|')
        r = f[1] if len(f) > 1 else ''
        if r == '0000' and len(f) > 10:
            emp.update(dt_ini=f[4], dt_fin=f[5], nome=f[6], cnpj=f[7], uf=f[9], ie=f[10])
        elif r == '0150' and len(f) > 6:
            part[f[2]] = {'nome': f[3], 'cnpj': f[5], 'cpf': f[6]}
        elif r == '0200' and len(f) > 8:
            itens[f[2]] = {'descr': f[3], 'unid': f[6], 'tipo': f[7], 'ncm': f[8]}
        elif r == 'H005' and len(f) > 4:
            dt_inv = f[2]
        elif r == 'H010' and len(f) > 7:
            inv.append({'cod': f[2], 'unid': f[3], 'qtd': _f(f[4]), 'vl_unit': _f(f[5]), 'vl': _f(f[6]), 'prop': f[7],
                        'vl_ir': _f(f[11]) if len(f) > 11 else 0.0, 'dt_inv': dt_inv})
        elif r == 'C100' and len(f) > 11:
            c100 = {'oper': f[2], 'emit': f[3], 'part': f[4], 'mod': f[5], 'sit': f[6], 'chave': f[9], 'data': f[11] or f[10]}
        elif r == 'C170' and c100 and c100['oper'] == '0' and len(f) > 25 and c100['sit'] in ('00', '01', '06', '07', '08'):
            compras[f[3]].append({'chave': c100['chave'], 'nitem': f[2], 'qtd': _f(f[5]), 'vl': _f(f[7]), 'cfop': f[11],
                                  'cst_pis': f[25], 'data': c100['data'], 'part': c100['part'], 'emit_proprio': c100['emit'] == '0'})
    return emp, part, itens, inv, compras


# ------------------------------------------------------------------ planilha de inventário
def ler_planilha(caminho):
    """Planilha (.xlsx/.csv) com código, descrição, NCM, quantidade e valor. Cabeçalho reconhecido pelo nome."""
    linhas = []
    if caminho.lower().endswith(('.xlsx', '.xlsm')):
        from openpyxl import load_workbook
        wb = load_workbook(caminho, read_only=True, data_only=True)
        for ws in wb.worksheets:
            rows = [list(r) for r in ws.iter_rows(values_only=True)]
            if rows:
                linhas = rows
                break
    else:
        with open(caminho, encoding='utf-8-sig', errors='replace') as fh:
            amostra = fh.read(4000)
            fh.seek(0)
            sep = ';' if amostra.count(';') > amostra.count(',') else ','
            linhas = list(csv.reader(fh, delimiter=sep))
    cab, ini = None, 0
    for i, r in enumerate(linhas[:30]):
        nomes = [_n(c) for c in r]
        if any('cod' in c for c in nomes) and any(('valor' in c or 'total' in c or 'custo' in c) for c in nomes):
            cab, ini = nomes, i + 1
            break
    if not cab:
        raise ValueError('Não achei o cabeçalho da planilha. Ela precisa ter colunas de código e de valor '
                         '(ex.: Código, Descrição, NCM, Quantidade, Valor unitário, Valor total).')

    def col(*chaves, evita=()):
        for j, c in enumerate(cab):
            if any(k in c for k in chaves) and not any(e in c for e in evita):
                return j
        return None
    jc = col('cod')
    jd = col('descr', 'produto', 'item', evita=('cod',))
    jn = col('ncm')
    jq = col('quant', 'qtd', 'qtde')
    ju = col('unit', evita=('unid',))
    jt = col('total', 'custo', 'valor', evita=('unit',))
    jtp = col('tipo')
    out = []
    for r in linhas[ini:]:
        if not r or jc is None or jc >= len(r) or r[jc] in (None, ''):
            continue
        g = lambda j: (r[j] if j is not None and j < len(r) else None)
        q, u, t = _f(g(jq)), _f(g(ju)), _f(g(jt))
        if not t and q and u:
            t = round(q * u, 2)
        if t <= 0:
            continue
        cod = str(g(jc)).strip()
        if cod.endswith('.0'):
            cod = cod[:-2]
        tp = str(g(jtp) or '').strip()
        tp = tp.zfill(2) if tp.isdigit() else ''
        out.append({'cod': cod, 'descr': str(g(jd) or '').strip(), 'ncm': re.sub(r'\D', '', str(g(jn) or '')),
                    'qtd': q, 'vl': t, 'vl_ir': 0.0, 'prop': '0', 'tipo': tp, 'unid': ''})
    if not out:
        raise ValueError('A planilha não tem itens com valor.')
    return out


# ------------------------------------------------------------------ XMLs de compra
def _ns(el):
    return el.tag.split('}')[0] + '}' if el.tag.startswith('{') else ''


def ler_xml_compra(txt):
    """Itens com o PIS/COFINS da aquisição: {chave, emit_cnpj, emit_cpf, crt, tp, data, itens: {nItem: {...}}}."""
    try:
        raiz = ET.fromstring(txt.encode('utf-8') if isinstance(txt, str) else txt)
    except ET.ParseError:
        return None
    ns = _ns(raiz)
    inf = raiz.find(f'.//{ns}infNFe')
    if inf is None:
        return None
    chave = re.sub(r'\D', '', inf.get('Id', ''))[-44:]
    t = lambda el, p: (el.findtext('/'.join(ns + x for x in p.split('/'))) or '') if el is not None else ''
    emit = inf.find(f'{ns}emit')
    ide = inf.find(f'{ns}ide')
    d = {'chave': chave, 'emit_cnpj': t(emit, 'CNPJ') if emit is not None else '', 'emit_cpf': t(emit, 'CPF') if emit is not None else '',
         'crt': t(emit, 'CRT') if emit is not None else '', 'tp': t(ide, 'tpNF') if ide is not None else '',
         'data': (t(ide, 'dhEmi') or t(ide, 'dEmi'))[:10] if ide is not None else '', 'itens': {}}
    for det in inf.findall(f'{ns}det'):
        prod, imp = det.find(f'{ns}prod'), det.find(f'{ns}imposto')
        if prod is None:
            continue
        it = {'cprod': t(prod, 'cProd'), 'ncm': t(prod, 'NCM'), 'cfop': t(prod, 'CFOP'), 'q': _f(t(prod, 'qCom')),
              'vprod': _f(t(prod, 'vProd')), 'cst_pis': '', 'bc_pis': 0.0, 'p_pis': 0.0, 'v_pis': 0.0,
              'cst_cof': '', 'p_cof': 0.0, 'v_cof': 0.0, 'q_bc': 0.0}
        if imp is not None:
            for grp, pre in (('PIS', 'pis'), ('COFINS', 'cof')):
                g = imp.find(f'{ns}{grp}')
                if g is not None and len(g):
                    sub = g[0]
                    it['cst_' + pre] = t(sub, 'CST')
                    it['p_' + pre] = _f(t(sub, f'p{grp}'))
                    it['v_' + pre] = _f(t(sub, f'v{grp}'))
                    if pre == 'pis':
                        it['bc_pis'] = _f(t(sub, 'vBC'))
                        it['q_bc'] = _f(t(sub, 'qBCProd'))
        d['itens'][det.get('nItem', '')] = it
    return d


def ler_xmls(caminhos):
    from fiscal_core import coletar_xmls, _read_text
    docs, lidos = {}, 0
    for c in coletar_xmls(caminhos or []):
        try:
            d = ler_xml_compra(_read_text(c))
        except Exception:
            d = None
        if d and d['chave']:
            docs[d['chave']] = d
            lidos += 1
    return docs, lidos


def _item_xml(doc, compra):
    """Item do XML que corresponde ao C170 (nItem; se o valor não bate, o de valor mais próximo)."""
    it = doc['itens'].get(str(int(compra['nitem']))) if compra['nitem'].isdigit() else None
    if it and (abs(it['vprod'] - compra['vl']) <= max(1.0, compra['vl'] * 0.02) or abs(it['q'] - compra['qtd']) < 1e-6):
        return it
    melhor = min(doc['itens'].values(), key=lambda x: abs(x['vprod'] - compra['vl']), default=None)
    if melhor and abs(melhor['vprod'] - compra['vl']) <= max(1.0, compra['vl'] * 0.02):
        return melhor
    return it


# ------------------------------------------------------------------ classificação
def classificar(inv, itens0200, compras, part, docs, regime, misto, emp_cnpj, dt_limite='20261231'):
    """Cada linha do inventário → {grupo: 'ok'|'fora'|'conferir', desc_est, base, aliq_pis, aliq_cof, motivo, conferir_key}."""
    out = []
    for r in inv:
        cad = itens0200.get(r['cod'], {})
        ncm = r.get('ncm') or cad.get('ncm', '')
        tipo = r.get('tipo') or cad.get('tipo', '')
        descr = r.get('descr') or cad.get('descr', '')
        custo = r['vl_ir'] if r.get('vl_ir') else r['vl']
        x = {'cod': r['cod'], 'descr': descr, 'ncm': ncm, 'tipo': tipo, 'qtd': r['qtd'], 'unid': r.get('unid') or cad.get('unid', ''),
             'custo': round(custo, 2), 'grupo': 'conferir', 'desc_est': '', 'base': 0.0, 'aliq_pis': 1.65, 'aliq_cof': 7.6,
             'motivo': '', 'ck': '', 'compra': '', 'cst_compra': '', 'fornecedor': ''}
        out.append(x)
        if r.get('prop') == '2':
            x.update(grupo='fora', motivo='Bem de terceiros em poder da empresa — não é estoque próprio')
            continue
        if tipo in TIPO_FORA:
            x.update(grupo='fora', motivo=TIPO_FORA[tipo])
            continue
        # última compra até 31/12/2026
        cands = [c for c in compras.get(r['cod'], []) if c['data'] and (c['data'][4:] + c['data'][2:4] + c['data'][:2]) <= dt_limite]
        cands.sort(key=lambda c: c['data'][4:] + c['data'][2:4] + c['data'][:2])
        prefer = [c for c in cands if c['cfop'][1:] in COMPRA_FIM or c['cfop'][:1] == '3']
        ult = (prefer or cands or [None])[-1]
        importado, it, doc = False, None, None
        if ult:
            x['compra'] = ult['data'][:2] + '/' + ult['data'][2:4] + '/' + ult['data'][4:]
            importado = ult['cfop'][:1] == '3'
            doc = docs.get(ult['chave'])
            if doc:
                it = _item_xml(doc, ult)
            p = part.get(ult['part'], {})
            x['fornecedor'] = p.get('nome', '')
            pf = (doc and doc['emit_cpf'] and not doc['emit_cnpj'] and not importado and doc['tp'] == '1') or \
                 (not doc and p.get('cpf') and not p.get('cnpj') and not importado)
            if pf:
                x.update(grupo='fora', motivo='Comprado de pessoa física — o crédito exige compra de pessoa jurídica (art. 381, § 1º)')
                continue
        mono = False
        # ---- importados
        if importado:
            x['cst_compra'] = 'importação'
            if not it or not it['v_pis']:
                x.update(grupo='conferir', motivo='Importado sem o XML da nota de importação — informe o PIS/COFINS-Importação pago',
                         ck='import')
                continue
            frac = (r['qtd'] / it['q']) if (it['q'] and r['qtd']) else ((custo / it['vprod']) if it['vprod'] else 0)
            p_cof = it['p_cof']
            adic = 1.0 if p_cof >= 8.6 else 0.0          # adicional da Cofins-Importação (Lei 10.865/2004, art. 8º, § 21) fica de fora
            base = round(it['bc_pis'] * frac, 2)
            if regime == 'real' and not misto:
                x.update(grupo='fora', motivo='Lucro Real: a importação já gerou crédito de PIS/COFINS no regime não cumulativo')
                continue
            de = '2' if regime == 'presumido' else '4'
            if regime == 'real':
                base = round(base * misto / 100, 2)
            x.update(grupo='conferir', desc_est=de, base=base, aliq_pis=it['p_pis'], aliq_cof=round(p_cof - adic, 4), ck='import',
                     motivo='Importado: crédito = PIS/COFINS-Importação pagos, sem o adicional (conferir a base proporcional ao estoque)')
            continue
        # ---- nacionais: CST do PIS na compra (XML do fornecedor) ou, sem XML, o CST da entrada no C170
        cst = (it or {}).get('cst_pis', '')
        x['cst_compra'] = f'CST {cst}' if cst else ''
        simples = bool(doc and doc['crt'] in ('1', '2', '4'))
        if not cst and ult:
            ce = ult['cst_pis']
            x['cst_compra'] = f'entrada CST {ce}' if ce else ''
            if ce in CST_ENT_FORA:
                x.update(grupo='fora', motivo=CST_ENT_FORA[ce] + ' (escrituração da entrada)')
                continue
            if ce == '75':
                mono = True
            elif ce in ('50', '51', '52', '53', '54', '55', '56') and regime == 'real':
                cst = '01'
        if cst in CST_FORA:
            x.update(grupo='fora', motivo=CST_FORA[cst] + ' — excluído (art. 381, § 1º)')
            continue
        if cst in ('04', '05') or mono or (cst in ('49', '99', '') and _eh_mono_ncm(ncm) and ult):
            de = _mono_desc(ncm)
            x['grupo'] = 'mono'
            if de:
                x.update(grupo='ok', desc_est=de, base=x['custo'],
                         motivo=f'Comprado no monofásico/substituição de PIS/COFINS (art. 381, II) · {DESC_EST[de].split("· ")[-1]}')
            else:
                x.update(grupo='conferir', base=x['custo'], ck='mono:' + re.sub(r'\D', '', ncm)[:4],
                         motivo='Comprado no monofásico/substituição de PIS/COFINS (art. 381, II), mas a NT 13/2026 não traz código '
                                'para este produto na tabela que conferimos — escolha o enquadramento')
            if tipo and tipo not in TIPO_OK and x['grupo'] == 'ok':
                x.update(grupo='conferir', ck='tipo:' + tipo, motivo=x['motivo'] + f' · item cadastrado como "{TIPOS.get(tipo, tipo)}"')
            continue
        if tipo and tipo not in TIPO_OK:
            x.update(grupo='conferir', base=x['custo'], ck='tipo:' + tipo, desc_est='1' if regime == 'presumido' else '',
                     motivo=f'Item cadastrado como "{TIPOS.get(tipo, tipo)}" — entra só se for usado na produção ou na prestação do serviço')
            continue
        if not ult:
            x.update(grupo='conferir', base=x['custo'], ck='semcompra', desc_est='1' if regime == 'presumido' else '',
                     motivo='Sem compra localizada nos SPED/XMLs informados — não dá para confirmar como foi o PIS/COFINS na aquisição')
            continue
        if regime == 'presumido':
            if cst in ('01', '02', '03') or simples:
                x.update(grupo='ok', desc_est='1', base=x['custo'],
                         motivo='Lucro Presumido em 31/12/2026: estoque sem crédito de PIS/COFINS (art. 381, I) · 9,25% sobre o custo')
            else:
                x.update(grupo='conferir', desc_est='1', base=x['custo'], ck='cst:' + (cst or 'sem'),
                         motivo=f'PIS/COFINS da compra com {"CST " + cst if cst else "CST não informado"} — confirmar se foi tributado')
            continue
        # Lucro Real (não cumulativo)
        if misto > 0 and (cst in ('01', '02', '03') or simples or cst in ('49', '99')):
            x.update(grupo='ok', desc_est='3', base=round(x['custo'] * misto / 100, 2),
                     motivo=f'Lucro Real com regime misto: {_br(misto)}% do custo sujeito à vedação parcial de crédito (art. 381, III)')
            continue
        x.update(grupo='fora', motivo='Lucro Real: a compra já gerou crédito de PIS/COFINS no regime não cumulativo')
    return out


def aplicar_ajustes(linhas, ajustes):
    """ajustes: {conferir_key: desc_est | 'fora'} escolhidos na tela."""
    for x in linhas:
        if x['grupo'] != 'conferir':
            continue
        a = (ajustes or {}).get(x['ck'])
        if not a:
            continue
        if a == 'fora':
            x.update(grupo='fora', motivo=x['motivo'] + ' · excluído na conferência')
        else:
            x.update(grupo='ok', desc_est=a if x['ck'] != 'import' else (x['desc_est'] or a),
                     base=x['base'] or x['custo'], motivo=x['motivo'] + ' · incluído na conferência')
    return linhas


def montar_f150(linhas, cst='50', regime='presumido'):
    """Um F150 por DESC_EST (e par de alíquotas, nos importados). VL_TOT_EST = custo do estoque do grupo; EST_IMP = parte sem direito."""
    g = defaultdict(lambda: {'tot': 0.0, 'base': 0.0})
    for x in linhas:
        if x['grupo'] == 'ok':
            k = (x['desc_est'], round(x['aliq_pis'], 4), round(x['aliq_cof'], 4))
            g[k]['tot'] += x['custo']
            g[k]['base'] += x['base']
        elif x['grupo'] == 'fora' and regime == 'presumido':
            g[('1', 1.65, 7.6)]['tot'] += x['custo']        # no Presumido, o que não tem direito entra no EST_IMP do grupo 1
    regs, total_mes = [], 0.0
    for (de, ap, ac), v in sorted(g.items(), key=lambda kv: (int(kv[0][0]) if kv[0][0].isdigit() else 99, kv[0][1])):
        base = round(v['base'], 2)
        if base <= 0:
            continue
        tot = round(max(v['tot'], base), 2)
        imp = round(tot - base, 2)
        men = _r2(base / 12)
        vp, vc = _r2(men * ap / 100), _r2(men * ac / 100)
        total_mes += vp + vc
        regs.append({'desc_est': de, 'descricao': DESC_EST.get(de, de), 'vl_tot': tot, 'est_imp': imp, 'base': base, 'men': men,
                     'aliq_pis': ap, 'vl_pis': vp, 'aliq_cof': ac, 'vl_cof': vc, 'cred_mes': round(vp + vc, 2),
                     'linha': '|'.join(['', 'F150', '18', _br(tot), _br(imp), _br(base), _br(men), cst, _br(ap, 4), _br(vp),
                                        cst, _br(ac, 4), _br(vc), de, '', ''])})
    return regs, round(total_mes, 2)


def analisar(inventario, speds, xmls, regime, misto=0.0, cst='50', ajustes=None):
    from fiscal_core import _read_text
    emp, part, itens0200, compras = {}, {}, {}, defaultdict(list)
    inv, dt_inv, fonte = [], '', ''
    lidos_sped = 0
    for s in speds or []:
        tx = _read_text(s)
        if '|0000|' not in tx[:3000]:
            continue
        e, p, i, h, c = ler_sped(tx)
        lidos_sped += 1
        if not emp.get('cnpj'):
            emp = e
        part.update(p)
        for k, v in i.items():
            itens0200.setdefault(k, v)
        for k, v in c.items():
            compras[k] += v
        if h and not inv:
            inv, dt_inv, fonte = h, h[0]['dt_inv'], 'Bloco H do SPED Fiscal (' + os.path.basename(s) + ')'
    if inventario and inventario not in (speds or []):
        if inventario.lower().endswith('.txt'):
            tx = _read_text(inventario)
            e, p, i, h, c = ler_sped(tx)
            emp = emp if emp.get('cnpj') else e
            part.update(p)
            for k, v in i.items():
                itens0200[k] = v
            for k, v in c.items():
                compras[k] += v
            if not h:
                raise ValueError('O SPED do inventário não tem o Bloco H (registros H005/H010).')
            inv, dt_inv, fonte = h, h[0]['dt_inv'], 'Bloco H do SPED Fiscal (' + os.path.basename(inventario) + ')'
        else:
            inv, fonte = ler_planilha(inventario), 'Planilha (' + os.path.basename(inventario) + ')'
            dt_inv = '31122026'
    if not inv:
        raise ValueError('Informe o inventário de 31/12/2026: o SPED Fiscal com o Bloco H ou a planilha.')
    docs, lidos_xml = ler_xmls(xmls)
    linhas = classificar(inv, itens0200, compras, part, docs, regime, float(misto or 0), emp.get('cnpj', ''))
    conf = defaultdict(lambda: {'itens': 0, 'valor': 0.0, 'motivo': '', 'sugestao': ''})
    for x in linhas:
        if x['grupo'] == 'conferir':
            c = conf[x['ck']]
            c['itens'] += 1
            c['valor'] = round(c['valor'] + x['custo'], 2)
            c['motivo'] = re.sub(r' · item cadastrado.*$', '', x['motivo'])
            c['sugestao'] = x['desc_est'] or ('1' if regime == 'presumido' and not x['ck'].startswith('mono:') else '')
            if x['ck'][5:] in ('3303', '3304', '3305', '3307', '3401', '9603'):
                c['sugestao'] = '5'      # Lei 10.147/2000, art. 1º, I, "b" (perfumaria e higiene) — mesmo inciso do código 5 da NT
            c.setdefault('ncm', x['ncm'][:4])
            c.setdefault('exemplo', x['descr'][:60])
    for k, c in conf.items():                      # a decisão fica registrada: o grupo continua na tela para trocar a escolha
        c['decisao'] = (ajustes or {}).get(k, '')
    aplicar_ajustes(linhas, ajustes or {})
    regs, cred_mes = montar_f150(linhas, cst, regime)
    tot = lambda g: round(sum(x['custo'] for x in linhas if x['grupo'] == g), 2)
    motivos = defaultdict(lambda: [0, 0.0])
    for x in linhas:
        if x['grupo'] == 'fora':
            m = re.sub(r' — excluído.*$| \(.*$', '', x['motivo'])
            motivos[m][0] += 1
            motivos[m][1] = round(motivos[m][1] + x['custo'], 2)
    resto_misto = round(sum(x['custo'] - x['base'] for x in linhas if x['grupo'] == 'ok' and x['desc_est'] in ('3', '4')), 2)
    if resto_misto > 0:
        motivos['Lucro Real: parte do custo fora da vedação parcial (já gerou crédito de PIS/COFINS)'] = [
            sum(1 for x in linhas if x['grupo'] == 'ok' and x['desc_est'] in ('3', '4')), resto_misto]
    base = round(sum(r['base'] for r in regs), 2)
    res = {
        'empresa': emp.get('nome', ''), 'cnpj': emp.get('cnpj', ''), 'ie': emp.get('ie', ''), 'regime': regime, 'misto': misto, 'cst': cst,
        'dt_inv': dt_inv, 'fonte': fonte, 'aviso_data': (dt_inv and dt_inv != '31122026'),
        'speds': lidos_sped, 'xmls': lidos_xml, 'itens': len(linhas),
        'estoque_total': round(sum(x['custo'] for x in linhas), 2), 'base': base,
        'sem_direito': round(tot('fora') + resto_misto, 2), 'conferir_valor': tot('conferir'), 'conferir_itens': sum(1 for x in linhas if x['grupo'] == 'conferir'),
        'credito_mes': cred_mes, 'credito_total': round(cred_mes * 12, 2),
        'f150': regs, 'conferir': [dict(v, chave=k) for k, v in sorted(conf.items(), key=lambda kv: -kv[1]['valor'])],
        'motivos_fora': [{'motivo': k, 'itens': v[0], 'valor': v[1]} for k, v in sorted(motivos.items(), key=lambda kv: -kv[1][1])],
        'linhas': linhas, 'base_legal': BASE_LEGAL, 'gerado': datetime.now().strftime('%d/%m/%Y %H:%M'),
    }
    return res


# ------------------------------------------------------------------ relatórios
def _cnpj(c):
    c = re.sub(r'\D', '', c or '')
    return f'{c[:2]}.{c[2:5]}.{c[5:8]}/{c[8:12]}-{c[12:]}' if len(c) == 14 else c


def gerar_html(res, pdf=False):
    e = lambda s: str(s if s is not None else '').replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;')
    reg = 'Lucro Real (não cumulativo)' if res['regime'] == 'real' else 'Lucro Presumido (cumulativo)'
    if res['regime'] == 'real' and res['misto']:
        reg += f" · regime misto {_br(res['misto'])}%"
    tot = res['estoque_total'] or 1
    pct = lambda v: f'{max(0.0, v / tot * 100):.2f}'
    kp = lambda rot, v, cls='': f'<div class="k {cls}"><span>{rot}</span><b>{v}</b></div>'
    f150 = ''.join(f"<tr><td>{e(r['desc_est'])} · {e(r['descricao'])}</td><td class=r>{_fm(r['base'])}</td><td class=r>{_fm(r['men'])}</td>"
                   f"<td class=r>{_br(r['aliq_pis'], 2)}% + {_br(r['aliq_cof'], 2)}%</td><td class=r><b>{_fm(r['cred_mes'])}</b></td></tr>"
                   for r in res['f150']) or '<tr><td colspan=5 class=mu>Nenhum item com direito ao crédito até agora.</td></tr>'
    linhas_f150 = '\n'.join(r['linha'] for r in res['f150'])
    fora = ''.join(f"<tr><td>{e(m['motivo'])}</td><td class=r>{m['itens']}</td><td class=r>{_fm(m['valor'])}</td></tr>" for m in res['motivos_fora']) \
        or '<tr><td colspan=3 class=mu>Nenhum item excluído.</td></tr>'
    dec = lambda d: ("<span class='tg at'>Pendente</span>" if not d else "<span class='tg no'>Excluído</span>" if d == 'fora'
                     else f"<span class='tg ok'>Incluído · código {e(d)}</span>")
    conf = ''.join(f"<tr><td>{e(c['motivo'])}<small>{e(c.get('exemplo', ''))}</small></td><td class=r>{c['itens']}</td><td class=r>{_fm(c['valor'])}</td><td>{dec(c.get('decisao'))}</td></tr>"
                   for c in res['conferir']) or '<tr><td colspan=4 class=mu>Nada a conferir.</td></tr>'
    TAG = {'ok': ('Gera crédito', 'ok'), 'fora': ('Sem direito', 'no'), 'conferir': ('Conferir', 'at')}
    lim = 400 if not pdf else 0
    itens = sorted(res['linhas'], key=lambda x: ({'conferir': 0, 'ok': 1, 'fora': 2}[x['grupo']], -x['custo']))
    rows = ''.join(f"<tr data-g='{x['grupo']}'><td>{e(x['cod'])}</td><td>{e(x['descr'][:70])}</td><td>{e(x['ncm'])}</td><td class=r>{_fm(x['custo'])}</td>"
                   f"<td>{e(x['cst_compra'])}{(' · ' + e(x['compra'])) if x['compra'] else ''}</td>"
                   f"<td><span class='tg {TAG[x['grupo']][1]}'>{TAG[x['grupo']][0]}</span></td><td class=mu2>{e(x['motivo'])}</td></tr>"
                   for x in (itens[:lim] if lim else []))
    resto = len(itens) - lim if lim and len(itens) > lim else 0
    data_inv = res['dt_inv'][:2] + '/' + res['dt_inv'][2:4] + '/' + res['dt_inv'][4:] if res['dt_inv'] else ''
    aviso = (f"<div class=warn>O inventário informado é de {data_inv}. O crédito usa o inventário de 31/12/2026 (Decreto 12.955/2026, art. 608).</div>"
             if res['aviso_data'] else '')
    return f"""<!DOCTYPE html><html lang=pt-br><head><meta charset=utf-8><title>Crédito de CBS sobre o estoque · {e(res['empresa'])}</title><style>
*{{box-sizing:border-box;margin:0;padding:0}}body{{font:13.5px/1.5 'Segoe UI',Roboto,Arial,sans-serif;background:#f4f6fb;color:#141b2d;padding:{'14px' if pdf else '20px 24px'}}}
.hero{{background:linear-gradient(120deg,#141733,#2b2f7a 60%,#7c3aed);color:#fff;border-radius:16px;padding:16px 20px;display:flex;justify-content:space-between;gap:14px;flex-wrap:wrap;align-items:center;margin-bottom:12px}}
.hero h1{{font-size:19px}}.hero p{{color:#d6d9f5;font-size:12.5px}}
.tl{{display:flex;gap:7px;flex-wrap:wrap}}.tl div{{background:rgba(255,255,255,.12);border:1px solid rgba(255,255,255,.22);border-radius:11px;padding:6px 11px;font-size:11px;color:#e4e6ff;text-align:center}}.tl b{{display:block;color:#fff;font-size:12.5px}}
.kp{{display:grid;grid-template-columns:repeat(5,1fr);gap:10px;margin-bottom:12px}}
.k{{background:#fff;border-radius:13px;padding:10px 14px;box-shadow:0 1px 2px rgba(20,30,60,.05),0 8px 22px rgba(20,30,60,.06);{'' if pdf else 'animation:up .5s ease both'}}}
.k span{{font-size:11.5px;color:#5a6785}}.k b{{display:block;font-size:19px}}.k.h{{background:linear-gradient(135deg,#4f46e5,#7c3aed);color:#fff}}.k.h span{{color:#e0e7ff}}
.card{{background:#fff;border-radius:14px;box-shadow:0 1px 2px rgba(20,30,60,.05),0 8px 22px rgba(20,30,60,.06);padding:14px 16px;margin-bottom:12px;{'' if pdf else 'animation:up .5s ease both'}}}
.g2{{display:grid;grid-template-columns:1fr 1fr;gap:12px}}.g2 .card{{margin-bottom:12px}}
h3{{font-size:14px;margin-bottom:8px}}table{{width:100%;border-collapse:collapse;font-size:12px}}th{{text-align:left;font-size:10px;color:#7a849e;letter-spacing:.4px;padding:5px 7px;border-bottom:1.5px solid #e5e9f1;text-transform:uppercase}}
td{{padding:6px 7px;border-bottom:1px solid #f0f2f7;vertical-align:top}}td small{{display:block;color:#7a849e;font-size:11px}}.r{{text-align:right;white-space:nowrap}}.mu{{color:#7a849e;text-align:center}}.mu2{{color:#5a6785;font-size:11.3px}}
.tg{{font-size:10.5px;font-weight:700;border-radius:6px;padding:2px 7px;white-space:nowrap}}.ok{{background:#dcfce7;color:#15803d}}.no{{background:#fee2e2;color:#b91c1c}}.at{{background:#fef3c7;color:#92400e}}
.bar{{height:10px;border-radius:6px;background:#eef0f7;overflow:hidden;display:flex;margin:4px 0 10px}}.bar i{{display:block;height:100%;{'' if pdf else 'animation:gr 1s ease both'}}}
.code{{font-family:Consolas,monospace;font-size:11.5px;background:#0b1020;color:#c7d2fe;border-radius:9px;padding:9px 11px;margin-top:6px;white-space:pre-wrap;word-break:break-all}}
.warn{{background:#fff7ed;border:1px solid #fed7aa;color:#9a3412;border-radius:10px;padding:8px 12px;margin-bottom:12px}}
.fl{{display:flex;gap:6px;margin-bottom:8px}}.fl button{{border:1px solid #dfe3ee;background:#fff;border-radius:8px;padding:4px 10px;font:600 12px inherit;cursor:pointer}}.fl button.on{{background:#141733;color:#fff;border-color:#141733}}
.rod{{font-size:11px;color:#7a849e;margin-top:4px}}
@keyframes up{{from{{opacity:0;transform:translateY(6px)}}to{{opacity:1;transform:none}}}}@keyframes gr{{from{{width:0}}}}
</style></head><body>
<div class=hero><div><h1>Crédito presumido de CBS · Estoque de 31/12/2026</h1><p>{e(res['empresa'])} · CNPJ {_cnpj(res['cnpj'])} · {e(reg)}</p><p>{e(res['base_legal'])}</p></div>
<div class=tl><div>31/12/2026<b>Inventário</b></div><div>até 30/06/2027<b>F150 na EFD-Contrib.</b></div><div>mês seguinte<b>12 parcelas</b></div><div>só abate<b>débito de CBS</b></div></div></div>
{aviso}
<div class=kp>{kp('Estoque total', _fm(res['estoque_total']))}{kp('Sem direito ao crédito', _fm(res['sem_direito']))}{kp('Base do crédito', _fm(res['base']))}{kp('Crédito presumido total', _fm(res['credito_total']), 'h')}{kp('Parcela mensal (1/12)', _fm(res['credito_mes']))}</div>
<div class=card><h3>Composição do estoque</h3><div class=bar><i style="width:{pct(res['base'])}%;background:#22c55e"></i><i style="width:{pct(res['sem_direito'])}%;background:#ef4444"></i><i style="width:{pct(res['conferir_valor'])}%;background:#f59e0b"></i></div>
<table><tr><th>Código F150 (DESC_EST)</th><th class=r>Base</th><th class=r>Base mensal</th><th class=r>Alíquotas</th><th class=r>Crédito por mês</th></tr>{f150}</table></div>
<div class=g2><div class=card><h3>Sem direito ao crédito</h3><table><tr><th>Motivo</th><th class=r>Itens</th><th class=r>Valor</th></tr>{fora}</table></div>
<div class=card><h3>Para conferir ({res['conferir_itens']} pendente(s) · fora do cálculo até a decisão)</h3><table><tr><th>Motivo</th><th class=r>Itens</th><th class=r>Valor</th><th>Decisão</th></tr>{conf}</table></div></div>
<div class=card><h3>Registro F150 para a EFD-Contribuições (escriturar uma vez, entre janeiro e junho de 2027)</h3>
<div class=code>{e(linhas_f150) or 'Sem F150: nenhum item com direito ao crédito.'}</div>
<p class=rod>CST {e(res['cst'])} em PIS e COFINS (a NT aceita de 50 a 56 — confirme com a operação da empresa). A Apuração Assistida libera o crédito em 12 parcelas iguais a partir do período seguinte. Devoluções de itens deste estoque a partir de 01/01/2027 exigem estorno do crédito (Decreto 12.955/2026, art. 611). Guarde esta memória de cálculo por 5 anos.</p></div>
{'' if pdf else f'''<div class=card><h3>Itens ({res['itens']})</h3><div class=fl><button class=on data-f="">Todos</button><button data-f="conferir">Conferir</button><button data-f="ok">Gera crédito</button><button data-f="fora">Sem direito</button></div>
<table id=t><tr><th>Código</th><th>Descrição</th><th>NCM</th><th class=r>Custo</th><th>PIS/COFINS na compra</th><th>Situação</th><th>Motivo</th></tr>{rows}</table>
{f"<p class=rod>Mostrando 400 de {len(itens)} itens. A lista completa está no Excel.</p>" if resto else ''}</div>
<script>document.querySelectorAll('.fl button').forEach(b=>b.onclick=()=>{{document.querySelectorAll('.fl button').forEach(x=>x.classList.toggle('on',x===b));const f=b.dataset.f;document.querySelectorAll('#t tr[data-g]').forEach(r=>r.style.display=!f||r.dataset.g===f?'':'none');}});</script>'''}
<p class=rod>Fonte do inventário: {e(res['fonte'])} · {res['speds']} SPED(s) e {res['xmls']} XML(s) lidos · gerado pelo FiscoCont+ em {e(res['gerado'])}</p>
</body></html>"""


def gerar_xlsx(res, caminho):
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill, Alignment
    from openpyxl.utils import get_column_letter
    wb = Workbook()
    HDR, HF = PatternFill('solid', fgColor='1F2937'), Font(name='Calibri', size=10, bold=True, color='FFFFFF')
    F, B = Font(name='Calibri', size=10), Font(name='Calibri', size=10, bold=True)
    MOE = '#,##0.00'
    ws = wb.active
    ws.title = 'Resumo'
    ws.sheet_view.showGridLines = False
    reg = 'Lucro Real (não cumulativo)' if res['regime'] == 'real' else 'Lucro Presumido (cumulativo)'
    if res['regime'] == 'real' and res['misto']:
        reg += f" · regime misto {_br(res['misto'])}%"
    info = [('Crédito presumido de CBS sobre o estoque de 31/12/2026', None), (f"{res['empresa']} · CNPJ {_cnpj(res['cnpj'])} · {reg}", None),
            (res['base_legal'], None), ('', None),
            ('Estoque total', res['estoque_total']), ('Sem direito ao crédito', res['sem_direito']), ('Para conferir (fora do cálculo)', res['conferir_valor']),
            ('Base do crédito', res['base']), ('Crédito por mês (1/12)', res['credito_mes']), ('Crédito presumido total (12 parcelas)', res['credito_total']),
            ('', None), ('Prazos: inventário em 31/12/2026 · F150 escriturado uma vez entre jan e jun/2027 · 12 parcelas mensais, só contra débito de CBS · guardar por 5 anos.', None),
            (f"Fonte do inventário: {res['fonte']} · {res['speds']} SPED(s) e {res['xmls']} XML(s) · gerado em {res['gerado']}", None)]
    for i, (a, b) in enumerate(info, 1):
        ws.cell(i, 1, a).font = Font(name='Calibri', size=14 if i == 1 else 10, bold=i == 1 or b is not None, color='1F2937' if i == 1 else '374151')
        if b is not None:
            c = ws.cell(i, 2, b)
            c.number_format, c.font = MOE, B
    ws.column_dimensions['A'].width = 52
    ws.column_dimensions['B'].width = 20
    # F150
    w2 = wb.create_sheet('F150')
    cols = ['DESC_EST', 'Descrição', 'VL_TOT_EST', 'EST_IMP', 'VL_BC_EST', 'VL_BC_MEN_EST', 'ALIQ_PIS', 'VL_CRED_PIS', 'ALIQ_COFINS', 'VL_CRED_COFINS', 'Crédito por mês', 'Linha do registro']
    for j, c in enumerate(cols, 1):
        x = w2.cell(1, j, c)
        x.font, x.fill = HF, HDR
    for i, r in enumerate(res['f150'], 2):
        vals = [r['desc_est'], r['descricao'], r['vl_tot'], r['est_imp'], r['base'], r['men'], r['aliq_pis'], r['vl_pis'], r['aliq_cof'], r['vl_cof'], r['cred_mes'], r['linha']]
        for j, v in enumerate(vals, 1):
            c = w2.cell(i, j, v)
            c.font = F
            if j in (3, 4, 5, 6, 8, 10, 11):
                c.number_format = MOE
    for j, wdt in enumerate([10, 48, 15, 15, 15, 15, 10, 14, 12, 15, 15, 90], 1):
        w2.column_dimensions[get_column_letter(j)].width = wdt
    # Itens (memória de cálculo)
    w3 = wb.create_sheet('Memória de cálculo')
    cols = ['Código', 'Descrição', 'NCM', 'Tipo do item', 'Quantidade', 'Unid.', 'Custo (IRPJ)', 'Situação', 'DESC_EST', 'Base do crédito',
            'Crédito total (9,25% ou importação)', 'PIS/COFINS na compra', 'Última compra', 'Fornecedor', 'Motivo']
    for j, c in enumerate(cols, 1):
        x = w3.cell(1, j, c)
        x.font, x.fill = HF, HDR
        x.alignment = Alignment(wrap_text=True, vertical='center')
    SIT = {'ok': 'Gera crédito', 'fora': 'Sem direito', 'conferir': 'Conferir'}
    COR = {'ok': ('E7F6EC', '166534'), 'fora': ('FDE2E2', '991B1B'), 'conferir': ('FEF3C7', '92400E')}
    for i, x in enumerate(res['linhas'], 2):
        cred = round(x['base'] * (x['aliq_pis'] + x['aliq_cof']) / 100, 2) if x['grupo'] == 'ok' else 0
        vals = [x['cod'], x['descr'], x['ncm'], TIPOS.get(x['tipo'], x['tipo']), x['qtd'], x['unid'], x['custo'], SIT[x['grupo']], x['desc_est'],
                x['base'] if x['grupo'] == 'ok' else 0, cred, x['cst_compra'], x['compra'], x['fornecedor'], x['motivo']]
        for j, v in enumerate(vals, 1):
            c = w3.cell(i, j, v)
            c.font = F
            if j in (7, 10, 11):
                c.number_format = MOE
        s = w3.cell(i, 8)
        s.fill = PatternFill('solid', fgColor=COR[x['grupo']][0])
        s.font = Font(name='Calibri', size=10, bold=True, color=COR[x['grupo']][1])
    for j, wdt in enumerate([14, 44, 11, 20, 11, 7, 14, 13, 9, 14, 16, 18, 12, 32, 80], 1):
        w3.column_dimensions[get_column_letter(j)].width = wdt
    w3.freeze_panes = 'A2'
    w3.auto_filter.ref = f'A1:O{max(2, len(res["linhas"]) + 1)}'
    wb.save(caminho)


def main_cli(argv):
    """credito-estoque-cbs --inventario arq --speds a b --xmls ... --regime real|presumido [--misto 30] [--cst 50] [--ajustes json]
       --json saida.json [--html] [--pdfhtml] [--xlsx]"""
    def opt(n):
        return argv[argv.index(n) + 1] if n in argv and argv.index(n) + 1 < len(argv) else None

    def lista(n):
        out = []
        if n in argv:
            k = argv.index(n) + 1
            while k < len(argv) and not argv[k].startswith('--'):
                out.append(argv[k])
                k += 1
        return out
    saida = opt('--json')
    try:
        aj = opt('--ajustes')
        ajustes = json.load(open(aj, encoding='utf-8')) if aj and os.path.exists(aj) else {}
        res = analisar(opt('--inventario'), lista('--speds'), lista('--xmls'), opt('--regime') or 'presumido',
                       _f(opt('--misto') or 0), opt('--cst') or '50', ajustes)
        if opt('--html'):
            open(opt('--html'), 'w', encoding='utf-8').write(gerar_html(res))
        if opt('--pdfhtml'):
            open(opt('--pdfhtml'), 'w', encoding='utf-8').write(gerar_html(res, pdf=True))
        if opt('--xlsx'):
            gerar_xlsx(res, opt('--xlsx'))
        out = {k: v for k, v in res.items() if k != 'linhas'}
    except Exception as ex:  # pragma: no cover
        out = {'erro': str(ex)}
    if saida:
        with open(saida, 'w', encoding='utf-8') as fh:
            json.dump(out, fh, ensure_ascii=False)
    else:
        print(json.dumps(out, ensure_ascii=False)[:3000])
    return 0


if __name__ == '__main__':
    sys.exit(main_cli(sys.argv[1:]))
