# -*- coding: utf-8 -*-
"""Auditoria Tributária do SPED — planilha para o cliente (modelo aprovado em 29/12/2026) e painel da tela."""
import html as _h
import json
import math

NAVY, TEAL, INK, MUT, LINE, SOFT = '12233F', '0F766E', '1F2937', '64748B', 'D9E0E8', 'F3F6FA'
RED, RBG, GRN, GBG, AMB, ABG = 'B42318', 'FDECEA', '166534', 'E7F6EC', '92580A', 'FFF4DC'
CORES = {'Produto trocado': (RBG, RED), 'NCM e ICMS': (ABG, AMB), 'ICMS': ('E6EEFB', '1D4ED8'), 'NCM': ('EDEBFA', '5B21B6')}
ORDEM = {'Produto trocado': 0, 'NCM e ICMS': 1, 'ICMS': 2, 'NCM': 3}


def _cod(c):
    return int(c) if c.isdigit() and len(c) < 12 and str(int(c)) == c else c


def _cli(emp):
    c = emp['cnpj']
    cn = f'{c[:2]}.{c[2:5]}.{c[5:8]}/{c[8:12]}-{c[12:]}' if len(c) == 14 else c
    meses = ['', 'Janeiro', 'Fevereiro', 'Março', 'Abril', 'Maio', 'Junho', 'Julho', 'Agosto', 'Setembro', 'Outubro', 'Novembro', 'Dezembro']
    m = emp['dt_ini'][2:4]
    fan = (emp.get('fantasia') or '').strip().title()
    nome = emp['nome'] + (f' ({fan})' if fan and fan.upper() != emp['nome'].upper() else '')
    return f"{nome}  ·  CNPJ {cn}  ·  {meses[int(m)] if m.isdigit() else m}/{emp['dt_ini'][4:]}"


def _ex(ls, n=4):
    vis, out = set(), []
    for l in sorted(ls, key=lambda x: -x['vl']):
        p = l['desc'].split()
        k = p[0] if p else ''
        if k and k not in vis:
            vis.add(k)
            out.append(' '.join(p[:3]).lower())
        if len(out) == n:
            break
    return ', '.join(out)


def _pontos(res):
    """[(chave, quantidade, título, explicação, aba)] — só os que existem no arquivo."""
    import auditoria_tributaria as A
    ls = res['linhas']
    tr = [l for l in ls if l['trocado']]
    imp = [l for l in ls if l['ok'] is False and l['cat'] == 'Tributado']
    ise = [l for l in ls if l['ok'] is False and l['cat'] == 'Isento']
    uso = [l for l in ls if l['ok'] is False and l['cat'] == 'Uso e consumo']
    out = sum(l['ok'] is False for l in ls) - len(imp) - len(ise) - len(uso)
    zer = sum(v['vl'] for v in res['vendas'] if v['cst'] == '000' and v['aliq'] == 0)
    p = [('antiga', sum(l['cad'] in (17.0, 17.5) for l in ls), 'Produtos com alíquota antiga no cadastro',
          'O cadastro ainda usa 17% ou 17,5%. Desde 12/01/2024 a alíquota geral de Rondônia é 19,5%.', 'Todos os produtos'),
         ('trocado', len(tr), 'Produtos com dados de outro produto', f'O NCM é de outro tipo de mercadoria. Parecem itens da nota lançados no código errado. Exemplos: {_ex(tr)}.', 'Ajustes'),
         ('semncm', sum(not l['ncm'].strip('0') for l in ls), 'Produtos sem NCM', 'Estão sem código ou com 00000000.', 'Ajustes'),
         ('imposto', len(imp), 'Produtos que devem ser vendidos com imposto', f'Entraram como isentos, não tributados, ST ou com outra alíquota. Exemplos: {_ex(imp)}.', 'Ajustes'),
         ('isento', len(ise), 'Produtos que devem ser isentos', f'Entraram com outro CST. Exemplos: {_ex(ise)}.', 'Ajustes'),
         ('uso', len(uso), 'Uso e consumo com crédito de ICMS', 'Compra para uso da empresa não dá crédito.', 'Ajustes'),
         ('outros', out, 'Outros ajustes de ICMS', 'ST, base reduzida e demais tratamentos.', 'Ajustes'),
         ('cest', sum(bool(l['cestn']) and l['cest'] != l['cestn'] for l in ls), 'Produtos de ST com CEST errado ou vazio', 'O CEST correto está na coluna H.', 'Todos os produtos'),
         ('zerada', zer, 'Vendidos com alíquota zerada (R$)', 'Produtos tributados (CST 000) saíram sem ICMS.', 'Vendas')]
    return [x for x in p if x[1]]


def _grava_valores(caminho, valores):
    """Guarda o resultado de cada fórmula dentro do arquivo. Sem isso, a planilha recebida por e-mail abre no Modo de Exibição
    Protegido do Excel (que não calcula) com os totais em branco. valores = {nome da aba: {célula: valor}}"""
    import os
    import re
    import zipfile
    tmp = caminho + '.tmp'
    with zipfile.ZipFile(caminho) as z:
        abas = re.findall(r'<sheet [^>]*?name="([^"]+)"', z.read('xl/workbook.xml').decode('utf-8'))
        por_arq = {f'xl/worksheets/sheet{i}.xml': valores.get(_h.unescape(n), {}) for i, n in enumerate(abas, 1)}
        with zipfile.ZipFile(tmp, 'w', zipfile.ZIP_DEFLATED) as s:
            for it in z.infolist():
                b = z.read(it.filename)
                vs = por_arq.get(it.filename)
                if vs:
                    def troca(m):
                        v = vs.get(m.group(1))
                        if v is None:
                            return m.group(0)
                        at = re.sub(r' t="[^"]*"', '', m.group(2)) + (' t="str"' if isinstance(v, str) else '')
                        return f'<c r="{m.group(1)}"{at}><f>{m.group(3)}</f><v>{_h.escape(v) if isinstance(v, str) else repr(v)}</v></c>'
                    b = re.sub(r'<c r="([A-Z]+[0-9]+)"([^>]*)><f>(.*?)</f><v\s*(?:/>|></v>)</c>', troca, b.decode('utf-8')).encode('utf-8')
                s.writestr(it, b)
    os.replace(tmp, caminho)


def gerar_xlsx(res, caminho):
    import auditoria_tributaria as A
    import st_ro_dados
    from openpyxl import Workbook
    from openpyxl.chart import BarChart, Reference
    from openpyxl.chart.label import DataLabelList
    from openpyxl.formatting.rule import FormulaRule
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter as L

    emp, ls = res['emp'], res['linhas']
    cli = _cli(emp)

    def fill(c):
        return PatternFill('solid', fgColor=c)

    def ft(sz=10, b=False, c=INK):
        return Font(name='Arial', size=sz, bold=b, color=c)

    def al(h='left', w=True, v='center', ind=0):
        return Alignment(horizontal=h, vertical=v, wrap_text=w, indent=ind)
    bd = Border(bottom=Side('thin', color=LINE))

    def txt(s):                        # descrição do SPED começando com "=" nunca pode virar fórmula na planilha
        return ' ' + s if s[:1] == '=' else s

    def head(ws, t, sub, cols):
        ws.sheet_view.showGridLines = False
        for r, h in ((1, 30), (2, 20), (3, 8)):
            ws.row_dimensions[r].height = h
        for r in (1, 2):
            for c in range(1, cols + 1):
                ws.cell(r, c).fill = fill(NAVY)
        ws.cell(1, 1, t).font = ft(16, True, 'FFFFFF')
        ws.cell(2, 1, sub).font = ft(10, False, 'C7D3E3')
        for r in (1, 2):
            ws.cell(r, 1).alignment = al(w=False, ind=1)

    def setup(ws, land=True, rows=None):
        ws.page_setup.orientation = 'landscape' if land else 'portrait'
        ws.page_setup.paperSize = 9
        ws.page_setup.fitToWidth, ws.page_setup.fitToHeight = 1, 0
        ws.sheet_properties.pageSetUpPr.fitToPage = True
        ws.page_margins.left = ws.page_margins.right = .4
        ws.page_margins.top, ws.page_margins.bottom, ws.page_margins.footer = .5, .8, .35
        ws.oddFooter.left.text = 'Liddera | Inteligência em Negócios'
        ws.oddFooter.right.text = 'Página &P de &N'
        if rows:
            ws.print_title_rows = rows

    def hdr(ws, nomes, larg):
        for i, (n, w) in enumerate(zip(nomes, larg), 1):
            c = ws.cell(4, i, n)
            c.fill, c.font = fill(TEAL), ft(10, True, 'FFFFFF')
            c.alignment = al('center' if i > 3 else 'left')
            ws.column_dimensions[L(i)].width = w
        ws.row_dimensions[4].height = 34

    def alt(vs):
        return max(20, 13.5 * max(math.ceil(len(str(t)) / w) if t else 1 for t, w in vs) + 7)

    guarda = {'Resumo': {}, 'Todos os produtos': {}, 'Vendas': {}}
    wb = Workbook()
    S = wb.active
    S.title = 'Resumo'
    J, T, V, C, G = (wb.create_sheet(x) for x in ('Ajustes', 'Todos os produtos', 'Vendas', 'A confirmar', 'Regras de RO'))

    # ------------------------------------------------ Todos os produtos
    H = ['Código', 'Código de barras', 'Produto', 'NCM atual', 'NCM correto', 'Situação NCM', 'CEST atual', 'CEST correto (só ST)', 'ICMS atual (na entrada)',
         'ICMS correto (na venda)', 'Situação ICMS', 'Alíquota no cadastro', 'Alíquota correta', 'Alíquota do cadastro', 'Base legal do ICMS', 'Comprado no mês (R$)']
    W = [9, 17, 44, 12, 12, 12, 11, 12, 25, 27, 12, 11, 10, 13, 46, 13]
    head(T, 'Todos os produtos auditados', cli, len(H))
    hdr(T, H, W)
    for i, l in enumerate(sorted(ls, key=lambda x: x['desc']), 5):
        novo = A.fmt_ncm(l['novo']) if l['novo'] and not (not l['ncmok'] and l['novo'] == l['ncm']) else 'A definir'
        val = [_cod(l['cod']), l['ean'], txt(l['desc']), A.fmt_ncm(l['ncm']), novo, f'=IF(D{i}=E{i},"Correto","Ajustar")', A.fmt_cest(l['cest']), A.fmt_cest(l['cestn']),
               l['atual'], l['regra'], 'Ajustar' if l['ok'] is False else 'Correto' if l['ok'] else '—', l['cad'] / 100 if l['cad'] else '—', l['aliq'] / 100 if l['aliq'] else '—',
               l['cok'], l['base'], l['vl']]
        for j, v in enumerate(val, 1):
            c = T.cell(i, j, v)
            c.font, c.border = ft(9), bd
            c.alignment = al('right' if j == 16 else 'left' if j in (2, 3, 9, 10, 15) else 'center')
        guarda['Todos os produtos'][f'F{i}'] = 'Correto' if val[3] == val[4] else 'Ajustar'
        T.cell(i, 2).number_format = '@'
        T.cell(i, 12).number_format = T.cell(i, 13).number_format = '0.0%'
        T.cell(i, 16).number_format = '#,##0.00'
        T.row_dimensions[i].height = alt([(l['desc'], 44), (l['atual'], 25), (l['regra'], 27), (l['base'], 46)]) - 3
    ult = 4 + len(ls)
    T.auto_filter.ref = f'A4:{L(len(H))}{ult}'
    T.freeze_panes = 'D5'
    for col in 'FKN':
        rg = f'{col}5:{col}{ult}'
        T.conditional_formatting.add(rg, FormulaRule(formula=[f'OR({col}5="Ajustar",{col}5="Corrigir")'], fill=fill(RBG), font=Font(color=RED, bold=True)))
        T.conditional_formatting.add(rg, FormulaRule(formula=[f'OR({col}5="Correto",{col}5="Correta")'], fill=fill(GBG), font=Font(color=GRN)))
    setup(T, rows='4:4')

    # ------------------------------------------------ Ajustes
    H = ['Nº', 'Código', 'Produto', 'Tipo de ajuste', 'NCM atual', 'NCM correto', 'ICMS atual (na entrada)', 'ICMS correto (na venda)', 'O que corrigir', 'Base legal do ICMS',
         'Comprado no mês (R$)']
    W = [5, 9, 38, 16, 12, 12, 22, 25, 58, 42, 13]
    aj = sorted((l for l in ls if A.tipo_ajuste(l)), key=lambda l: (ORDEM[A.tipo_ajuste(l)], -l['vl']))
    tem_troca = any(l['trocado'] for l in aj)
    head(J, 'O que precisa ser ajustado', 'Produtos com NCM ou ICMS diferente do correto.' + (' Comece pelos "Produto trocado".' if tem_troca else ''), len(H))
    hdr(J, H, W)
    for i, l in enumerate(aj, 5):
        t, tx = A.tipo_ajuste(l), A.texto_ajuste(l)
        novo = A.fmt_ncm(l['novo']) if l['novo'] and not (not l['ncmok'] and l['novo'] == l['ncm']) else 'A definir'
        for j, v in enumerate([i - 4, _cod(l['cod']), txt(l['desc']), t, A.fmt_ncm(l['ncm']), novo, l['atual'], l['regra'], tx, l['base'], l['vl']], 1):
            c = J.cell(i, j, v)
            c.font, c.border = ft(9), bd
            c.alignment = al('right' if j == 11 else 'left' if j in (3, 7, 8, 9, 10) else 'center')
        J.cell(i, 4).fill, J.cell(i, 4).font = fill(CORES[t][0]), ft(9, True, CORES[t][1])
        if not l['ncmok']:
            J.cell(i, 5).font, J.cell(i, 6).font = ft(9, False, RED), ft(9, True, GRN)
        if l['ok'] is False:
            J.cell(i, 7).font, J.cell(i, 8).font = ft(9, False, RED), ft(9, True, GRN)
        J.cell(i, 11).number_format = '#,##0.00'
        J.row_dimensions[i].height = alt([(l['desc'], 38), (l['atual'], 22), (l['regra'], 25), (tx, 58), (l['base'], 42)])
    if not aj:
        J.cell(5, 3, 'Nenhum ajuste necessário.').font = ft(10)
    ja = max(5, 4 + len(aj))
    J.auto_filter.ref = f'A4:K{ja}'
    J.freeze_panes = 'D5'
    setup(J, rows='4:4')

    # ------------------------------------------------ Vendas
    H = ['Nota', 'CST', 'CFOP', 'Alíquota usada', 'Lançamentos', 'Vendido (R$)', 'ICMS destacado (R$)', 'Situação', 'Alíquota de referência', 'ICMS esperado (R$)',
         'Diferença estimada (R$)', 'O que conferir']
    W = [8, 8, 8, 11, 13, 15, 15, 12, 13, 15, 15, 70]
    head(V, 'Vendas do mês', 'O SPED traz a venda somada por alíquota, sem o produto. Por isso esta aba aponta valores, não itens.', len(H))
    hdr(V, H, W)
    for i, v in enumerate(res['vendas'], 5):
        rf = v['ref']
        for j, x in enumerate([v['mod'], v['cst'], int(v['cfop']), v['aliq'] / 100, v['n'], v['vl'], v['icms'], v['sit'], rf / 100 if rf else '—',
                               f'=ROUND(F{i}*I{i},2)' if rf else '—', f'=ROUND(J{i}-G{i},2)' if rf else '—', v['txt']], 1):
            c = V.cell(i, j, x)
            c.font, c.border = ft(9.5), bd
            c.alignment = al('right' if j in (6, 7, 10, 11) else 'left' if j == 12 else 'center')
        if rf:
            esp = round(v['vl'] * rf / 100 + 1e-9, 2)
            guarda['Vendas'].update({f'J{i}': esp, f'K{i}': round(esp - v['icms'], 2)})
        for j in (6, 7, 10, 11):
            V.cell(i, j).number_format = '#,##0.00'
        V.cell(i, 4).number_format = V.cell(i, 9).number_format = '0.0%'
        V.cell(i, 5).number_format = '#,##0'
        if rf:
            V.cell(i, 9).font = ft(9.5, False, '0000FF')
        ruim = v['sit'] != 'Correto'
        V.cell(i, 8).fill, V.cell(i, 8).font = fill(RBG if ruim else GBG), ft(9.5, True, RED if ruim else GRN)
        V.row_dimensions[i].height = alt([(v['txt'], 70)]) + 2
    vu = 4 + len(res['vendas'])
    if res['vendas']:
        for j, x in enumerate(['Total', '', '', ''] + [f'=SUM({c}5:{c}{vu})' for c in 'EFG'] + ['', ''] + [f'=SUM({c}5:{c}{vu})' for c in 'JK'] + [''], 1):
            c = V.cell(vu + 1, j, x)
            c.font, c.fill = ft(10, True), fill(SOFT)
            c.alignment = al('right' if j > 5 else 'center')
            c.number_format = '#,##0.00' if j > 5 else '#,##0'
        V.row_dimensions[vu + 1].height = 22
        gv = guarda['Vendas']
        gv.update({f'E{vu + 1}': sum(v['n'] for v in res['vendas']), f'F{vu + 1}': round(sum(v['vl'] for v in res['vendas']), 2), f'G{vu + 1}': round(sum(v['icms'] for v in res['vendas']), 2),
                   **{f'{c}{vu + 1}': round(sum(x for k, x in list(gv.items()) if k[0] == c), 2) for c in 'JK'}})
    else:
        V.cell(5, 12, 'Não há notas de venda no arquivo.').font = ft(10)
    notas = ['A diferença é uma estimativa. Ela usa a alíquota de referência em azul, que pode ser alterada. O valor exato depende de identificar os produtos vendidos.']
    if res['e111']:
        vv = f"{res['e111']:,.2f}".replace(',', 'X').replace('.', ',').replace('X', '.')
        notas.append(f'A apuração do mês já tem débito de R$ {vv} lançado como ajuste (E111, código RO010011). Ele não foi descontado aqui.')
    for k, t in enumerate(notas, max(vu, 5) + 3):
        V.merge_cells(start_row=k, start_column=1, end_row=k, end_column=12)
        V.cell(k, 1, t).font = ft(9.5, False, MUT)
        V.cell(k, 1).alignment = al()
        V.row_dimensions[k].height = 18
    V.freeze_panes = 'A5'
    setup(V, rows='4:4')

    # ------------------------------------------------ A confirmar
    cf = sorted((l for l in ls if l['obs']), key=lambda l: (l['obs'][:20], l['desc']))
    head(C, 'Pontos a confirmar no rótulo ou com o fornecedor', 'A descrição do cadastro não basta para fechar estes itens.', 4)
    hdr(C, ['Código', 'Produto', 'NCM atual', 'O que confirmar'], [10, 48, 14, 95])
    C.cell(4, 4).alignment = al()
    for i, l in enumerate(cf, 5):
        for j, v in enumerate([_cod(l['cod']), txt(l['desc']), A.fmt_ncm(l['ncm']), l['obs']], 1):
            c = C.cell(i, j, v)
            c.font, c.border = ft(9.5), bd
            c.alignment = al('center' if j in (1, 3) else 'left')
        C.row_dimensions[i].height = alt([(l['obs'], 95)]) + 2
    if not cf:
        C.cell(5, 2, 'Nenhum ponto a confirmar.').font = ft(10)
    C.freeze_panes = 'A5'
    setup(C)

    # ------------------------------------------------ Regras de RO
    head(G, 'Como o ICMS funciona em Rondônia', 'Regras usadas nesta auditoria. Itens revogados foram desconsiderados.', 4)
    hdr(G, ['Tratamento', 'CST / CFOP na venda', 'Quais produtos', 'Onde está na lei'], [24, 22, 78, 58])
    G.cell(4, 4).alignment = al()
    vinho = ' (vinho saiu da ST em 01/09/2026)' if emp['dt_ini'][4:] + emp['dt_ini'][2:4] >= '202609' else ', inclusive vinho'
    regras = [
        ('Isento', '040 / 5102', 'Frutas, verduras e legumes frescos (exceto alho, maçã, pera, castanha e nozes)', 'RICMS/RO, Anexo I, Parte 2, item 15, e Tab. 1 da Parte 4'),
        ('Isento', '040 / 5102', 'Peixe criado em cativeiro: tambaqui, pintado, pirarucu e outros listados', 'RICMS/RO, Anexo I, Parte 3, item 45 (até 31/07/2027)'),
        ('Isento', '040 / 5102', 'Polpa de açaí, cupuaçu e acerola. As demais polpas são tributadas', 'RICMS/RO, Anexo I, Parte 2, itens 26 e 59'),
        ('Tributado 12%', '000 / 5102', 'Feijão, farinha de mandioca, sal de cozinha, açúcar cristal, fubá, ovos, alho, maçã, pera e castanha in natura', 'RICMS/RO, art. 12, I, "b"'),
        ('Tributado 19,5%', '000 / 5102', 'Regra geral: arroz, massas, biscoitos, laticínios, refrigerantes, águas, sucos, limpeza, papel higiênico e outros', 'RICMS/RO, art. 12, I, "e"'),
        ('Tributado 25%', '000 / 5102', 'Perfumaria e cosméticos: posições 3303, 3304, 3305 e 3307 (xampu, condicionador, esmalte, desodorante)', 'RICMS/RO, art. 12, I, "c", item 2, e § 2º'),
        ('Base reduzida, carga 5%', '020 / 5102', 'Demais peixes frescos ou congelados, como a sardinha congelada', 'RICMS/RO, Anexo II, Parte 2, item 08'),
        ('ST – já recolhido', '060 / 5405', 'Carnes, frango, embutidos, leite longa vida, farinha de trigo, mistura para bolo, óleos, azeites e café torrado', 'RICMS/RO, Anexo VI, Parte 2, Tab. XVII'),
        ('ST – já recolhido', '060 / 5405', 'Cerveja com álcool e outras bebidas alcoólicas' + vinho, 'RICMS/RO, Anexo VI, Parte 2, Tab. III e IV'),
        ('ST – já recolhido', '060 / 5405', 'Creme dental, fio dental, enxaguante, escova de dentes, absorvente, hastes flexíveis e barbeador', 'RICMS/RO, Anexo VI, Parte 2, Tab. XIX'),
        ('ST – já recolhido', '060 / 5405', 'Sorvete, lâmpadas, autopeças, pneus de moto e bicicleta, cimento, tintas, medicamentos, cigarros e materiais elétricos listados', 'RICMS/RO, Anexo VI, Parte 2'),
        ('Monofásico', '061 / 5656', 'Gás de cozinha (GLP), diesel e gasolina', 'Convênios ICMS 199/22 e 15/23'),
        ('Não são ST', '000 / 5102', 'Refrigerante, água, energético, isotônico, cerveja sem álcool, biscoito, chocolate, macarrão, molho, café solúvel, limpeza e papel higiênico',
         'Não constam (ou foram revogados) da Parte 2 do Anexo VI')]
    i = 5
    for row in regras:
        for j, v in enumerate(row, 1):
            c = G.cell(i, j, v)
            c.font, c.border = ft(10, j == 1), bd
            c.alignment = al('center' if j == 2 else 'left')
        G.row_dimensions[i].height = alt([(row[2], 78), (row[3], 58)]) + 2
        i += 1
    i += 1
    for t in [f'Fontes: RICMS/RO (Decreto 22.721/2018), textos consolidados da SEFIN/RO. Regras revisadas em {A.REVISAO}; lista de ST até o {st_ro_dados.VERSAO}.',
              'ICMS atual: CST e alíquota lançados na entrada (registro C170). Alíquota no cadastro: campo ALIQ_ICMS do registro 0200. O NCM foi conferido pela descrição do produto.']:
        G.merge_cells(start_row=i, start_column=1, end_row=i, end_column=4)
        G.cell(i, 1, t).font = ft(9.5, False, MUT)
        G.cell(i, 1).alignment = al()
        G.row_dimensions[i].height = 20
        i += 1
    setup(G)

    # ------------------------------------------------ Resumo
    head(S, 'Auditoria de NCM e ICMS', cli, 12)
    for c in range(1, 13):
        S.column_dimensions[L(c)].width = 13.5

    def rg(c):
        return f"'Todos os produtos'!${c}$5:${c}${ult}"
    cards = [('Produtos auditados', f'=COUNTA({rg("C")})', INK, SOFT), ('Com NCM a ajustar', f'=COUNTIF({rg("F")},"Ajustar")', RED, RBG),
             ('Com ICMS a ajustar', f'=COUNTIF({rg("K")},"Ajustar")', RED, RBG),
             ('Sem ajuste de NCM e ICMS', f'=COUNTIFS({rg("F")},"Correto",{rg("K")},"<>Ajustar")', GRN, GBG)]
    lado = Side('thick', color='FFFFFF')
    for n, (t, fm, cc, bg) in enumerate(cards):
        a = 1 + n * 3
        for r in (4, 5):
            S.merge_cells(start_row=r, start_column=a, end_row=r, end_column=a + 2)
            for k in range(a, a + 3):
                S.cell(r, k).fill = fill(bg)
                S.cell(r, k).border = Border(left=lado if k == a else None, right=lado if k == a + 2 else None)
        c = S.cell(4, a, fm)
        c.font, c.alignment, c.number_format = ft(26, True, cc), al('center'), '#,##0'
        c = S.cell(5, a, t)
        c.font, c.alignment = ft(10, False, MUT), al('center', v='top')
    z = A.resumo(res)
    guarda['Resumo'].update({'A4': z['produtos'], 'D4': z['ncm'], 'G4': z['icms'], 'J4': z['corretos']})
    S.row_dimensions[4].height, S.row_dimensions[5].height, S.row_dimensions[6].height = 46, 24, 10

    def sec(r, t):
        S.cell(r, 1, t).font = ft(12, True, NAVY)
        S.cell(r, 1).alignment = al(w=False)
        S.row_dimensions[r].height = 24
        for c in range(1, 13):
            S.cell(r, c).border = Border(bottom=Side('medium', color=TEAL))
    fm = {'antiga': f'=COUNTIF({rg("L")},0.175)+COUNTIF({rg("L")},0.17)', 'trocado': f'=COUNTIF(Ajustes!$D$5:$D${ja},"Produto trocado")', 'semncm': f'=COUNTIF({rg("D")},"Sem NCM")',
          'imposto': f'=COUNTIFS({rg("K")},"Ajustar",{rg("J")},"Tributado*")', 'isento': f'=COUNTIFS({rg("K")},"Ajustar",{rg("J")},"Isento*")',
          'uso': f'=COUNTIFS({rg("K")},"Ajustar",{rg("J")},"Uso*")', 'cest': f'=SUMPRODUCT(({rg("H")}<>"")*({rg("G")}<>{rg("H")}))',
          'zerada': f'=SUMIFS(Vendas!$F$5:$F${vu},Vendas!$B$5:$B${vu},"000",Vendas!$D$5:$D${vu},0)'}
    pts = _pontos(res)
    r = 7
    sec(r, 'Principais pontos')
    r += 1
    for k, q, t, d, ab in pts:
        S.merge_cells(start_row=r, start_column=2, end_row=r, end_column=5)
        S.merge_cells(start_row=r, start_column=6, end_row=r, end_column=10)
        S.merge_cells(start_row=r, start_column=11, end_row=r, end_column=12)
        c = S.cell(r, 1, fm.get(k, q))
        guarda['Resumo'][f'A{r}'] = round(q, 2)
        c.font, c.alignment, c.number_format = ft(14, True, TEAL), al('center'), '#,##0'
        c = S.cell(r, 2, t)
        c.font, c.alignment = ft(10.5, True), al()
        c = S.cell(r, 6, d)
        c.font, c.alignment = ft(10, False, MUT), al()
        c = S.cell(r, 11, 'Ver: ' + ab)
        c.hyperlink = f"#'{ab}'!A1"
        c.font, c.alignment = Font(name='Arial', size=10, color=TEAL, underline='single'), al('center')
        for x in range(1, 13):
            S.cell(r, x).border = bd
        S.row_dimensions[r].height = alt([(d, 60)]) + 8
        r += 1
    if not pts:
        S.cell(r, 1, 'Nenhum ponto encontrado: os produtos estão de acordo com as regras de Rondônia.').font = ft(10.5)
        r += 1
    r += 1
    sec(r, 'Como os produtos devem ser tributados na venda')
    r += 1
    t0 = r
    cont = {}
    for l in ls:
        k = l['regra'].split(' (')[0]
        cont[k] = cont.get(k, 0) + 1
    for k, q in sorted(cont.items(), key=lambda x: -x[1]):
        S.merge_cells(start_row=r, start_column=1, end_row=r, end_column=2)
        S.cell(r, 1, k).font = ft(10)
        S.cell(r, 1).alignment = al(w=False)
        c = S.cell(r, 3, f'=COUNTIF({rg("J")},"{k}*")' if k != 'Isento' else f'=COUNTIF({rg("J")},"Isento (*")')
        c.font, c.alignment, c.number_format = ft(10, True), al('center'), '#,##0'
        guarda['Resumo'][f'C{r}'] = q
        for x in (1, 2, 3):
            S.cell(r, x).border = bd
        S.row_dimensions[r].height = 22
        r += 1
    S.merge_cells(start_row=r, start_column=1, end_row=r, end_column=2)
    S.cell(r, 1, 'Total').font = ft(10, True)
    c = S.cell(r, 3, f'=SUM(C{t0}:C{r - 1})')
    guarda['Resumo'][f'C{r}'] = len(ls)
    c.font, c.alignment, c.number_format = ft(10, True), al('center'), '#,##0'
    for x in (1, 2, 3):
        S.cell(r, x).fill = fill(SOFT)
    S.row_dimensions[r].height = 22
    ch = BarChart()
    ch.type, ch.style = 'bar', 10
    ch.add_data(Reference(S, min_col=3, min_row=t0, max_row=r - 1))
    ch.set_categories(Reference(S, min_col=1, min_row=t0, max_row=r - 1))
    ch.legend, ch.title, ch.gapWidth, ch.roundedCorners = None, None, 45, False
    ch.x_axis.scaling.orientation = 'maxMin'
    ch.x_axis.delete, ch.y_axis.delete, ch.y_axis.majorGridlines = False, True, None
    ch.series[0].graphicalProperties.solidFill = TEAL
    ch.dataLabels = DataLabelList()
    ch.dataLabels.showVal = True
    for a in ('showSerName', 'showCatName', 'showLegendKey', 'showPercent'):
        setattr(ch.dataLabels, a, False)
    ch.width, ch.height = 20, max(3.2, .78 * (r - t0 + 1))
    S.add_chart(ch, f'E{t0}')
    r += 2
    ks = {p[0] for p in pts}
    passos = [x for x, ok in [
        ('Conferir as notas dos itens "Produto trocado" e lançar cada item no código certo.', 'trocado' in ks),
        ('Trocar a alíquota antiga do cadastro pela alíquota correta de cada produto.', 'antiga' in ks),
        ('Corrigir NCM e tributação dos itens da aba Ajustes, no sistema de vendas e no cadastro.', bool(aj)),
        ('Localizar os produtos vendidos com alíquota zerada (aba Vendas).', 'zerada' in ks),
        (f'Responder os {len(cf)} itens da aba "A confirmar", olhando o rótulo ou a nota.', bool(cf))] if ok]
    if passos:
        sec(r, 'Por onde começar')
        r += 1
        for n, t in enumerate(passos, 1):
            S.merge_cells(start_row=r, start_column=2, end_row=r, end_column=12)
            c = S.cell(r, 1, n)
            c.font, c.alignment = ft(11, True, TEAL), al('center')
            c = S.cell(r, 2, t)
            c.font, c.alignment = ft(10.5), al()
            S.row_dimensions[r].height = 22
            r += 1
        r += 1
    S.merge_cells(start_row=r, start_column=1, end_row=r, end_column=12)
    c = S.cell(r, 1, 'Base: SPED Fiscal do período e RICMS/RO. Foram auditados os produtos do cadastro (registro 0200). Produto sem compra no mês tem só o NCM e o cadastro conferidos.')
    c.font, c.alignment = ft(9, False, MUT), al()
    S.row_dimensions[r].height = 28
    setup(S, False)
    for w, c in ((S, NAVY), (J, RED), (T, TEAL), (V, '1D4ED8'), (C, AMB), (G, MUT)):
        w.sheet_properties.tabColor = c
    wb.calculation.fullCalcOnLoad = True
    wb.save(caminho)
    _grava_valores(caminho, guarda)


# ---------------------------------------------------------------------------- painel da tela
_CSS = """
*{box-sizing:border-box}body{margin:0;background:#eef2f7;color:#1f2937;font:14px/1.45 "Segoe UI",Arial,sans-serif}
.w{max-width:1500px;margin:0 auto;padding:22px 26px 40px}.top{background:linear-gradient(120deg,#12233f,#0f4a56 70%,#0f766e);color:#fff;border-radius:18px;padding:24px 28px}
.top h1{margin:0;font-size:25px}.top p{margin:5px 0 0;color:#cfe0ea}
.k{display:grid;grid-template-columns:repeat(4,1fr);gap:16px;margin:18px 0}.k>div{background:#fff;border-radius:16px;padding:20px 22px;box-shadow:0 2px 10px #12233f12;opacity:0;transform:translateY(14px);animation:s .55s forwards}
.k b{display:block;font-size:40px;line-height:1.1}.k span{color:#64748b}.r b{color:#b42318}.g b{color:#166534}@keyframes s{to{opacity:1;transform:none}}
.d{display:grid;grid-template-columns:1fr 1fr;gap:16px}.c{background:#fff;border-radius:16px;padding:20px 22px;box-shadow:0 2px 10px #12233f12;margin-bottom:16px}.c h2{margin:0 0 14px;font-size:17px;color:#12233f}
.p{display:grid;grid-template-columns:84px 1fr;gap:12px;padding:10px 0;border-top:1px solid #e6ebf1;align-items:center}.p:first-of-type{border:0}.p>b{font-size:23px;color:#0f766e;text-align:right}.p strong{display:block}.p small{color:#64748b;font-size:13px}
.b{display:grid;grid-template-columns:190px 1fr 60px;gap:10px;align-items:center;margin:11px 0}.b i{display:block;height:22px;border-radius:7px;background:linear-gradient(90deg,#0f766e,#14a094);width:0;transition:width 1.1s cubic-bezier(.2,.8,.2,1)}.b b{text-align:right}
.f{display:flex;gap:8px;flex-wrap:wrap;margin-bottom:12px}.f button{border:1px solid #d3dce6;background:#fff;border-radius:20px;padding:7px 14px;cursor:pointer;font:inherit}.f button.on{background:#12233f;color:#fff;border-color:#12233f}
.f input{flex:1;min-width:220px;border:1px solid #d3dce6;border-radius:20px;padding:7px 14px;font:inherit}.t{overflow:auto;max-height:70vh}table{border-collapse:collapse;width:100%}th{position:sticky;top:0;background:#0f766e;color:#fff;text-align:left;padding:9px 10px;font-size:13px}
td{padding:9px 10px;border-bottom:1px solid #e6ebf1;vertical-align:top}td small{color:#64748b;display:block}.tg{border-radius:12px;padding:3px 10px;font-size:12px;font-weight:600;white-space:nowrap}.de{color:#b42318}.pa{color:#166534;font-weight:600}
.pg{display:flex;gap:10px;justify-content:flex-end;align-items:center;margin-top:12px}.pg button{border:1px solid #d3dce6;background:#fff;border-radius:8px;padding:6px 12px;cursor:pointer}
@media(max-width:1000px){.k{grid-template-columns:1fr 1fr}.d{grid-template-columns:1fr}}@media(prefers-reduced-motion:reduce){*{animation-duration:.01s!important;transition:none!important}}
"""
_JS = """
const D=JSON.parse(document.getElementById('dd').textContent),$=s=>document.querySelector(s),e=s=>String(s??'').replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
let t='',q='',pg=0;const N=100,C={'Produto trocado':['#fdecea','#b42318'],'NCM e ICMS':['#fff4dc','#92580a'],'ICMS':['#e6eefb','#1d4ed8'],'NCM':['#edebfa','#5b21b6'],'Correto':['#e7f6ec','#166534']};
function v(){const u=q.toUpperCase(),L=D.filter(l=>(t==='*'||(t?l.t===t:l.t!=='Correto'))&&(!u||(l.c+' '+l.d+' '+l.a+' '+l.n).toUpperCase().includes(u))),P=Math.max(1,Math.ceil(L.length/N));pg=Math.min(pg,P-1);
$('#tb').innerHTML=L.slice(pg*N,pg*N+N).map(l=>`<tr><td>${e(l.d)}<small>${e(l.c)}</small></td><td><span class="tg" style="background:${C[l.t][0]};color:${C[l.t][1]}">${l.t}</span></td><td>${l.a===l.n?e(l.a):`<span class="de">${e(l.a)}</span><br><span class="pa">${e(l.n)}</span>`}</td><td>${e(l.at)}</td><td class="${l.k?'pa':''}">${e(l.r)}</td><td>${e(l.x)}<small>${e(l.b)}</small></td></tr>`).join('')||'<tr><td colspan="6">Nenhum produto.</td></tr>';
$('#pi').textContent=`${L.length.toLocaleString('pt-BR')} produto(s) · página ${pg+1} de ${P}`;$('#an').disabled=!pg;$('#pr').disabled=pg>=P-1}
document.querySelectorAll('.f button').forEach(b=>b.onclick=()=>{t=b.dataset.t;pg=0;document.querySelectorAll('.f button').forEach(x=>x.classList.toggle('on',x===b));v()});$('#q').oninput=x=>{q=x.target.value;pg=0;v()};$('#an').onclick=()=>{pg--;v()};$('#pr').onclick=()=>{pg++;v()};v();
requestAnimationFrame(()=>setTimeout(()=>document.querySelectorAll('.b i').forEach(i=>i.style.width=i.dataset.w+'%'),120));
document.querySelectorAll('[data-n]').forEach(b=>{const n=+b.dataset.n,i=performance.now();(function f(a){const p=Math.min(1,(a-i)/900);b.textContent=Math.round(n*(1-Math.pow(1-p,3))).toLocaleString('pt-BR');if(p<1)requestAnimationFrame(f)})(i)});
"""


def gerar_html(res):
    import auditoria_tributaria as A
    e = _h.escape
    ls, z = res['linhas'], A.resumo(res)
    pts = ''.join(f'<div class="p"><b data-n="{round(q)}">{round(q)}</b><div><strong>{e(t)}</strong><small>{e(d)}</small></div></div>' for _k, q, t, d, _a in _pontos(res)) \
        or '<p>Nenhum ponto encontrado.</p>'
    cont = {}
    for l in ls:
        k = l['regra'].split(' (')[0]
        cont[k] = cont.get(k, 0) + 1
    mx = max(cont.values()) if cont else 1
    bar = ''.join(f'<div class="b"><span>{e(k)}</span><div><i data-w="{100 * n / mx:.1f}"></i></div><b>{n}</b></div>' for k, n in sorted(cont.items(), key=lambda x: -x[1]))
    dados = []
    for l in sorted(ls, key=lambda l: (ORDEM.get(A.tipo_ajuste(l), 9), -l['vl'])):
        novo = A.fmt_ncm(l['novo']) if l['novo'] and not (not l['ncmok'] and l['novo'] == l['ncm']) else 'A definir'
        dados.append({'c': l['cod'], 'd': l['desc'], 't': A.tipo_ajuste(l) or 'Correto', 'a': A.fmt_ncm(l['ncm']), 'n': novo, 'at': l['atual'], 'r': l['regra'], 'k': l['ok'] is False,
                      'x': A.texto_ajuste(l) or ('Alíquota do cadastro a corrigir.' if l['cok'] == 'Corrigir' else ''), 'b': l['base']})
    js = json.dumps(dados, ensure_ascii=False).replace('<', '\\u003c')
    tipos = [t for t in ORDEM if any(d['t'] == t for d in dados)]
    bt = '<button class="on" data-t="">A ajustar</button>' + ''.join(f'<button data-t="{t}">{t}</button>' for t in tipos) + '<button data-t="*">Todos os produtos</button>'
    return f"""<!doctype html><html lang="pt-BR"><head><meta charset="utf-8"><title>Auditoria Tributária do SPED</title><style>{_CSS}</style></head><body><div class="w">
<div class="top"><h1>Auditoria Tributária do SPED</h1><p>{e(_cli(res['emp']))}</p></div>
<div class="k"><div><b data-n="{z['produtos']}">{z['produtos']}</b><span>Produtos auditados</span></div><div class="r" style="animation-delay:.08s"><b data-n="{z['ncm']}">{z['ncm']}</b><span>Com NCM a ajustar</span></div>
<div class="r" style="animation-delay:.16s"><b data-n="{z['icms']}">{z['icms']}</b><span>Com ICMS a ajustar</span></div><div class="g" style="animation-delay:.24s"><b data-n="{z['corretos']}">{z['corretos']}</b><span>Sem ajuste de NCM e ICMS</span></div></div>
<div class="d"><div class="c"><h2>Principais pontos</h2>{pts}</div><div class="c"><h2>Como os produtos devem ser tributados na venda</h2>{bar}</div></div>
<div class="c"><h2>Produtos</h2><div class="f">{bt}<input id="q" placeholder="Buscar produto, código ou NCM"></div><div class="t"><table><thead><tr><th>Produto</th><th>Ajuste</th><th>NCM</th><th>ICMS atual (na entrada)</th><th>ICMS correto (na venda)</th><th>O que corrigir</th></tr></thead><tbody id="tb"></tbody></table></div>
<div class="pg"><span id="pi"></span><button id="an">Anterior</button><button id="pr">Próxima</button></div></div>
<p style="color:#64748b">Regras do RICMS/RO revisadas em {A.REVISAO}. Nada no SPED é alterado.</p></div>
<script type="application/json" id="dd">{js}</script><script>{_JS}</script></body></html>"""
