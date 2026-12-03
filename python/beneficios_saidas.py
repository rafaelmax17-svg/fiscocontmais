# -*- coding: utf-8 -*-
"""Benefícios de IBS/CBS por produto nas SAÍDAS (NF-e e NFC-e emitidas pela empresa).

Para cada produto vendido: o enquadramento que a LC 214/2025 dá ao NCM (e, em poucos NCM, à descrição) × o que a nota
destacou no grupo IBSCBS (CST, cClassTrib e redução). As regras de enquadramento são as de beneficios_rtc.classifica
(mesmas da Apuração Assistida): art. 125 + Anexo I (Cesta Básica, alíquota zero), art. 148 + Anexo XV (hortícolas, frutas e
ovos, alíquota zero), art. 147 (absorventes, alíquota zero), art. 135 + Anexo VII (alimentos, 60%), art. 136 + Anexo VIII
(higiene e limpeza, 60%), art. 133 (medicamentos, 60%) e art. 138 + Anexo IX (insumos agropecuários, 60%). O Imposto
Seletivo (art. 409 + Anexo XVII) só é sinalizado, para o cadastro: começa em 2027.

Entram só as vendas (CFOP 5.1xx/5.4xx/6.1xx/6.4xx, sem transferências); devolução, remessa, retorno, transferência e
exportação ficam de fora e são contadas. Nenhum XML é alterado.

Situação de cada produto:
  nao_usou    o NCM tem redução/alíquota zero e a nota saiu sem ela (ou com menos)
  sem_direito a nota usou redução maior que a da lei para o NCM (ou redução de um anexo em que o NCM não está)
  operacao    a redução veio da operação/destinatário (ZFM, Área de Livre Comércio, órgão público, cooperativa…) ou a
              operação tem outro tratamento (CST 410, 510, 550, 620…) — não é falha do cadastro do produto
  conferir    a redução depende de algo que o NCM não mostra (ex.: sem açúcar, bebida láctea, destino agropecuário) ou
              a nota usou uma redução que o sistema não confere pelo NCM
  sem_grupo   a nota não tem o grupo IBS/CBS (Simples Nacional: ainda não é obrigatório) — mostra como cadastrar
  correto     a nota está de acordo com o enquadramento
"""
import os
import re
import json
from collections import Counter, defaultdict

import cclasstrib_dados as TAB
import beneficios_rtc as BEN
import apuracao_rtc as AR

TRANSF = {'5151', '5152', '5155', '5156', '5408', '5409', '6151', '6152', '6155', '6156', '6408', '6409'}
SIMPLES = {'1': 'Simples Nacional', '2': 'Simples Nacional (excesso de sublimite)', '4': 'MEI'}
# Anexo XVII (Imposto Seletivo, art. 409) — só os bens que aparecem em NF-e/NFC-e de comércio
IS_PREF = (('2203', '2204', '2205', '2206', '2208'), 'Bebidas alcoólicas'), (('22021000',), 'Bebidas açucaradas'), \
          (('2401', '2402', '2403', '2404'), 'Produtos fumígenos'), (('8703',), 'Veículos')
ORDEM = {'nao_usou': 0, 'sem_direito': 1, 'conferir': 2, 'sem_grupo': 3, 'operacao': 4, 'correto': 5}
ROTULO = {'nao_usou': 'Não usou a redução', 'sem_direito': 'Redução sem direito', 'conferir': 'Conferir',
          'sem_grupo': 'Nota sem IBS/CBS', 'operacao': 'Benefício da operação', 'correto': 'Correto'}
# cClassTrib de CST 200 cuja redução vem da OPERAÇÃO ou do DESTINATÁRIO (ZFM, Áreas de Livre Comércio, órgão público,
# produtor rural não contribuinte, cooperativa, emergência de saúde, PcD/taxista) — vale sobre o enquadramento do produto
OPERACAO = {'200002', '200005', '200006', '200008', '200010', '200011', '200012', '200015', '200020', '200022', '200023',
            '200024', '200043', '200054'}
# regimes específicos de atividade (a empresa inteira usa o cClassTrib do regime, não o do produto)
REGIME_PAL = ('bares', 'hotel', 'turismo', 'profiss', 'imóve', 'transporte')


def _imposto_seletivo(ncm):
    n = re.sub(r'\D', '', ncm or '')
    for pref, nome in IS_PREF:
        if n.startswith(pref):
            return nome
    return ''


def _faixa(red):
    if red is None:
        return 'Sem IBS/CBS na nota'
    return BEN.faixa(red)


def _saiu(red):
    if red is None:
        return 'sem o grupo IBS/CBS'
    r = round(red)
    return 'sem redução' if r == 0 else ('com alíquota zero' if r >= 100 else f'com redução de {r}%')


def _enq(b):
    """Enquadramento correto do produto em texto curto + cClassTrib/CST esperados."""
    if not b:
        return {'red': 0.0, 'faixa': 'Tributação integral', 'nome': 'Sem redução pelo NCM', 'lei': 'LC 214/2025 (regra geral)',
                'cclass': '000001', 'cst': '000', 'cond': '', 'anexo': ''}
    reg = TAB.CCLASS.get(b['cclass'], {})
    return {'red': float(b['red']), 'faixa': 'Alíquota zero' if b['red'] >= 100 else f"Redução de {int(b['red'])}%",
            'nome': b['nome'], 'lei': b['lei'], 'cclass': b['cclass'], 'cst': reg.get('cst', '200'), 'cond': b.get('cond', ''),
            'anexo': b.get('anexo', '')}


def _red_xml(it):
    """Redução que a nota aplicou: pelo cClassTrib (tabela oficial) ou, se o código não existir, pelo pRedAliq da CBS."""
    if not it['grupo']:
        return None
    reg = TAB.CCLASS.get(it['cclass'])
    if reg:
        return float(reg.get('pred_cbs') or 0)
    pr = it['red'].get('cbs') or it['red'].get('ibsuf')
    return float(pr[0]) if pr else 0.0


def _regime(cclass):
    reg = TAB.CCLASS.get(cclass) or {}
    return (reg.get('cst') == '200' and cclass not in BEN.COBERTOS and float(reg.get('pred_cbs') or 0) < 100
            and any(w in reg.get('nome', '').lower() for w in REGIME_PAL))


def situacao_item(it, b, crt):
    """(situacao, texto) de um item de venda."""
    red = _red_xml(it)
    e = _enq(b)
    if red is None:
        if crt in SIMPLES:
            return 'sem_grupo', (f'{SIMPLES[crt]}: o grupo IBS/CBS ainda não é exigido na nota. No cadastro do produto, '
                                 f'use CST {e["cst"]} e cClassTrib {e["cclass"]}.')
        return 'sem_grupo', f'Nota sem o grupo IBS/CBS. O produto deve sair com CST {e["cst"]} e cClassTrib {e["cclass"]}.'
    if (it['cst'] and it['cst'] not in ('000', '200')) or it['cclass'] in OPERACAO:
        reg = TAB.CCLASS.get(it['cclass'], {})
        return 'operacao', (f'Benefício da operação, não do produto: {reg.get("nome", "cClassTrib " + it["cclass"])} '
                            f'({reg.get("artigo", "")}). Vale para esta venda se o destinatário/operação se enquadrar; nas demais '
                            f'vendas o produto segue {e["faixa"].lower()} (cClassTrib {e["cclass"]}).')
    if _regime(it['cclass']):
        reg = TAB.CCLASS.get(it['cclass'], {})
        return 'correto', f'Regime específico da atividade: {reg.get("nome", "")} ({reg.get("artigo", "")}). Vale o regime.'
    if b and red + 0.01 < b['red']:
        if b['certo']:
            return 'nao_usou', (f'A nota saiu {_saiu(red)}; o produto tem {e["faixa"].lower()} '
                                f'({e["lei"]}). Use CST {e["cst"]} e cClassTrib {e["cclass"]}.')
        return 'conferir', (f'{e["faixa"]} só se {e["cond"]} ({e["lei"]}). Se o produto atende, use cClassTrib {e["cclass"]}.')
    if b and red > b['red'] + 0.01:
        return 'sem_direito', (f'A nota saiu {_saiu(red)}, mas o produto tem {e["faixa"].lower()} ({e["lei"]}). '
                               f'Use cClassTrib {e["cclass"]}.')
    if not b and red > 0:
        if it['cclass'] in BEN.COBERTOS:
            reg = TAB.CCLASS.get(it['cclass'], {})
            anx = [a for a in BEN.COBERTOS[it['cclass']] if a]
            onde = ('do Anexo ' + ' / '.join(anx)) if anx else f'do {reg.get("artigo", "artigo")}'
            return 'sem_direito', (f'A nota saiu {_saiu(red)}, a redução {onde} (cClassTrib {it["cclass"]}), mas o NCM '
                                   f'{_ncm(it["ncm"])} não está nessa lista. O produto tem tributação integral: use CST 000 e '
                                   f'cClassTrib 000001.')
        reg = TAB.CCLASS.get(it['cclass'], {})
        return 'conferir', (f'A nota saiu {_saiu(red)} pelo cClassTrib {it["cclass"]} '
                            f'({reg.get("nome", "código fora da tabela oficial")}) — essa redução não se confere pelo NCM.')
    if b and b.get('cond'):
        return 'correto', f'Redução aplicada. Condição da lei: {b["cond"]}.'
    return 'correto', ''


def analisar(caminhos, cnpj=''):
    docs, cancel, lidos, erros = AR.ler_pastas(caminhos)
    cnpj = re.sub(r'\D', '', cnpj or '')
    if not cnpj:
        cont = Counter(d['emit'] for d in docs.values() if d['tpnf'] == '1' and d['emit'])
        cnpj = cont.most_common(1)[0][0] if cont else ''
    nome, crt_emp = '', ''
    ign = Counter()
    meses = Counter()
    notas = set()
    prods = {}
    vendido = 0.0
    for d in sorted(docs.values(), key=lambda x: (x['data'], x['num'])):
        if d['emit'] != cnpj or d['tpnf'] != '1':
            ign['entradas ou notas de outra empresa'] += 1
            continue
        if d['chave'] in cancel:
            ign['canceladas'] += 1
            continue
        if d['fin'] == '4':
            ign['devoluções'] += 1
            continue
        nome = nome or d['emit_nome']
        crt_emp = d['crt'] or crt_emp
        venda = False
        for it in d['itens']:
            cf = re.sub(r'\D', '', it['cfop'] or '')
            if len(cf) != 4 or cf[0] not in '56' or cf[1] not in '14' or cf in TRANSF:
                continue
            venda = True
            b = BEN.classifica(it['ncm'], it['desc'])
            sit, txt = situacao_item(it, b, d['crt'])
            red = _red_xml(it)
            v = round(it['vprod'] - it['vdesc'], 2)
            trib = it['vibsuf'] + it['vibsmun'] + it['vcbs']
            dif = 0.0
            if sit in ('nao_usou', 'sem_direito') and red is not None:
                cheio = trib / (1 - red / 100) if red < 100 else it['vbc'] * 0.01     # 2026: CBS 0,9% + IBS 0,1%
                dif = round(cheio * abs((b['red'] if b else 0) - red) / 100, 2)
            k = ((it['cod'] or '').strip() or (it['desc'] or '').strip().upper(), re.sub(r'\D', '', it['ncm'] or ''))
            p = prods.get(k)
            if not p:
                e = _enq(b)
                p = prods[k] = {'cod': it['cod'], 'desc': it['desc'], 'ncm': k[1], 'enq': e, 'is': _imposto_seletivo(k[1]),
                                'itens': 0, 'notas': set(), 'valor': 0.0, 'ibscbs': 0.0, 'dif': 0.0, 'sits': Counter(),
                                'textos': Counter(), 'nota_cclass': Counter(), 'nota_faixa': Counter(), 'ex': None}
            p['itens'] += 1
            p['notas'].add(d['chave'])
            p['valor'] += v
            p['ibscbs'] += trib
            p['dif'] += dif
            p['sits'][sit] += 1
            if txt:
                p['textos'][(sit, txt)] += 1
            p['nota_cclass'][f"{it['cst'] or '—'} / {it['cclass'] or '—'}" if it['grupo'] else 'sem grupo IBS/CBS'] += 1
            p['nota_faixa'][_faixa(red)] += 1
            if sit != 'correto' and (p['ex'] is None or ORDEM[sit] < ORDEM[p['ex']['sit']]):
                p['ex'] = {'sit': sit, 'num': d['num'], 'mod': d['mod'], 'data': d['data'], 'chave': d['chave'], 'item': it['n']}
            vendido += v
        if venda:
            notas.add(d['chave'])
            meses[d['data'][:7]] += 1
        else:
            ign['notas sem item de venda (remessa, transferência, retorno, exportação)'] += 1

    lista = []
    for p in prods.values():
        sit = min(p['sits'], key=lambda s: ORDEM[s])
        txts = [t for (s, t), _ in p['textos'].most_common() if s == sit] or [t for (s, t), _ in p['textos'].most_common()]
        lista.append({'cod': p['cod'], 'desc': p['desc'], 'ncm': p['ncm'], 'enq': p['enq'], 'is': p['is'],
                      'itens': p['itens'], 'notas': len(p['notas']), 'valor': round(p['valor'], 2),
                      'ibscbs': round(p['ibscbs'], 2), 'dif': round(p['dif'], 2), 'sit': sit,
                      'sits': dict(p['sits']), 'texto': txts[0] if txts else '',
                      'na_nota': ', '.join(k for k, _ in p['nota_faixa'].most_common()),
                      'na_nota_cod': ', '.join(k for k, _ in p['nota_cclass'].most_common(3)),
                      'ex': p['ex']})
    lista.sort(key=lambda x: (ORDEM[x['sit']], -x['valor']))

    por_faixa = defaultdict(lambda: {'produtos': 0, 'valor': 0.0})
    for p in lista:
        f = 'A conferir' if p['sit'] == 'conferir' and p['enq']['cond'] else p['enq']['faixa']
        por_faixa[f]['produtos'] += 1
        por_faixa[f]['valor'] += p['valor']
    cont = Counter(p['sit'] for p in lista)
    mes_ref = meses.most_common(1)[0][0] if meses else ''
    return {
        'cnpj': cnpj, 'empresa': nome, 'crt': crt_emp, 'regime': SIMPLES.get(crt_emp, 'Regime normal' if crt_emp else ''),
        'xmls_lidos': lidos, 'erros': erros, 'notas': len(notas), 'meses': sorted(meses), 'mes_ref': mes_ref,
        'ignorados': dict(ign), 'vendido': round(vendido, 2),
        'kpi': {'produtos': len(lista), 'com_beneficio': sum(1 for p in lista if p['enq']['red'] > 0),
                'nao_usou': cont['nao_usou'], 'sem_direito': cont['sem_direito'], 'conferir': cont['conferir'],
                'sem_grupo': cont['sem_grupo'], 'operacao': cont['operacao'], 'correto': cont['correto'],
                'valor_nao_usou': round(sum(p['valor'] for p in lista if p['sit'] == 'nao_usou'), 2),
                'valor_sem_direito': round(sum(p['valor'] for p in lista if p['sit'] == 'sem_direito'), 2),
                'dif_a_mais': round(sum(p['dif'] for p in lista if p['sit'] == 'nao_usou'), 2),
                'dif_a_menos': round(sum(p['dif'] for p in lista if p['sit'] == 'sem_direito'), 2),
                'is': sum(1 for p in lista if p['is'])},
        'por_faixa': [{'faixa': k, 'produtos': v['produtos'], 'valor': round(v['valor'], 2)}
                      for k, v in sorted(por_faixa.items(), key=lambda kv: -kv[1]['valor'])],
        'produtos': lista,
        'tabela': {'versao': TAB.VERSAO},
    }


# ------------------------------------------------------------------------------------------------------------ Excel
def gerar_xlsx(res, destino):
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
    from openpyxl.utils import get_column_letter
    wb = Workbook()
    ws = wb.active
    ws.title = 'Produtos'
    cab = ['Situação', 'Código', 'Produto', 'NCM', 'Enquadramento correto', 'Fundamento', 'Condição', 'CST correto',
           'cClassTrib correto', 'Na nota', 'CST / cClassTrib na nota', 'Itens', 'Notas', 'Valor vendido', 'IBS + CBS na nota',
           'Diferença na nota (2026)', 'Imposto Seletivo (2027)', 'O que fazer']
    ws.append([f"Benefícios de IBS/CBS por produto — {res['empresa']} — CNPJ {_cnpj(res['cnpj'])}"])
    ws.append([f"Período das notas: {', '.join(_mes(m) for m in res['meses'])} · {res['notas']} notas de venda · "
               f"tabela cClassTrib {res['tabela']['versao']}"])
    ws.append([])
    ws.append(cab)
    cores = {'nao_usou': ('FDECEA', 'B42318'), 'sem_direito': ('FFF1E6', 'C2410C'), 'conferir': ('EEF2FF', '3D55C4'),
             'sem_grupo': ('F3F4F6', '4B5563'), 'operacao': ('F3E8FF', '6D28D9'), 'correto': ('E3F7EF', '0A7A54')}
    for p in res['produtos']:
        e = p['enq']
        ws.append([ROTULO[p['sit']], p['cod'], p['desc'], _ncm(p['ncm']), f"{e['faixa']} — {e['nome']}", e['lei'], e['cond'],
                   e['cst'], e['cclass'], p['na_nota'], p['na_nota_cod'], p['itens'], p['notas'], p['valor'], p['ibscbs'],
                   p['dif'], p['is'], p['texto']])
        f, c = cores[p['sit']]
        cel = ws.cell(row=ws.max_row, column=1)
        cel.fill = PatternFill('solid', fgColor=f)
        cel.font = Font(bold=True, color=c)
    ws['A1'].font = Font(bold=True, size=13)
    ws['A2'].font = Font(color='6B7280', size=10)
    linha = Border(bottom=Side(style='thin', color='E5E7EB'))
    for i, _ in enumerate(cab, 1):
        c = ws.cell(row=4, column=i)
        c.font = Font(bold=True, color='374151', size=10)
        c.fill = PatternFill('solid', fgColor='EEF1F8')
        c.alignment = Alignment(wrap_text=True, vertical='center')
        c.border = linha
    larg = [20, 14, 40, 13, 46, 30, 30, 11, 13, 22, 22, 8, 8, 15, 15, 15, 18, 70]
    for i, w in enumerate(larg, 1):
        ws.column_dimensions[get_column_letter(i)].width = w
    for r in range(5, ws.max_row + 1):
        for col in (14, 15, 16):
            ws.cell(row=r, column=col).number_format = '#,##0.00'
        ws.cell(row=r, column=18).alignment = Alignment(wrap_text=True, vertical='top')
    ws.freeze_panes = 'A5'
    ws.auto_filter.ref = f'A4:{get_column_letter(len(cab))}{ws.max_row}'
    wb.save(destino)


# ------------------------------------------------------------------------------------- orientação para o cliente (HTML)
def _cnpj(c):
    c = re.sub(r'\D', '', c or '')
    return f'{c[:2]}.{c[2:5]}.{c[5:8]}/{c[8:12]}-{c[12:]}' if len(c) == 14 else c


def _ncm(n):
    n = re.sub(r'\D', '', n or '')
    return f'{n[:4]}.{n[4:6]}.{n[6:]}' if len(n) == 8 else n


def _mes(m):
    nomes = ['janeiro', 'fevereiro', 'março', 'abril', 'maio', 'junho', 'julho', 'agosto', 'setembro', 'outubro',
             'novembro', 'dezembro']
    try:
        return f'{nomes[int(m[5:7]) - 1]}/{m[:4]}'
    except Exception:
        return m


def _h(s):
    return (str(s or '').replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;').replace('"', '&quot;'))


def _rs(v):
    return 'R$ ' + f'{v:,.2f}'.replace(',', 'X').replace('.', ',').replace('X', '.')


def gerar_orientacao(res):
    try:
        from fiscal_core import _logo_uri
        logo = _logo_uri()
    except Exception:
        logo = ''
    ajustar = [p for p in res['produtos'] if p['sit'] in ('nao_usou', 'sem_direito', 'sem_grupo')]
    conferir = [p for p in res['produtos'] if p['sit'] == 'conferir']
    k = res['kpi']

    def linhas(ps, com_nota=True):
        out = []
        for p in ps:
            e = p['enq']
            out.append(f"""<tr><td><b>{_h(p['desc'])}</b><br><small>Código {_h(p['cod'])} · NCM {_ncm(p['ncm'])}</small></td>
<td>{_h(p['na_nota']) if com_nota else ''}</td>
<td><b>{_h(e['faixa'])}</b><br><small>{_h(e['nome'])}</small></td>
<td class="c"><b>{_h(e['cst'])}</b></td><td class="c"><b>{_h(e['cclass'])}</b></td>
<td><small>{_h(e['lei'])}{(' · ' + _h(e['cond'])) if e['cond'] else ''}</small></td></tr>""")
        return ''.join(out)

    cab = ('<tr><th>Produto</th><th>Como saiu na nota</th><th>Enquadramento correto</th><th>CST</th><th>cClassTrib</th>'
           '<th>Fundamento</th></tr>')
    periodo = ', '.join(_mes(m) for m in res['meses'])
    simples = res['crt'] in SIMPLES
    return f"""<!doctype html><html lang="pt-BR"><head><meta charset="utf-8"><title>IBS e CBS por produto — {_h(res['empresa'])}</title>
<style>
*{{box-sizing:border-box}}body{{margin:0;font-family:"Segoe UI",Arial,sans-serif;color:#1f2a5a;background:#f4f6fb}}
.pg{{max-width:1100px;margin:0 auto;padding:28px 30px}}.hd{{display:flex;align-items:center;gap:18px;border-bottom:3px solid #6d28d9;padding-bottom:14px}}
.hd img{{height:54px}}.hd h1{{margin:0;font-size:22px}}.hd .s{{color:#6b7280;font-size:13px}}
.k{{display:grid;grid-template-columns:repeat(4,1fr);gap:12px;margin:18px 0}}.kc{{background:#fff;border-radius:14px;padding:14px 16px;box-shadow:0 6px 18px #1f2a5a10}}
.kc .n{{font-size:26px;font-weight:800}}.kc .l{{font-size:12px;color:#6b7280}}
.card{{background:#fff;border-radius:14px;padding:16px 18px;box-shadow:0 6px 18px #1f2a5a10;margin-bottom:16px}}
h2{{font-size:16px;margin:0 0 6px}}p{{font-size:13px;line-height:1.6;margin:6px 0}}
table{{width:100%;border-collapse:collapse;font-size:12.5px;margin-top:8px}}th{{text-align:left;font-size:10.5px;text-transform:uppercase;letter-spacing:.04em;color:#6b7280;background:#f3f4f8;padding:8px}}
td{{padding:8px;border-top:1px solid #eef0f5;vertical-align:top}}td.c{{text-align:center}}small{{color:#6b7280}}
.ft{{font-size:11.5px;color:#6b7280;margin-top:18px;line-height:1.6}}
@media print{{body{{background:#fff}}.kc,.card{{box-shadow:none;border:1px solid #e5e7eb}}}}
</style></head><body><div class="pg">
<div class="hd">{f'<img src="{logo}" alt="">' if logo else ''}<div><h1>Classificação do IBS e da CBS dos seus produtos</h1>
<div class="s">{_h(res['empresa'])} · CNPJ {_cnpj(res['cnpj'])} · notas de venda de {_h(periodo)}</div></div></div>
<div class="k">
<div class="kc"><div class="n">{k['produtos']}</div><div class="l">produtos vendidos no período</div></div>
<div class="kc"><div class="n" style="color:#0a8a5f">{k['com_beneficio']}</div><div class="l">têm redução ou alíquota zero pela LC 214/2025</div></div>
<div class="kc"><div class="n" style="color:#b42318">{len(ajustar)}</div><div class="l">precisam de ajuste no cadastro</div></div>
<div class="kc"><div class="n" style="color:#3d55c4">{len(conferir)}</div><div class="l">dependem de confirmação</div></div>
</div>
<div class="card"><h2>O que fazer</h2>
<p>A Reforma Tributária (Lei Complementar 214/2025) dá alíquota zero ou redução de 60% do IBS e da CBS a vários produtos,
conforme a classificação fiscal (NCM). Cada produto precisa estar cadastrado no sistema emissor de notas com o <b>CST</b> e o
<b>cClassTrib</b> corretos. Abaixo estão os produtos vendidos no período cujo cadastro precisa ser ajustado.</p>
{'<p>A empresa é optante pelo Simples Nacional: o grupo do IBS e da CBS na nota ainda não é exigido, mas o cadastro dos produtos já pode ser preparado com estes códigos.</p>' if simples else ''}
<p>Em 2026 o IBS e a CBS estão em fase de teste (CBS de 0,9% e IBS de 0,1%), sem recolhimento para quem cumpre as obrigações acessórias (LC 214/2025, art. 348, § 1º).
A cobrança efetiva da CBS começa em 2027 — com o cadastro correto agora, as notas já sairão certas.</p></div>
{f'<div class="card"><h2>Produtos para ajustar no cadastro ({len(ajustar)})</h2><table>{cab}{linhas(ajustar)}</table></div>' if ajustar else '<div class="card"><h2>Nenhum produto precisa de ajuste</h2><p>Os produtos vendidos no período saíram com o enquadramento correto.</p></div>'}
{f'<div class="card"><h2>Produtos que dependem de confirmação ({len(conferir)})</h2><p>A redução vale só se o produto atender à condição indicada. Confirme e, se atender, cadastre com estes códigos.</p><table>{cab}{linhas(conferir)}</table></div>' if conferir else ''}
<div class="ft">Enquadramento pelo NCM e pela descrição dos produtos das notas emitidas, conforme a Lei Complementar 214/2025
(arts. 125, 133, 135, 136, 138, 147 e 148 e Anexos I, VII, VIII, IX e XV) e a tabela oficial de cClassTrib {_h(res['tabela']['versao'])}.
Produtos sujeitos ao Imposto Seletivo (art. 409 e Anexo XVII) a partir de 2027: {k['is']}.</div>
</div></body></html>"""


def main_cli(argv):
    def opt(n):
        return argv[argv.index(n) + 1] if n in argv and argv.index(n) + 1 < len(argv) else None

    def lista(n):
        if n not in argv:
            return []
        out = []
        for a in argv[argv.index(n) + 1:]:
            if a.startswith('--'):
                break
            out.append(a)
        return out
    xmls, js = lista('--xmls'), opt('--json')
    if not xmls or not js:
        print('uso: beneficios-saidas --xmls a.zip [pasta ...] --json saida.json [--cnpj N] [--xlsx a.xlsx] [--orientacao a.html]')
        return 1
    try:
        res = analisar(xmls, cnpj=opt('--cnpj') or '')
        if not res['notas']:
            res = {'erro': 'Nenhuma nota de venda (NF-e ou NFC-e emitida pela empresa) foi encontrada nos arquivos escolhidos.'}
        else:
            if opt('--xlsx'):
                gerar_xlsx(res, opt('--xlsx'))
            if opt('--orientacao'):
                tmp = opt('--orientacao') + '.parcial'
                with open(tmp, 'w', encoding='utf-8') as fh:
                    fh.write(gerar_orientacao(res))
                os.replace(tmp, opt('--orientacao'))
    except Exception as e:  # pragma: no cover
        import traceback
        traceback.print_exc()
        res = {'erro': f'Falha ao processar: {e}'}
    tmp = js + '.parcial'
    with open(tmp, 'w', encoding='utf-8') as fh:
        json.dump(res, fh, ensure_ascii=False)
    os.replace(tmp, js)
    return 0
