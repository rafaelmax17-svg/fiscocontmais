# -*- coding: utf-8 -*-
"""Auditoria Tributária do SPED (menu Fiscal · equipe) — NCM e ICMS de Rondônia de todos os produtos do SPED Fiscal,
com a planilha para o cliente "como está × como deve ser" (modelo da auditoria feita para a Nitente Mais, 11/2026).
Só audita: não corrige o arquivo.

Fases (o Electron chama em sequência):
  preparar — lê o SPED (0000, 0150, 0200, C100/C170 de entrada, C190 de saída) e monta a lista de produtos. O que vai
             para a análise de NCM na nuvem é só descrição + NCM (+ descrição oficial do NCM): nada de nome, CNPJ ou IE.
  concluir — recebe o que a análise de NCM devolveu (NCM correto, produto trocado, o que confirmar no rótulo), confere
             cada NCM sugerido na tabela oficial e calcula a tributação do ICMS na venda em RO, produto a produto.
  xlsx     — a planilha do cliente (Resumo, Ajustes, Todos os produtos, A confirmar, Vendas, Regras de RO).
  html     — o painel da tela.

ICMS na venda (RO, novembro/2026 em diante) — conferido nos textos consolidados da SEFIN-RO, sem redação revogada:
  • Lei 688/96, art. 27, I: 12% (alínea "b"), 19,5% nos demais casos (alínea "c", Lei 5.634/23, desde 12/01/2024),
    25% perfumes e cosméticos, 34%/37% cerveja/bebidas/fumo (com Fecoep onde a lei manda);
  • Anexo I, Parte 2, item 15 + Tabela 1 da Parte 4: hortifrutigranjeiros em estado natural isentos (exceto amêndoa, avelã,
    castanha, noz, pera e maçã; alho não está na tabela) — esses ficam nos 12% do art. 27, I, "b", 8;
  • Anexo I, Parte 2, itens 26 (polpa de cupuaçu e de açaí e subprodutos de cupuaçu) e 59 (polpa de acerola);
  • Anexo I, Parte 3, item 45 (até 31/07/2027): peixes criados em cativeiro (pirarucu, tambaqui, pintado, jatuarana/matrinchã,
    curimatã, caranha, piau, tambatinga), frescos, resfriados ou congelados;
  • Anexo II, Parte 2, item 08: demais peixes frescos, resfriados ou congelados, carga de 5%;
  • Anexo I, Parte 2, item 13: botijão de GLP só é isento na destroca do vasilhame vazio (vai para "A confirmar");
  • Anexo VI (ST), Parte 2: pelas tabelas do sistema (st_ro_dados) e, para pão/bolo de panificadora que já entrou com ST,
    Tabela XVII, item 44, Nota 1 ("se consideram já tributados por ocasião de sua saída");
  • escala industrial não relevante não entra (pedido do Rafael).
Uso e consumo sai pelo CFOP de entrada (1.556/2.556, 1.407/2.407, 1.551/2.551, 1.406/2.406, 1.653/2.653).
"""
import json
import re
import sys
from collections import Counter, defaultdict
from datetime import datetime

import auditoria_sped as AS
import auditoria_tributacao as AT
import consulta_ncm as CN

VERSAO_REGRAS = ('RICMS/RO (Dec. 22.721/2018), textos consolidados da SEFIN-RO: Anexo I até o Dec. 31.657/26, Anexo II até o '
                 'Dec. 31.618/26, Anexo VI até o Dec. 31.963/26; Lei 688/96, art. 27 (alíquotas), na redação da Lei 5.634/23.')
FIM_USO = {'556', '407', '551', '406', '653'}
CST_ST = {'10', '30', '60', '70'}
CSOSN = {'101', '103', '201', '202', '203', '300', '400', '500', '900'}
MESES = ['janeiro', 'fevereiro', 'março', 'abril', 'maio', 'junho', 'julho', 'agosto', 'setembro', 'outubro', 'novembro', 'dezembro']


def _so(s):
    return re.sub(r'\D', '', str(s or ''))


def _n(s):
    s = (s or '').strip()
    if not s:
        return 0.0
    try:
        return float(s.replace('.', '').replace(',', '.')) if ',' in s else float(s)
    except ValueError:
        return 0.0


def fmt_ncm(n):
    n = _so(n)
    return f'{n[:4]}.{n[4:6]}.{n[6:8]}' if len(n) == 8 else (n or '')


def fmt_cest(c):
    c = _so(c)
    return f'{c[:2]}.{c[2:5]}.{c[5:7]}' if len(c) == 7 else (c or '')


def _pc(v):
    return (f'{v:.2f}'.rstrip('0').rstrip('.') + '%').replace('.', ',')


def _sem_acento(s):
    t = str(s or '').upper()
    for a, b in (('ÁÀÂÃÄ', 'A'), ('ÉÈÊË', 'E'), ('ÍÌÎÏ', 'I'), ('ÓÒÔÕÖ', 'O'), ('ÚÙÛÜ', 'U'), ('Ç', 'C')):
        for x in a:
            t = t.replace(x, b)
    return t


# ------------------------------------------------------------------ leitura
def ler(texto):
    linhas = texto.split('\n')
    cut = next((i for i, l in enumerate(linhas) if l.startswith('|9999|')), None)
    if cut is not None:
        linhas = linhas[:cut + 1]
    emp, p0150, prods = {}, {}, {}
    entradas = defaultdict(list)          # cod -> [{cst, aliq, cfop, vl, num, part}]
    vendas = defaultdict(lambda: {'qtd': 0, 'vl': 0.0, 'bc': 0.0, 'icms': 0.0})
    nota = None
    for l in linhas:
        c = l.rstrip('\r').split('|')
        if len(c) < 3:
            continue
        r = c[1]
        if r == '0000':
            emp = {'nome': c[6] if len(c) > 6 else '', 'cnpj': c[7] if len(c) > 7 else '', 'dt_ini': c[4], 'dt_fin': c[5],
                   'uf': c[9] if len(c) > 9 else '', 'ie': c[10] if len(c) > 10 else ''}
        elif r == '0150':
            p0150[c[2]] = c[3]
        elif r == '0200' and len(c) > 8:
            prods[c[2]] = {'cod': c[2], 'desc': c[3].strip(), 'barra': (c[4] or '').strip(), 'tipo': c[7] if len(c) > 7 else '',
                           'ncm': _so(c[8]), 'aliq': (_n(c[12]) if len(c) > 12 and c[12].strip() else None),
                           'cest': _so(c[13]) if len(c) > 13 else ''}
        elif r == 'C100':
            nota = None
            if c[6] in AS.CANC:
                continue
            nota = {'es': c[2], 'mod': c[5], 'num': c[8], 'part': p0150.get(c[4], '')}
        elif nota is None:
            continue
        elif r == 'C170' and nota['es'] == '0':
            entradas[c[3]].append({'cst': (c[10] or '').zfill(3), 'cfop': c[11], 'aliq': _n(c[14]), 'vl': _n(c[7]) - _n(c[8]),
                                   'num': nota['num'], 'part': nota['part']})
        elif r == 'C190' and nota['es'] == '1':
            k = (nota['mod'], (c[2] or '').zfill(3), c[3], _n(c[4]))
            v = vendas[k]
            v['qtd'] += 1
            v['vl'] += _n(c[5])
            v['bc'] += _n(c[6])
            v['icms'] += _n(c[7])
    return emp, prods, entradas, vendas


def preparar(texto, tabela=None):
    emp, prods, entradas, vendas = ler(texto)
    tab, fonte = CN._tabela(tabela)
    itens = []
    for i, p in enumerate(sorted(prods.values(), key=lambda x: _sem_acento(x['desc']))):
        n = p['ncm'] if p['ncm'] not in ('00000000',) else ''
        ent = entradas.get(p['cod'], [])
        itens.append(dict(p, i=i, ncm=n, ncm_desc=CN._limpa(tab.get(n, '')) if (tab and n) else '',
                          existe=(n in tab) if (tab and len(n) == 8) else (len(n) == 8), entradas=ent))
    vend = [{'mod': k[0], 'cst': k[1], 'cfop': k[2], 'aliq': k[3], **{x: round(y, 2) if isinstance(y, float) else y for x, y in v.items()}}
            for k, v in vendas.items()]
    return {'emp': emp, 'itens': itens, 'vendas': vend, 'tabela': fonte}


def para_analise(prep):
    """o que vai para a análise de NCM: id, descrição (sem números longos), NCM e a descrição oficial dele."""
    return [{'i': it['i'], 'd': re.sub(r'\d{9,}', '', it['desc'])[:120], 'n': it['ncm'], 'nd': (it.get('ncm_desc') or '')[:100]}
            for it in prep['itens']]


# ------------------------------------------------------------------ ICMS na venda (RO)
HORTI = ('0701', '0702', '070310', '070390', '0704', '0705', '0706', '0707', '0708', '0709', '0714', '080111', '080112', '080119',
         '0803', '0804', '0805', '080610', '0807', '080840', '0809', '0810', '0603', '091011', '010511')
HORTI_FORA = {'070320': 'alho', '080810': 'maçã', '080830': 'pera'}
PROCESSADO = re.compile(r'\b(CONGEL|DESIDRAT|CONSERV|POLPA|DOCE|SUCO|CRISTALIZ|PASSA|CHIPS|FRIT[OA]S?\b|TORRAD|EM PO\b|'
                        r'FARINHA|PURE|GELEIA|XAROPE|COZID|ASSAD|TEMPERAD|EXTRATO|MOLHO|PICLES|SALGAD|DEFUMAD)')
PEIXE_CATIVEIRO = re.compile(r'\b(PIRARUCU|TAMBAQUI|PINTADO|JATUARANA|MATRINX|MATRINCH|CURIMAT|CARANHA|PIAU|TAMBATINGA)')
PEIXE_NCM = ('0302', '0303', '0304')
PESCADO_FORA = re.compile(r'\b(SALGAD|DEFUMAD|SECO\b|EMPANAD|CONSERV|LATA|OLEO|MOLHO|PATE|ENLATAD|STEAK|NUGGET|HAMB)')


# ------------------------------------------------------------------ CEST correto (quando o NCM serve a mais de um CEST)
_CEST_DESC = [
    (r'^2203', [(r'\b(LATA|LT|SLEEK)\b|\bLT\d', '0302103'), (r'\b(LONG ?NECK|LN|GARRAFA|GFA?|VIDRO)\b', '0302101'), (r'\bPET\b', '0302105'),
                (r'\bBARRIL\b', '0302104')]),
    (r'^1601', [(r'\bSALSICHA\b.*\b(LATA|LT)\b', '1707701'), (r'\b(SALSICHA|LING|LINGUICA|SALSICHAO)\b', '1707700'),
                (r'\bMORT', '1707800'), (r'.', '1707600')]),
    (r'^9619', [(r'\b(TAMPAO|TAMPOES|O\.?B\.?)\b', '2004900'), (r'\b(ABS|ABSORV)', '2005000')]),
    (r'^271119', [(r'\b(13 ?KG|P-?13)\b', '0601100'), (r'.', '0601101')]),
    (r'^(0203|0206|0209|02101|1501)', [(r'\b(PORC|SUIN|BANHA|BACON|LOMBO|PERNIL|TOUCINHO|PANCETA|COPA)', '1708701')]),
    (r'^0207', [(r'^(?!.*\b(ASAS?|COXAS?|SOBRECOXAS?|PEITO|FILE|MOELA|CORACAO|FIGADO|PES?|PESCOCO|DORSO|CORTES?|PASSARINHO|TULIPA|'
                r'MEIO|COXINHA|STEAK|ISCAS?|CUBOS?)\b).*\b(CHESTER|PERU|TENDER|TEMPER\w*)\b', '1708702'), (r'.', '1708700')]),
    (r'^2206', [(r'\bCATUABA\b', '0200500'), (r'\bJURUBEBA\b', '0200900'), (r'\b(COOLER|ICE)\b', '0200700'), (r'\bSAQUE\b', '0201300'),
                (r'\b(SANGRIA|COQUETEL)\b', '0202300'), (r'.', '0299900')]),
]


def _cands_cest(ncm):
    import st_ro_dados as S
    return [k.replace('.', '') for k, v in S.VIGENTES.items() if v.get('tab') != 'XXVI' and any(ncm.startswith(p) for p in v['ncm'])]


def cest_ro(ncm, desc, cest_cad, sugerido=''):
    """CEST que o produto deve ter em RO: entre os CEST vigentes do Anexo VI para o NCM, o que a descrição indica."""
    cands = _cands_cest(ncm)
    sugerido, cest_cad = _so(sugerido), _so(cest_cad)
    if not cands:
        return sugerido
    if len(cands) == 1:
        return cands[0]
    d = _sem_acento(desc)
    for pre, regras in _CEST_DESC:
        if re.match(pre, ncm):
            for rx, c in regras:
                if c in cands and re.search(rx, d):
                    return c
    if cest_cad in cands:
        return cest_cad
    try:
        import cest_tabela as CT
        pal = set(re.findall(r'[A-Z]{4,}', d))
        nota = lambda c: len(pal & set(re.findall(r'[A-Z]{4,}', _sem_acento((CT.CEST.get(c) or [''])[0]))))
        melhor = max(cands, key=nota)
        if nota(melhor) > 0:
            return melhor
    except Exception:  # noqa: BLE001
        pass
    return sugerido if sugerido in cands else cands[0]


def _rot_aliq(a):
    return f'Tributado {_pc(a)} (CST 000)'


def tratamento(it, dt_ini):
    """(rotulo, categoria, aliq_correta|None, base_legal, cest_correto, confirmar)
    categoria: T (tributado, com a alíquota), ST, ISE (isento), RED, MONO, DIF, SUSP, USO."""
    d8 = (dt_ini[4:8] + dt_ini[2:4] + dt_ini[:2]) if len(dt_ini) == 8 else ''
    ncm, desc = it['ncm_ok'], _sem_acento(it['desc'])
    ent = it.get('entradas') or []
    if ent and all(e['cfop'][1:] in FIM_USO for e in ent):
        return 'Uso e consumo', 'USO', None, 'Não é mercadoria de venda (entrada para uso e consumo ou ativo)', '', ''
    if not ncm:
        return '', '', None, '', '', ''
    desc_p = re.sub(r'\b(BATATA|PIMENTA|PIMENTAO|ABOBORA|MILHO)\s+DOCE\b', r'\1', desc)   # "batata doce" não é doce
    # fruta seca (passa, ameixa seca, tâmara seca, figo seco, damasco): não é estado natural nem está na lista dos 12%
    if ncm.startswith(('0813', '080620', '08041020', '08042020')) or (ncm.startswith('08') and re.search(r'\b(SECA|SECO|PASSA|DESIDRAT)\b', desc)
                                                                     and not re.search(r'\bCOCO\b', desc)):
        return _rot_aliq(19.5), 'T', 19.5, 'Lei 688/96, art. 27, I, "c" (fruta seca não é hortifrutigranjeiro em estado natural)', '', ''
    # farinha de milho: os 12% são só do fubá
    if ncm.startswith('110220'):
        if 'FUBA' in desc:
            return _rot_aliq(12.0), 'T', 12.0, 'Lei 688/96, art. 27, I, "b", 14 (fubá de milho)', '', ''
        return _rot_aliq(19.5), 'T', 19.5, 'Lei 688/96, art. 27, I, "c" (os 12% são só para o fubá de milho)', '', ''
    # peixe criado em cativeiro (isento) e demais peixes (carga de 5%)
    if ncm.startswith(PEIXE_NCM) and not PESCADO_FORA.search(desc):
        if PEIXE_CATIVEIRO.search(desc):
            return ('Isento (CST 040)', 'ISE', None, 'RICMS/RO, Anexo I, Parte 3, item 45 (até 31/07/2027)', '',
                    'A isenção exige peixe criado em cativeiro.' if not it.get('ncm') else '')
        return 'Base reduzida, carga 5% (CST 020)', 'RED', None, 'RICMS/RO, Anexo II, Parte 2, item 08 (carga de 5%)', '', ''
    # polpas isentas
    if 'POLPA' in desc and ncm.startswith(('2008', '0811', '2009')):
        if re.search(r'\b(ACAI|CUPUACU)\b', desc):
            return 'Isento (CST 040)', 'ISE', None, 'RICMS/RO, Anexo I, Parte 2, item 26', '', ''
        if re.search(r'\bACEROLA\b', desc):
            return 'Isento (CST 040)', 'ISE', None, 'RICMS/RO, Anexo I, Parte 2, item 59', '', ''
    if 'CUPUACU' in desc and ncm.startswith(('2008', '0811', '2007', '1806')):
        return 'Isento (CST 040)', 'ISE', None, 'RICMS/RO, Anexo I, Parte 2, item 26, nota única (subprodutos de cupuaçu)', '', ''
    # hortifrutigranjeiros em estado natural
    fora = next((v for p, v in HORTI_FORA.items() if ncm.startswith(p)), None)
    if ncm.startswith(HORTI) and not fora and not PROCESSADO.search(desc_p):
        return 'Isento (CST 040)', 'ISE', None, 'RICMS/RO, Anexo I, Parte 2, item 15 (Tab. 1 da Parte 4)', '', ''
    if fora or (ncm.startswith(('080121', '080122', '080131', '080132', '0802')) and not PROCESSADO.search(desc_p)):
        return (_rot_aliq(12.0), 'T', 12.0, 'Lei 688/96, art. 27, I, "b", 8; fora da isenção do Anexo I (Tab. 1 da Parte 4, item 05)',
                '', '')
    # açúcar: 12% só o cristal
    if ncm.startswith(('170114', '170199')):
        if re.search(r'\b(REFINAD|CONFEIT|IMPALPAV|MASCAV|DEMERAR|LIGHT|ORGANIC)', desc):
            return _rot_aliq(19.5), 'T', 19.5, 'Lei 688/96, art. 27, I, "c" (12% é só para o açúcar cristal)', '', ''
        cr = '' if 'CRISTAL' in desc else 'A alíquota de 12% vale para açúcar cristal. Confirmar no rótulo que não é refinado.'
        return _rot_aliq(12.0), 'T', 12.0, 'Lei 688/96, art. 27, I, "b", 11 (açúcar cristal)', '', cr
    # creme de leite e leite UHT
    if ncm.startswith(('040140', '040150')) or re.search(r'\b(CR\.? (DE )?LEITE|CREME DE LEITE)\b', desc):
        return _rot_aliq(19.5), 'T', 19.5, 'Lei 688/96, art. 27, I, "c" (creme de leite não é leite fresco)', '', ''
    # pão/bolo de panificadora que já entrou com ST (Tab. XVII, item 44, Nota 1)
    if ncm.startswith('1905') and re.match(r'(PAO|PAES|BOLO|ROSCA|SONHO|CUCA|BISC|BOLACHA|BROA|ROSQ)', desc) and 'FARINHA' not in desc \
            and ent and any(e['cst'][-2:] in CST_ST for e in ent) and not any(e['cst'][-2:] == '00' for e in ent):
        return ('ST – já recolhido (CST 060)', 'ST', None,
                'RICMS/RO, Anexo VI, Parte 2, Tab. XVII, item 44, Nota 1 (produto de panificadora)', '', '')
    # mistura para bolo (Tab. XVII, item 46): o NCM 1901.20.00 da tabela hoje se divide em 1901.20.10 e 1901.20.90
    if ncm.startswith(('190120', '190190')) and re.search(r'\bMIST\w*\b.*\bBOLO|\bBOLO\b.*\bMIST', desc):
        return ('ST – já recolhido (CST 060)', 'ST', None, 'RICMS/RO, Anexo VI, Parte 2, Tab. XVII, item 46', '1704600', '')
    if ncm.startswith('19012010') and 'QUEIJO' in desc:
        conf = 'Massa pronta de pão de queijo. Confirmar com o fornecedor se entra na ST (CEST 17.046.15).'
        return _rot_aliq(19.5), 'T', 19.5, 'Lei 688/96, art. 27, I, "c"', '', conf
    # botijão de GLP: isento só na destroca do vasilhame vazio
    if ncm.startswith('731100') and re.search(r'\b(BOTIJ|VASILHAME|BUJAO|P-?13|P-?45)', desc):
        return ('Isento (CST 040)', 'ISE', None, 'RICMS/RO, Anexo I, Parte 2, item 13 (destroca do botijão vazio)', '',
                'Isento só na destroca do botijão vazio (vasilhame). Venda do botijão novo é tributada a 19,5%.')
    leg, cond, base, info = AS.legenda(ncm, d8, dt_ini, it.get('cest') or '')
    a = (info.get('aliq') or (19.5,))[0]
    if leg == 'S.T':
        st = info.get('st') or {}
        cest = cest_ro(ncm, it['desc'], it.get('cest'), st.get('cest'))
        base = re.sub(r'\s*\(CEST [\d.]+\)', '', base or '')
        return 'ST – já recolhido (CST 060)', 'ST', None, base, cest, ''
    if leg == 'Monofásico':
        return 'Monofásico (CST 061)', 'MONO', None, base, cest_ro(ncm, it['desc'], it.get('cest')), ''
    if leg == 'Isento':
        return 'Isento (CST 040)', 'ISE', None, base, '', ''
    if leg == 'Redução de BC':
        b = info.get('benef') or {}
        car = f", carga {_pc(b['carga'])}" if b.get('carga') else ''
        return f'Base reduzida{car} (CST 020)', 'RED', None, base, '', ''
    if leg == 'Diferido':
        return 'Diferido (CST 051)', 'DIF', None, base, '', ''
    if leg == 'Suspenso':
        return 'Suspenso (CST 050)', 'SUSP', None, base, '', ''
    conf = ''
    av = info.get('aliq') or ()
    if len(av) > 3 and av[3] and a == 12.0:
        conf = f'{av[3][0].upper()}{av[3][1:]}.'
    if ncm.startswith('0401') and a == 12.0 and re.search(r'\b(UHT|LONGA VIDA|L\.?V\.?)\b', desc):
        return _rot_aliq(19.5), 'T', 19.5, 'Lei 688/96, art. 27, I, "c" (leite UHT fica fora dos 12%)', '', ''
    return _rot_aliq(a), 'T', a, f'Lei 688/96, {av[2]}' if len(av) > 2 else base, '', conf


# ------------------------------------------------------------------ ICMS na entrada
def _cat_entrada(e):
    cst = e['cst']
    if cst in CSOSN:
        return ('SN', None)
    b = cst[-2:]
    if b == '00':
        return ('T', e['aliq'])
    if b in CST_ST:
        return ('ST', None)
    return ({'20': 'RED', '40': 'ISE', '41': 'NT', '50': 'SUSP', '51': 'DIF', '61': 'MONO', '02': 'MONO', '15': 'MONO', '53': 'MONO',
             '90': 'OUT'}.get(b, 'OUT'), None)


def _rot_entrada(e):
    cat, a = _cat_entrada(e)
    cst = e['cst']
    return {'T': f'Tributado {_pc(a or 0)} (CST {cst})', 'ST': f'ST (CST {cst})', 'RED': f'Base reduzida (CST {cst})',
            'ISE': f'Isento (CST {cst})', 'NT': f'Não tributado (CST {cst})', 'SUSP': f'Suspenso (CST {cst})',
            'DIF': f'Diferido (CST {cst})', 'MONO': f'Monofásico (CST {cst})', 'SN': f'Simples Nacional (CSOSN {cst})',
            'OUT': f'Outras (CST {cst})'}[cat]


def _confere(ent, cat, aliq):
    """True se TODAS as entradas já estão no tratamento correto da venda (compra de outro estado tributada conta como tributada)."""
    if not ent:
        return None
    if cat == 'USO':
        return True
    for e in ent:
        c, a = _cat_entrada(e)
        if c == 'SN':
            continue
        if cat == 'T':
            if c != 'T':
                return False
            if e['cfop'][:1] == '1' and abs((a or 0) - (aliq or 0)) > 0.01:
                return False
        elif cat != c:
            return False
    return True


def _porque_icms(ent, cat, aliq, rot, it):
    cats = [_cat_entrada(e) for e in ent]
    tem = {c for c, _ in cats}
    fora = [e for e in ent if e['cfop'][:1] == '2']
    if cat == 'ISE':
        rot_e = '"outras"' if 'OUT' in tem else '"não tributado"' if 'NT' in tem else 'tributado' if 'T' in tem else 'ST' if 'ST' in tem else '"outras"'
        return f'Corrigir para isento: a nota entrou como {rot_e}, mas a lei dá isenção.'
    if cat == 'T':
        if tem <= {'ISE'} and fora and aliq == 12.0:
            return f'Compra de outro estado isenta está certa. Na venda, é tributado a {_pc(aliq)}.'
        if 'ST' in tem:
            return f'Produto fora da lista de ST de Rondônia. Vender tributado a {_pc(aliq)}.'
        if 'NT' in tem:
            return f'"Não tributado" não se aplica. Vender tributado a {_pc(aliq)}.'
        if 'OUT' in tem:
            return f'CST 090 (outras) não define a venda. Vender tributado a {_pc(aliq)}.'
        if 'ISE' in tem:
            return f'Não é isento. Vender tributado a {_pc(aliq)}.'
        if 'RED' in tem:
            return f'Não tem redução de base. Vender tributado a {_pc(aliq)}.'
        outras = sorted({a for c, a in cats if c == 'T' and a is not None and abs(a - aliq) > 0.01})
        if outras:
            return f'Alíquota correta é {_pc(aliq)}, não {", ".join(_pc(x) for x in outras)}.'
        return f'Vender tributado a {_pc(aliq)}.'
    if cat == 'ST':
        cest = fmt_cest(it.get('cest_ok') or '')
        return f'Produto da ST em Rondônia{f" (CEST {cest})" if cest else ""}: vender com CST 060, sem ICMS próprio.'
    if cat == 'RED':
        return f'Vender com base reduzida: {rot.split("(")[0].strip().lower()}.'
    if cat == 'MONO':
        return 'Combustível com ICMS monofásico: vender com CST 061.'
    return f'Vender como {rot}.'


# ------------------------------------------------------------------ conclusão
def concluir(prep, analise=None, tabela=None):
    tab, _f = CN._tabela(tabela)
    emp = prep.get('emp') or {}
    dt_ini = emp.get('dt_ini') or ''
    por_i = {it['i']: it for it in prep['itens']}
    sug = {}
    for s in (analise or {}).get('suspeitos') or []:
        it = por_i.get(s.get('i'))
        if not it:
            continue
        n = _so(s.get('ncm'))
        if n and (len(n) != 8 or (tab and n not in tab)):
            n = ''
        sug[it['i']] = {'ncm': n, 'conf': s.get('conf') or 'media', 'motivo': str(s.get('motivo') or '').strip()[:300],
                        'trocado': bool(s.get('trocado')), 'confirmar': str(s.get('confirmar') or '').strip()[:300]}
    linhas, confirmar = [], []
    for it in prep['itens']:
        s = sug.get(it['i'], {})
        ncm_at = it['ncm']
        ncm_ok = ncm_at if (len(ncm_at) == 8 and (not tab or ncm_at in tab)) else ''
        if s.get('ncm') and s['ncm'] != ncm_at and (s.get('conf') == 'alta' or not ncm_ok):
            ncm_ok = s['ncm']
        it2 = dict(it, ncm_ok=ncm_ok)
        rot, cat, aliq, base, cest_ok, conf_r = tratamento(it2, dt_ini)
        it2['cest_ok'] = cest_ok
        ent = it.get('entradas') or []
        ent_rot = ' / '.join(dict.fromkeys(_rot_entrada(e) for e in ent)) if ent else '—'
        ok_icms = _confere(ent, cat, aliq) if cat else None
        sit_ncm = 'Correto' if (ncm_ok and ncm_ok == ncm_at) else 'Ajustar'
        if not ncm_ok and cat != 'USO':
            rot, cat = 'A definir', ''
        sit_icms = '—' if ok_icms is None or not cat else ('Correto' if ok_icms else 'Ajustar')
        # alíquota do cadastro (0200)
        al_cad = it.get('aliq')
        if cat == 'USO':
            al_ok, sit_al = '—', '—'
        elif cat == 'T':
            al_ok = aliq / 100
            sit_al = 'Correta' if (al_cad is not None and abs(al_cad - aliq) < 0.01) else 'Corrigir'
        else:
            al_ok = '—'
            sit_al = 'Corrigir' if (al_cad is not None and abs(al_cad - 17.5) < 0.01) else 'Correta'
        comprado = round(sum(e['vl'] for e in ent), 2)
        # o que corrigir
        partes, tipo = [], ''
        if sit_ncm == 'Ajustar':
            if not ncm_at:
                partes.append('Produto cadastrado sem NCM (00000000).')
            elif s.get('motivo'):
                partes.append(s['motivo'].rstrip('.') + '.')
            elif not ncm_ok:
                partes.append('O NCM do cadastro não existe na tabela NCM vigente.')
            if s.get('trocado') and ent:
                nfs = sorted({e['num'] for e in ent})[:3]
                forn = sorted({(e['part'] or '').split(' ')[0].title() for e in ent if e.get('part')})[:2]
                partes.append(f'O item da NF {" e ".join(nfs)}{f" ({", ".join(forn)})" if forn else ""} parece ser outro produto lançado '
                              f'neste código: conferir a nota.')
        if sit_icms == 'Ajustar':
            partes.append(_porque_icms(ent, cat, aliq, rot, it2))
        if s.get('trocado') and sit_ncm == 'Ajustar':
            tipo = 'Produto trocado'
        elif sit_ncm == 'Ajustar' and sit_icms == 'Ajustar':
            tipo = 'NCM e ICMS'
        elif sit_ncm == 'Ajustar':
            tipo = 'NCM'
        elif sit_icms == 'Ajustar':
            tipo = 'ICMS'
        ln = {'cod': it['cod'], 'barra': it.get('barra') or '', 'desc': it['desc'], 'ncm': fmt_ncm(ncm_at) if ncm_at else 'Sem NCM',
              'ncm_ok': fmt_ncm(ncm_ok) if ncm_ok else 'A definir', 'sit_ncm': sit_ncm, 'cest': fmt_cest(it.get('cest')),
              'cest_ok': fmt_cest(cest_ok) if cat in ('ST', 'MONO') else '', 'icms': ent_rot, 'icms_ok': rot, 'cat': cat, 'sit_icms': sit_icms,
              'al_cad': (al_cad / 100) if al_cad is not None else None, 'al_ok': al_ok, 'sit_al': sit_al, 'base': base,
              'comprado': comprado, 'tipo': tipo, 'corrigir': ' '.join(partes)}
        linhas.append(ln)
        txt_conf = s.get('confirmar') or conf_r
        if not txt_conf and s.get('ncm') and ncm_ok != s['ncm'] and s['ncm'] != ncm_at:
            txt_conf = (f"Pela descrição, o NCM pode ser {fmt_ncm(s['ncm'])}" + (f": {s['motivo'].rstrip('.')}" if s.get('motivo') else '')
                        + '. Confirmar no rótulo antes de trocar.')
        if not ncm_ok and not txt_conf:
            txt_conf = 'Cadastrado sem NCM. Informar o que é o produto para definir o código.'
        if txt_conf:
            confirmar.append({'cod': it['cod'], 'desc': it['desc'], 'ncm': ln['ncm'], 'texto': txt_conf})
    ordem = {'Produto trocado': 0, 'NCM e ICMS': 1, 'ICMS': 2, 'NCM': 3}
    ajustes = sorted([l for l in linhas if l['tipo']], key=lambda l: (ordem[l['tipo']], -l['comprado'], _sem_acento(l['desc'])))
    vendas = []
    for v in sorted(prep.get('vendas') or [], key=lambda x: -x['vl']):
        b = v['cst'][-2:]
        interna = v['cfop'][:1] == '5'
        venda = v['cfop'][1:2] in ('1', '4', '6') and v['cfop'][1:] < '670'      # x.1xx, x.4xx e x.65x/66x: vendas
        sit = 'Correto' if venda else '—'
        if not venda:
            pass
        elif b == '00' and (v['aliq'] <= 0 or v['icms'] <= 0.005) and v['vl'] > 0:
            sit = 'Tributado sem ICMS'
        elif b == '00' and interna and v['aliq'] not in (12.0, 19.5, 25.0, 27.0, 34.0, 36.0, 37.0, 39.0):
            sit = 'Alíquota que não existe na venda interna'
        vendas.append(dict(v, modelo={'65': 'NFC-e', '55': 'NF-e', '59': 'CF-e SAT', '2D': 'Cupom fiscal'}.get(v['mod'], v['mod']), sit=sit))
    return {'emp': {k: emp.get(k, '') for k in ('nome', 'cnpj', 'dt_ini', 'dt_fin', 'uf', 'ie')}, 'linhas': linhas, 'ajustes': ajustes,
            'confirmar': confirmar, 'vendas': vendas, 'com_analise_ncm': bool(analise and analise.get('feita')),
            'aviso_ncm': (analise or {}).get('aviso') or '', 'gerado': datetime.now().strftime('%d/%m/%Y %H:%M'), 'regras': VERSAO_REGRAS,
            'resumo': resumo(linhas, ajustes, confirmar, vendas)}


def resumo(linhas, ajustes, confirmar, vendas):
    c = Counter()
    for l in linhas:
        c['total'] += 1
        c['ncm_aj'] += l['sit_ncm'] == 'Ajustar'
        c['icms_aj'] += l['sit_icms'] == 'Ajustar'
        c['ok'] += l['sit_ncm'] == 'Correto' and l['sit_icms'] in ('Correto', '—')
        c['al_antiga'] += l['al_cad'] is not None and abs(l['al_cad'] - 0.175) < 0.0001
        c['sem_ncm'] += l['ncm'] == 'Sem NCM'
        c['cest_aj'] += bool(l['cest_ok']) and l['cest_ok'] != l['cest']
    c['trocado'] = sum(1 for a in ajustes if a['tipo'] == 'Produto trocado')
    c['deve_trib'] = sum(1 for l in linhas if l['sit_icms'] == 'Ajustar' and l['cat'] == 'T')
    c['deve_ise'] = sum(1 for l in linhas if l['sit_icms'] == 'Ajustar' and l['cat'] == 'ISE')
    c['confirmar'] = len(confirmar)
    zer = [v for v in vendas if v['sit'] == 'Tributado sem ICMS']
    c['zerado_vl'] = round(sum(v['vl'] for v in zer), 2)
    c['aliq_estranha_vl'] = round(sum(v['vl'] for v in vendas if v['sit'].startswith('Alíquota')), 2)
    def exemplos(filtro):
        vistos = []
        for l in sorted(linhas, key=lambda x: -x['comprado']):
            if filtro(l):
                w = _sem_acento(l['desc']).split(' ')[0].lower()
                w = {'cr': 'creme', 'bisc': 'biscoito', 'iog': 'iogurte', 'refrig': 'refrigerante', 'cerv': 'cerveja', 'mort': 'mortadela',
                     'ling': 'linguiça', 'abs': 'absorvente', 'esc': 'escova', 'cond': 'condicionador', 'desod': 'desodorante', 'maca': 'maçã',
                     'carvao': 'carvão', 'feijao': 'feijão', 'abobora': 'abóbora', 'pao': 'pão', 'acucar': 'açúcar', 'limao': 'limão',
                     'mamao': 'mamão', 'melao': 'melão', 'file': 'filé', 'pessego': 'pêssego', 'acai': 'açaí', 'cupuacu': 'cupuaçu',
                     'pimentao': 'pimentão', 'jilo': 'jiló', 'agua': 'água', 'oleo': 'óleo', 'paçoca': 'paçoca', 'pacoca': 'paçoca',
                     'salsichao': 'salsichão', 'sabao': 'sabão', 'cafe': 'café', 'peca': 'peça', 'botija': 'botijão'}.get(w, w)
                if len(w) >= 3 and w not in vistos:
                    vistos.append(w)
            if len(vistos) == 6:
                break
        return vistos
    c['ex_trib'] = exemplos(lambda l: l['sit_icms'] == 'Ajustar' and l['cat'] == 'T')
    c['ex_ise'] = exemplos(lambda l: l['sit_icms'] == 'Ajustar' and l['cat'] == 'ISE')
    c['ex_troc'] = exemplos(lambda l: l['tipo'] == 'Produto trocado')
    por_cat = Counter()
    for l in linhas:
        k = l['icms_ok']
        k = 'Tributado 19,5%' if k.startswith('Tributado 19,5') else 'Tributado 25%' if k.startswith('Tributado 25') else \
            'Tributado 12%' if k.startswith('Tributado 12') else 'Tributado (outra alíquota)' if k.startswith('Tributado') else \
            'ST – já recolhido' if k.startswith('ST') else 'Isento' if k.startswith('Isento') else 'Uso e consumo (não vende)' if k.startswith('Uso') else \
            'Base reduzida' if k.startswith('Base') else 'Monofásico' if k.startswith('Mono') else 'Diferido/Suspenso' if k[:3] in ('Dif', 'Sus') else 'A definir'
        por_cat[k] += 1
    return {**dict(c), 'por_cat': dict(por_cat.most_common())}


def _lista(xs):
    xs = list(xs)
    return ', '.join(xs[:-1]) + ' e ' + xs[-1] if len(xs) > 1 else (xs[0] if xs else '')


def _periodo(emp):
    d = emp.get('dt_ini') or ''
    try:
        return f'{MESES[int(d[2:4]) - 1].capitalize()}/{d[4:8]}'
    except (ValueError, IndexError):
        return ''


def _cnpj(c):
    c = _so(c)
    return f'{c[:2]}.{c[2:5]}.{c[5:8]}/{c[8:12]}-{c[12:]}' if len(c) == 14 else c


# ------------------------------------------------------------------ planilha
REGRAS_RO = [
    ('Isento', '040 / 5102', 'Frutas, verduras e legumes frescos (exceto alho, maçã, pera, castanha, noz, amêndoa e avelã)',
     'RICMS/RO, Anexo I, Parte 2, item 15, e Tab. 1 da Parte 4'),
    ('Isento', '040 / 5102', 'Peixe criado em cativeiro: pirarucu, tambaqui, pintado, jatuarana, curimatã, caranha, piau e tambatinga',
     'RICMS/RO, Anexo I, Parte 3, item 45 (até 31/07/2027)'),
    ('Isento', '040 / 5102', 'Polpa de açaí, cupuaçu e acerola (e subprodutos de cupuaçu). As demais polpas são tributadas',
     'RICMS/RO, Anexo I, Parte 2, itens 26 e 59'),
    ('Isento na destroca', '040 / 5102', 'Botijão de gás vazio (vasilhame) na destroca. A venda do botijão novo é tributada',
     'RICMS/RO, Anexo I, Parte 2, item 13'),
    ('Tributado 12%', '000 / 5102', 'Animais vivos, carnes frescas, feijão, farinha de mandioca, sal de cozinha, açúcar cristal, farinha de trigo, '
     'fubá, ovos, leite fresco ou pasteurizado (não UHT), óleo de soja e hortifrutigranjeiros fora da isenção (alho, maçã, pera, castanha)',
     'Lei 688/96, art. 27, I, "b"'),
    ('Tributado 19,5%', '000 / 5102', 'Regra geral: arroz, massas, biscoitos, laticínios, refrigerantes, águas, sucos, limpeza, papel higiênico, '
     'açúcar refinado, creme de leite e outros', 'Lei 688/96, art. 27, I, "c" (Lei 5.634/23, desde 12/01/2024)'),
    ('Tributado 25%', '000 / 5102', 'Perfumes e cosméticos: posições 3303, 3304, 3305 e 3307 (xampu, condicionador, esmalte, desodorante)',
     'Lei 688/96, art. 27, I, "d", 3'),
    ('Base reduzida, carga 5%', '020 / 5102', 'Demais peixes frescos, resfriados ou congelados (ex.: sardinha congelada)',
     'RICMS/RO, Anexo II, Parte 2, item 08'),
    ('ST – já recolhido', '060 / 5405', 'Produtos das tabelas da Parte 2 do Anexo VI, com o CEST do produto (ex.: leite UHT, mistura para bolo, '
     'higiene bucal, absorventes, lâmpadas)', 'RICMS/RO, Anexo VI, Parte 2'),
    ('ST – já recolhido', '060 / 5405', 'Pão, bolo e biscoito comprados de panificadora que usou farinha de trigo com ST',
     'RICMS/RO, Anexo VI, Parte 2, Tab. XVII, item 44, Nota 1'),
    ('Monofásico', '061 / 5656', 'Gás de cozinha (GLP), gasolina, diesel e etanol anidro', 'LC 192/2022; Convênios ICMS 199/22 e 15/23'),
    ('Uso e consumo', '—', 'Material comprado para uso da loja (CFOP 1.556/2.556, 1.407/2.407): não é revendido', 'Não é mercadoria de venda'),
]


def gerar_xlsx(res, caminho):
    from openpyxl import Workbook
    from openpyxl.formatting.rule import FormulaRule
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter
    NAVY, TEAL, INK, MUT, BG = '12233F', '0F766E', '1F2937', '64748B', 'F3F6FA'
    fill = lambda c: PatternFill('solid', fgColor=c)
    fino = Side(style='thin', color='E2E8F0')
    borda = Border(bottom=fino)
    emp = res['emp']
    sub = f"{emp.get('nome', '')}  ·  CNPJ {_cnpj(emp.get('cnpj'))}  ·  {_periodo(emp)}"
    wb = Workbook()

    def topo(ws, titulo, subt, ncol):
        for col in range(1, ncol + 1):
            ws.cell(1, col).fill = fill(NAVY)
            ws.cell(2, col).fill = fill(NAVY)
        ws['A1'] = titulo
        ws['A1'].font = Font(size=16, bold=True, color='FFFFFF')
        ws['A2'] = subt
        ws['A2'].font = Font(size=10, color='C7D3E3')
        ws.row_dimensions[1].height = 30
        ws.row_dimensions[2].height = 20
        ws.sheet_view.showGridLines = False
        ws.page_setup.orientation = 'landscape'
        ws.page_setup.paperSize = ws.PAPERSIZE_A4
        ws.sheet_properties.pageSetUpPr.fitToPage = True
        ws.page_setup.fitToWidth = 1
        ws.page_setup.fitToHeight = 0
        ws.print_options.horizontalCentered = True
        ws.page_margins.left = ws.page_margins.right = 0.3

    def cab(ws, linha, nomes, larg):
        for j, (nm, w) in enumerate(zip(nomes, larg), 1):
            c = ws.cell(linha, j, nm)
            c.font = Font(size=10, bold=True, color='FFFFFF')
            c.fill = fill(TEAL)
            c.alignment = Alignment(wrap_text=True, vertical='center', horizontal='left')
            ws.column_dimensions[get_column_letter(j)].width = w
        ws.row_dimensions[linha].height = 34

    def corpo(ws, r, valores, wrap_cols=(), fmt=None):
        for j, v in enumerate(valores, 1):
            c = ws.cell(r, j, v)
            c.font = Font(size=9, color=INK)
            c.alignment = Alignment(wrap_text=j in wrap_cols, vertical='top')
            c.border = borda
            if fmt and j in fmt:
                c.number_format = fmt[j]

    def selo(ws, rng, col):
        ws.conditional_formatting.add(rng, FormulaRule(formula=[f'OR({col}="Ajustar",{col}="Corrigir",{col}="Tributado sem ICMS",LEFT({col},8)="Alíquota")'],
                                                       font=Font(color='B42318', bold=True), fill=fill('FDECEA')))
        ws.conditional_formatting.add(rng, FormulaRule(formula=[f'OR({col}="Correto",{col}="Correta")'],
                                                       font=Font(color='067647', bold=True), fill=fill('E7F6EC')))

    # ---------------- Todos os produtos
    wt = wb.active
    wt.title = 'Todos os produtos'
    nomes = ['Código', 'Código de barras', 'Produto', 'NCM atual', 'NCM correto', 'Situação NCM', 'CEST atual', 'CEST correto (só ST)',
             'ICMS atual (na entrada)', 'ICMS correto (na venda)', 'Situação ICMS', 'Alíquota no cadastro', 'Alíquota correta',
             'Alíquota do cadastro', 'Base legal do ICMS', 'Comprado no mês (R$)']
    topo(wt, 'Todos os produtos auditados', sub, len(nomes))
    cab(wt, 4, nomes, [9, 15, 40, 12, 12, 11, 11, 12, 26, 26, 11, 11, 11, 12, 42, 13])
    for k, l in enumerate(res['linhas']):
        r = 5 + k
        cod = int(l['cod']) if l['cod'].isdigit() and not l['cod'].startswith('0') else l['cod']
        corpo(wt, r, [cod, l['barra'] or None, l['desc'], l['ncm'], l['ncm_ok'], f'=IF(D{r}=E{r},"Correto","Ajustar")', l['cest'] or None,
                      l['cest_ok'] or None, l['icms'], l['icms_ok'], l['sit_icms'], l['al_cad'], l['al_ok'], l['sit_al'], l['base'],
                      l['comprado'] or None], wrap_cols=(3, 9, 10, 15), fmt={12: '0.0%', 13: '0.0%', 16: '#,##0.00'})
        wt.row_dimensions[r].height = 31
    fim_t = 4 + len(res['linhas'])
    wt.freeze_panes = 'D5'
    wt.print_title_rows = '4:4'
    wt.auto_filter.ref = f'A4:P{max(fim_t, 5)}'
    for col in ('F', 'K', 'N'):
        selo(wt, f'{col}5:{col}{max(fim_t, 5)}', f'{col}5')
    # ---------------- Ajustes
    wa = wb.create_sheet('Ajustes', 0)
    nomes = ['Nº', 'Código', 'Produto', 'Tipo de ajuste', 'NCM atual', 'NCM correto', 'ICMS atual (na entrada)', 'ICMS correto (na venda)',
             'O que corrigir', 'Base legal do ICMS', 'Comprado no mês (R$)']
    topo(wa, 'O que precisa ser ajustado', 'Produtos com NCM ou ICMS diferente do correto.' + (' Comece pelos "Produto trocado".'
                                                                                              if res['resumo'].get('trocado') else ''), len(nomes))
    cab(wa, 4, nomes, [5, 9, 34, 16, 12, 12, 22, 22, 58, 32, 13])
    cor_tipo = {'Produto trocado': ('B42318', 'FDECEA'), 'NCM e ICMS': ('B54708', 'FEF0C7'), 'ICMS': ('175CD3', 'EFF8FF'), 'NCM': ('6941C6', 'F4F3FF')}
    for k, l in enumerate(res['ajustes']):
        r = 5 + k
        cod = int(l['cod']) if l['cod'].isdigit() and not l['cod'].startswith('0') else l['cod']
        corpo(wa, r, [k + 1, cod, l['desc'], l['tipo'], l['ncm'], l['ncm_ok'], l['icms'], l['icms_ok'], l['corrigir'], l['base'], l['comprado'] or None],
              wrap_cols=(3, 7, 8, 9, 10), fmt={11: '#,##0.00'})
        fc, bg = cor_tipo[l['tipo']]
        wa.cell(r, 4).font = Font(size=9, bold=True, color=fc)
        wa.cell(r, 4).fill = fill(bg)
        wa.row_dimensions[r].height = 47
    fim_a = 4 + len(res['ajustes'])
    wa.freeze_panes = 'D5'
    wa.print_title_rows = '4:4'
    wa.auto_filter.ref = f'A4:K{max(fim_a, 5)}'
    # ---------------- A confirmar
    wc = wb.create_sheet('A confirmar')
    topo(wc, 'Pontos a confirmar no rótulo ou com o fornecedor', 'A descrição do cadastro não basta para fechar estes itens.', 4)
    cab(wc, 4, ['Código', 'Produto', 'NCM atual', 'O que confirmar'], [10, 42, 13, 90])
    for k, x in enumerate(res['confirmar']):
        cod = int(x['cod']) if x['cod'].isdigit() and not x['cod'].startswith('0') else x['cod']
        corpo(wc, 5 + k, [cod, x['desc'], x['ncm'], x['texto']], wrap_cols=(2, 4))
        wc.row_dimensions[5 + k].height = 30
    wc.freeze_panes = 'A5'
    # ---------------- Vendas
    wv = wb.create_sheet('Vendas')
    topo(wv, 'Vendas do mês por tributação', 'Notas de saída (NF-e e NFC-e) somadas por CST, CFOP e alíquota, como estão no SPED.', 9)
    cab(wv, 4, ['Documento', 'CST', 'CFOP', 'Alíquota', 'Qtd. de registros', 'Valor das vendas (R$)', 'Base do ICMS (R$)', 'ICMS (R$)', 'Situação'],
        [12, 8, 8, 10, 12, 16, 16, 14, 34])
    for k, v in enumerate(res['vendas']):
        corpo(wv, 5 + k, [v['modelo'], v['cst'], v['cfop'], v['aliq'] / 100, v['qtd'], v['vl'], v['bc'], v['icms'], v['sit']],
              fmt={4: '0.0%', 6: '#,##0.00', 7: '#,##0.00', 8: '#,##0.00'})
    fim_v = 4 + len(res['vendas'])
    selo(wv, f'I5:I{max(fim_v, 5)}', 'I5')
    wv.freeze_panes = 'A5'
    wv.auto_filter.ref = f'A4:I{max(fim_v, 5)}'
    # ---------------- Regras de RO
    wr = wb.create_sheet('Regras de RO')
    topo(wr, 'Como o ICMS funciona em Rondônia', 'Regras vigentes no período usadas nesta auditoria. Itens revogados foram desconsiderados.', 4)
    cab(wr, 4, ['Tratamento', 'CST / CFOP na venda', 'Quais produtos', 'Onde está na lei'], [22, 18, 80, 50])
    for k, x in enumerate(REGRAS_RO):
        corpo(wr, 5 + k, list(x), wrap_cols=(3, 4))
        wr.cell(5 + k, 1).font = Font(size=9, bold=True, color=NAVY)
        wr.row_dimensions[5 + k].height = 32
    n = 6 + len(REGRAS_RO)
    for t in (f'Fontes: {res["regras"]}',
              'ICMS atual: CST e alíquota lançados na entrada (registro C170). Alíquota no cadastro: campo ALIQ_ICMS do registro 0200. '
              'O NCM foi conferido pela descrição do produto.'):
        wr.cell(n, 1, t).font = Font(size=9, italic=True, color=MUT)
        wr.merge_cells(start_row=n, start_column=1, end_row=n, end_column=4)
        wr.cell(n, 1).alignment = Alignment(wrap_text=True, vertical='top')
        wr.row_dimensions[n].height = 30
        n += 1
    # ---------------- Resumo (primeira aba)
    ws = wb.create_sheet('Resumo', 0)
    topo(ws, 'Auditoria de NCM e ICMS', sub, 12)
    for j in range(1, 13):
        ws.column_dimensions[get_column_letter(j)].width = 13
    T, A = "'Todos os produtos'", 'Ajustes'
    ft, fa = max(fim_t, 5), max(fim_a, 5)
    kpis = [('A', f'=COUNTA({T}!$C$5:$C${ft})', 'Produtos auditados'), ('D', f'=COUNTIF({T}!$F$5:$F${ft},"Ajustar")', 'Com NCM a ajustar'),
            ('G', f'=COUNTIF({T}!$K$5:$K${ft},"Ajustar")', 'Com ICMS a ajustar'),
            ('J', f'=COUNTIFS({T}!$F$5:$F${ft},"Correto",{T}!$K$5:$K${ft},"<>Ajustar")', 'Com NCM e ICMS corretos')]
    for col, f, rot in kpis:
        i = ord(col) - 64
        ws.merge_cells(start_row=4, start_column=i, end_row=4, end_column=i + 2)
        ws.merge_cells(start_row=5, start_column=i, end_row=5, end_column=i + 2)
        ws[f'{col}4'] = f
        ws[f'{col}4'].font = Font(size=26, bold=True, color=INK)
        ws[f'{col}4'].number_format = '#,##0'
        ws[f'{col}5'] = rot
        ws[f'{col}5'].font = Font(size=10, color=MUT)
        for rr in (4, 5):
            for cc in range(i, i + 3):
                ws.cell(rr, cc).fill = fill(BG)
            ws.cell(rr, i).alignment = Alignment(horizontal='center', vertical='center')
    ws.row_dimensions[4].height = 46
    ws.row_dimensions[5].height = 24
    ws['A7'] = 'Principais pontos'
    ws['A7'].font = Font(size=12, bold=True, color=NAVY)
    rs = res['resumo']
    pts = []
    if rs.get('trocado'):
        pts.append((f'=COUNTIF({A}!$D$5:$D${fa},"Produto trocado")', 'Produtos com dados de outro produto',
                    'O NCM do cadastro é de um produto bem diferente' + (f" ({_lista(rs['ex_troc'])})" if rs.get('ex_troc') else '')
                    + '. Parecem itens da nota lançados no código errado.', 'Ver: Ajustes'))
    if rs.get('al_antiga'):
        pts.append((f'=COUNTIF({T}!$L$5:$L${ft},0.175)', 'Produtos com alíquota antiga no cadastro',
                    'O cadastro ainda usa 17,5%. Desde 12/01/2024 a alíquota geral de Rondônia é 19,5%.', 'Ver: Todos os produtos'))
    if rs.get('sem_ncm'):
        pts.append((f'=COUNTIF({T}!$D$5:$D${ft},"Sem NCM")', 'Produtos sem NCM', 'Estão com 00000000 ou em branco no cadastro.', 'Ver: Ajustes'))
    if rs.get('deve_trib'):
        pts.append((f'=COUNTIFS({T}!$K$5:$K${ft},"Ajustar",{T}!$J$5:$J${ft},"Tributado*")', 'Produtos que devem ser vendidos com imposto',
                    'Entraram como isentos, não tributados, ST ou com outra alíquota.' + (f" Exemplos: {_lista(rs['ex_trib'])}." if rs.get('ex_trib') else ''),
                    'Ver: Ajustes'))
    if rs.get('deve_ise'):
        pts.append((f'=COUNTIFS({T}!$K$5:$K${ft},"Ajustar",{T}!$J$5:$J${ft},"Isento*")', 'Produtos que devem ser isentos',
                    'Estão como "não tributado", "outras" ou tributados, mas a lei dá isenção.' + (f" Exemplos: {_lista(rs['ex_ise'])}." if rs.get('ex_ise') else ''),
                    'Ver: Ajustes'))
    if rs.get('cest_aj'):
        pts.append((f'=SUMPRODUCT(({T}!$H$5:$H${ft}<>"")*({T}!$G$5:$G${ft}<>{T}!$H$5:$H${ft}))', 'Produtos de ST com CEST errado ou vazio',
                    'O CEST correto está na coluna H.', 'Ver: Todos os produtos'))
    if rs.get('zerado_vl'):
        fv = max(fim_v, 5)
        pts.append((f'=SUMIFS(Vendas!$F$5:$F${fv},Vendas!$I$5:$I${fv},"Tributado sem ICMS")', 'Vendido com CST tributado e sem ICMS (R$)',
                    'Produtos tributados (CST 000) passaram no caixa com alíquota zerada.', 'Ver: Vendas'))
    if rs.get('aliq_estranha_vl'):
        fv = max(fim_v, 5)
        pts.append((f'=SUMIFS(Vendas!$F$5:$F${fv},Vendas!$I$5:$I${fv},"Alíquota*")', 'Vendido com alíquota que não existe em RO (R$)',
                    'Vendas dentro do estado com 4%, 7%, 19% ou outra alíquota fora da lei: conferir o cadastro do caixa.', 'Ver: Vendas'))
    if rs.get('confirmar'):
        pts.append((f"=COUNTA('A confirmar'!$A$5:$A${4 + len(res['confirmar'])})", 'Pontos a confirmar no rótulo',
                    'Itens em que a descrição não basta para fechar o NCM ou a tributação.', 'Ver: A confirmar'))
    r = 8
    for f, rot, txt, ver in pts:
        ws.cell(r, 1, f).font = Font(size=14, bold=True, color=TEAL)
        ws.cell(r, 1).number_format = '#,##0.00' if 'Vendas!' in f else '#,##0'
        ws.merge_cells(start_row=r, start_column=2, end_row=r, end_column=5)
        ws.cell(r, 2, rot).font = Font(size=10.5, bold=True, color=INK)
        ws.merge_cells(start_row=r, start_column=6, end_row=r, end_column=10)
        ws.cell(r, 6, txt).font = Font(size=10, color=MUT)
        ws.merge_cells(start_row=r, start_column=11, end_row=r, end_column=12)
        ws.cell(r, 11, ver).font = Font(size=9, color=TEAL)
        for cc in (1, 2, 6, 11):
            ws.cell(r, cc).alignment = Alignment(wrap_text=True, vertical='center')
            ws.cell(r, cc).border = borda
        ws.row_dimensions[r].height = 42
        r += 1
    r += 1
    ws.cell(r, 1, 'Como os produtos devem ser tributados na venda').font = Font(size=12, bold=True, color=NAVY)
    r += 1
    r0 = r
    pc = rs.get('por_cat') or {}
    rots = ['Tributado 19,5%', 'ST – já recolhido', 'Tributado 25%', 'Isento', 'Uso e consumo (não vende)', 'Tributado 12%', 'Base reduzida', 'Monofásico']
    rots += [k for k in ('Tributado (outra alíquota)', 'Diferido/Suspenso', 'A definir') if pc.get(k)]
    for rot in rots:
        crit = {'Uso e consumo (não vende)': 'Uso*', 'ST – já recolhido': 'ST*', 'Isento': 'Isento*', 'Base reduzida': 'Base*',
                'Monofásico': 'Mono*', 'A definir': 'A definir', 'Diferido/Suspenso': 'D*'}.get(rot, rot + '*')
        if rot == 'Tributado (outra alíquota)':
            outras = sum(v for k, v in pc.items() if k == rot)
            ws.merge_cells(start_row=r, start_column=1, end_row=r, end_column=2)
            ws.cell(r, 1, rot).font = Font(size=10, color=INK)
            ws.cell(r, 3, outras).font = Font(size=10, bold=True, color=INK)
            ws.cell(r, 1).border = ws.cell(r, 3).border = borda
            r += 1
            continue
        ws.merge_cells(start_row=r, start_column=1, end_row=r, end_column=2)
        ws.cell(r, 1, rot).font = Font(size=10, color=INK)
        fx = (f'=COUNTIF({T}!$J$5:$J${ft},"Diferido*")+COUNTIF({T}!$J$5:$J${ft},"Suspenso*")' if rot == 'Diferido/Suspenso'
              else f'=COUNTIF({T}!$J$5:$J${ft},"{crit}")')
        ws.cell(r, 3, fx).font = Font(size=10, bold=True, color=INK)
        ws.cell(r, 1).border = ws.cell(r, 3).border = borda
        r += 1
    ws.merge_cells(start_row=r, start_column=1, end_row=r, end_column=2)
    ws.cell(r, 1, 'Total').font = Font(size=10, bold=True, color=NAVY)
    ws.cell(r, 3, f'=SUM(C{r0}:C{r - 1})').font = Font(size=10, bold=True, color=NAVY)
    ws.cell(r, 3).number_format = '#,##0'
    ws.print_title_rows = None
    r += 2
    ws.cell(r, 1, 'Por onde começar').font = Font(size=12, bold=True, color=NAVY)
    r += 1
    passos = []
    if rs.get('trocado'):
        passos.append('Conferir as notas dos itens "Produto trocado" e lançar cada item no código certo.')
    if rs.get('al_antiga'):
        passos.append('Trocar a alíquota de 17,5% no cadastro pela alíquota correta de cada produto.')
    passos.append('Corrigir NCM e tributação dos demais itens da aba Ajustes, no sistema do caixa e no cadastro.')
    if rs.get('zerado_vl'):
        passos.append('Localizar no caixa os produtos vendidos com alíquota zerada (aba Vendas).')
    if rs.get('confirmar'):
        passos.append(f'Responder os {rs["confirmar"]} itens da aba "A confirmar", olhando o rótulo.')
    for k, p in enumerate(passos, 1):
        ws.cell(r, 1, k).font = Font(size=11, bold=True, color=TEAL)
        ws.cell(r, 1).alignment = Alignment(horizontal='center')
        ws.merge_cells(start_row=r, start_column=2, end_row=r, end_column=12)
        ws.cell(r, 2, p).font = Font(size=10, color=INK)
        r += 1
    r += 1
    ws.merge_cells(start_row=r, start_column=1, end_row=r, end_column=12)
    ws.cell(r, 1, f'Base: SPED Fiscal de {_periodo(emp).lower()} e RICMS/RO vigente no período. Foram auditados todos os produtos do cadastro (registro 0200). '
                  'Produtos vendidos só no caixa não aparecem por item no arquivo.').font = Font(size=9, italic=True, color=MUT)
    ws.cell(r, 1).alignment = Alignment(wrap_text=True)
    ws.row_dimensions[r].height = 30
    wb.active = 0
    wb.save(caminho)
    return caminho


# ------------------------------------------------------------------ painel da tela
def gerar_html(res):
    dados = json.dumps({'emp': res['emp'], 'resumo': res['resumo'], 'periodo': _periodo(res['emp']), 'cnpj': _cnpj(res['emp'].get('cnpj')),
                        'ajustes': res['ajustes'][:400], 'n_ajustes': len(res['ajustes']), 'confirmar': res['confirmar'][:200],
                        'vendas': res['vendas'][:60], 'aviso': res.get('aviso_ncm') or '', 'analise': res.get('com_analise_ncm')},
                       ensure_ascii=False).replace('</', '<\\/')
    return HTML.replace('__DADOS__', dados)


HTML = r'''<!doctype html><html lang="pt-BR"><head><meta charset="utf-8"><title>Auditoria Tributária do SPED</title><style>
*{box-sizing:border-box}body{margin:0;font-family:Inter,"Segoe UI",system-ui,sans-serif;background:#f3f6fa;color:#1f2937}
.top{background:radial-gradient(120% 140% at 0 0,#1d3557 0,#12233f 55%,#0b1628 100%);color:#fff;padding:26px 32px 30px}
.top h1{margin:0;font-size:22px;letter-spacing:-.3px}.top p{margin:6px 0 0;color:#c7d3e3;font-size:13px}
.wrap{padding:22px 32px 40px;max-width:1500px}
.kpis{display:grid;grid-template-columns:repeat(4,1fr);gap:14px;margin-top:-44px}
.k{background:#fff;border-radius:16px;padding:18px 20px;box-shadow:0 10px 30px -18px rgba(18,35,63,.45);animation:sobe .6s both}
.k:nth-child(2){animation-delay:.08s}.k:nth-child(3){animation-delay:.16s}.k:nth-child(4){animation-delay:.24s}
.k b{display:block;font-size:34px;letter-spacing:-1px}.k span{font-size:12.5px;color:#64748b}.k.r b{color:#b42318}.k.a b{color:#b54708}.k.g b{color:#067647}
.k .bar{height:6px;border-radius:9px;background:#eef2f7;margin-top:12px;overflow:hidden}.k .bar i{display:block;height:100%;border-radius:9px;width:0;transition:width 1.2s}
@keyframes sobe{from{opacity:0;transform:translateY(12px)}to{opacity:1;transform:none}}
.grid{display:grid;grid-template-columns:1.1fr 1fr;gap:16px;margin-top:16px}
.card{background:#fff;border-radius:16px;padding:18px 20px;box-shadow:0 10px 30px -22px rgba(18,35,63,.5)}
.card h3{margin:0 0 12px;font-size:14px;color:#12233f}
.pt{display:flex;gap:14px;align-items:center;padding:10px 0;border-bottom:1px solid #eef2f7}.pt:last-child{border:0}
.pt b{min-width:70px;font-size:20px;color:#0f766e;text-align:right}.pt div{font-size:13px}.pt small{display:block;color:#64748b;font-size:12px;margin-top:2px}
.dist{display:flex;flex-direction:column;gap:9px}.dl{display:grid;grid-template-columns:170px 1fr 50px;gap:10px;align-items:center;font-size:12.5px}
.dl .b{height:12px;border-radius:9px;background:#eef2f7;overflow:hidden}.dl .b i{display:block;height:100%;border-radius:9px;width:0;transition:width 1.1s}
.dl em{font-style:normal;font-weight:700;text-align:right}
.tabs{display:flex;gap:6px;margin:22px 0 10px}.tabs button{border:0;background:#e6ebf2;color:#41506a;font-weight:600;font-size:13px;padding:8px 14px;border-radius:9px;cursor:pointer}
.tabs button.on{background:#12233f;color:#fff}
table{width:100%;border-collapse:collapse;font-size:12.5px;background:#fff;border-radius:14px;overflow:hidden;box-shadow:0 10px 30px -24px rgba(18,35,63,.5)}
th{background:#0f766e;color:#fff;text-align:left;padding:9px 10px;font-size:11.5px;font-weight:700;position:sticky;top:0}
td{padding:8px 10px;border-bottom:1px solid #eef2f7;vertical-align:top}td small{display:block;color:#64748b}
.tp{font-size:11px;font-weight:700;border-radius:99px;padding:3px 9px;white-space:nowrap}
.t0{background:#fdecea;color:#b42318}.t1{background:#fef0c7;color:#b54708}.t2{background:#eff8ff;color:#175cd3}.t3{background:#f4f3ff;color:#6941c6}
.sz{background:#fdecea;color:#b42318}.sok{background:#e7f6ec;color:#067647}
.av{background:#fff7ed;border:1px solid #fed7aa;color:#9a3412;border-radius:12px;padding:10px 14px;font-size:12.5px;margin-top:14px}
.n{text-align:right;white-space:nowrap}
</style></head><body><div class="top"><h1>Auditoria Tributária do SPED · <span id="emp"></span></h1><p id="sub"></p></div><div class="wrap">
<div class="kpis" id="kpis"></div><div id="aviso"></div>
<div class="grid"><div class="card"><h3>Principais pontos</h3><div id="pts"></div></div><div class="card"><h3>Como os produtos devem ser tributados na venda</h3><div class="dist" id="dist"></div></div></div>
<div class="tabs"><button class="on" data-t="aj">O que ajustar</button><button data-t="cf">A confirmar</button><button data-t="vd">Vendas</button></div>
<div id="tab"></div></div><script>
const D=__DADOS__;const R=D.resumo;const e=s=>String(s==null?'':s).replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
const brl=v=>(Number(v)||0).toLocaleString('pt-BR',{minimumFractionDigits:2,maximumFractionDigits:2});
document.getElementById('emp').textContent=D.emp.nome;document.getElementById('sub').textContent=`CNPJ ${D.cnpj} · ${D.periodo} · NCM e ICMS de Rondônia, produto a produto`;
const tot=R.total||1;
const K=[[R.total,'Produtos auditados','',100,'#12233f'],[R.ncm_aj||0,'Com NCM a ajustar','a',(R.ncm_aj||0)/tot*100,'#b54708'],[R.icms_aj||0,'Com ICMS a ajustar','r',(R.icms_aj||0)/tot*100,'#b42318'],[R.ok||0,'Com NCM e ICMS corretos','g',(R.ok||0)/tot*100,'#067647']];
document.getElementById('kpis').innerHTML=K.map(k=>`<div class="k ${k[2]}"><b data-n="${k[0]}">0</b><span>${k[1]}</span><div class="bar"><i data-w="${k[3]}" style="background:${k[4]}"></i></div></div>`).join('');
if(D.aviso)document.getElementById('aviso').innerHTML=`<div class="av">${e(D.aviso)}</div>`;
const P=[];if(R.trocado)P.push([R.trocado,'Produtos com dados de outro produto','Parecem itens da nota lançados no código errado.']);
if(R.al_antiga)P.push([R.al_antiga,'Com alíquota antiga (17,5%) no cadastro','Desde 12/01/2024 a alíquota geral de RO é 19,5%.']);
if(R.sem_ncm)P.push([R.sem_ncm,'Produtos sem NCM','Estão com 00000000 ou em branco.']);
if(R.deve_trib)P.push([R.deve_trib,'Devem ser vendidos com imposto','Entraram como isentos, não tributados, ST ou com outra alíquota.']);
if(R.deve_ise)P.push([R.deve_ise,'Devem ser isentos','A lei dá isenção, mas entraram de outro jeito.']);
if(R.cest_aj)P.push([R.cest_aj,'De ST com CEST errado ou vazio','O CEST correto está na planilha.']);
if(R.zerado_vl)P.push(['R$ '+brl(R.zerado_vl),'Vendido tributado sem ICMS','CST 000 com alíquota zerada no caixa.']);
if(R.aliq_estranha_vl)P.push(['R$ '+brl(R.aliq_estranha_vl),'Vendido com alíquota que não existe em RO','4%, 7%, 19% ou outra alíquota fora da lei na venda interna.']);
if(R.confirmar)P.push([R.confirmar,'Pontos a confirmar no rótulo','A descrição não basta para fechar o item.']);
document.getElementById('pts').innerHTML=P.map(p=>`<div class="pt"><b>${e(p[0])}</b><div>${e(p[1])}<small>${e(p[2])}</small></div></div>`).join('')||'<div class="pt"><div>Nenhum ponto de atenção.</div></div>';
const cores={'Tributado 19,5%':'#12233f','ST – já recolhido':'#0f766e','Tributado 25%':'#7c3aed','Isento':'#16a34a','Uso e consumo (não vende)':'#94a3b8','Tributado 12%':'#2563eb','Base reduzida':'#0891b2','Monofásico':'#b45309','A definir':'#cbd5e1'};
const mx=Math.max(1,...Object.values(R.por_cat||{}));
document.getElementById('dist').innerHTML=Object.entries(R.por_cat||{}).map(([k,v])=>`<div class="dl"><span>${e(k)}</span><div class="b"><i data-w="${v/mx*100}" style="background:${cores[k]||'#64748b'}"></i></div><em>${v}</em></div>`).join('');
const tp={'Produto trocado':'t0','NCM e ICMS':'t1','ICMS':'t2','NCM':'t3'};
function aba(t){document.querySelectorAll('.tabs button').forEach(b=>b.classList.toggle('on',b.dataset.t===t));let h='';
if(t==='aj')h=`<table><tr><th>Produto</th><th>Tipo</th><th>NCM atual → correto</th><th>ICMS na entrada</th><th>ICMS correto na venda</th><th>O que corrigir</th><th class="n">Comprado (R$)</th></tr>${D.ajustes.map(l=>`<tr><td><b>${e(l.desc)}</b><small>cód. ${e(l.cod)}</small></td><td><span class="tp ${tp[l.tipo]}">${e(l.tipo)}</span></td><td>${e(l.ncm)} → <b>${e(l.ncm_ok)}</b></td><td>${e(l.icms)}</td><td><b>${e(l.icms_ok)}</b><small>${e(l.base)}</small></td><td>${e(l.corrigir)}</td><td class="n">${l.comprado?brl(l.comprado):'—'}</td></tr>`).join('')}</table>${D.n_ajustes>D.ajustes.length?`<p style="font-size:12px;color:#64748b">Mostrando ${D.ajustes.length} de ${D.n_ajustes}: a lista completa está na planilha.</p>`:''}`;
if(t==='cf')h=`<table><tr><th>Produto</th><th>NCM atual</th><th>O que confirmar</th></tr>${D.confirmar.map(x=>`<tr><td><b>${e(x.desc)}</b><small>cód. ${e(x.cod)}</small></td><td>${e(x.ncm)}</td><td>${e(x.texto)}</td></tr>`).join('')||'<tr><td colspan="3">Nada a confirmar.</td></tr>'}</table>`;
if(t==='vd')h=`<table><tr><th>Documento</th><th>CST</th><th>CFOP</th><th class="n">Alíquota</th><th class="n">Vendas (R$)</th><th class="n">ICMS (R$)</th><th>Situação</th></tr>${D.vendas.map(v=>`<tr><td>${e(v.modelo)}</td><td>${e(v.cst)}</td><td>${e(v.cfop)}</td><td class="n">${String(v.aliq).replace('.',',')}%</td><td class="n">${brl(v.vl)}</td><td class="n">${brl(v.icms)}</td><td>${v.sit==='—'?'<small>outra saída</small>':`<span class="tp ${v.sit==='Correto'?'sok':'sz'}">${e(v.sit)}</span>`}</td></tr>`).join('')}</table>`;
document.getElementById('tab').innerHTML=h;}
document.querySelectorAll('.tabs button').forEach(b=>b.onclick=()=>aba(b.dataset.t));aba('aj');
requestAnimationFrame(()=>{document.querySelectorAll('[data-w]').forEach(i=>i.style.width=i.dataset.w+'%');
document.querySelectorAll('[data-n]').forEach(b=>{const alvo=+b.dataset.n;let t0=null;const f=t=>{t0=t0||t;const p=Math.min(1,(t-t0)/900);b.textContent=Math.round(alvo*p).toLocaleString('pt-BR');if(p<1)requestAnimationFrame(f)};requestAnimationFrame(f);});});
</script></body></html>'''


# ------------------------------------------------------------------ CLI
def main_cli(argv):
    """auditoria-tributaria --fase preparar --sped arq.txt [--tabela ncm.json] --json prep.json
       auditoria-tributaria --fase concluir --entrada prep.json [--analise analise.json] [--tabela ncm.json] --json res.json [--html painel.html]
       auditoria-tributaria --fase xlsx --entrada res.json --xlsx planilha.xlsx --json ok.json"""
    def opt(nome, padrao=None):
        return argv[argv.index(nome) + 1] if nome in argv and argv.index(nome) + 1 < len(argv) else padrao
    fase, jsn = opt('--fase'), opt('--json')
    try:
        if fase == 'preparar':
            try:
                texto = open(opt('--sped'), encoding='utf-8').read()
            except UnicodeDecodeError:
                texto = open(opt('--sped'), encoding='latin-1').read()
            prep = preparar(texto, opt('--tabela'))
            if not prep['itens']:
                raise ValueError('O SPED não tem produtos no cadastro (registro 0200).')
            out = dict(prep, envio=para_analise(prep))
        elif fase == 'concluir':
            prep = json.load(open(opt('--entrada'), encoding='utf-8'))
            an = json.load(open(opt('--analise'), encoding='utf-8')) if opt('--analise') else None
            out = concluir(prep, an, opt('--tabela'))
            if opt('--html'):
                open(opt('--html'), 'w', encoding='utf-8').write(gerar_html(out))
        elif fase == 'xlsx':
            res = json.load(open(opt('--entrada'), encoding='utf-8'))
            out = {'ok': True, 'xlsx': gerar_xlsx(res, opt('--xlsx'))}
        else:
            raise ValueError('fase inválida')
    except Exception as e:  # noqa: BLE001
        out = {'erro': str(e)}
    with open(jsn, 'w', encoding='utf-8') as fh:
        json.dump(out, fh, ensure_ascii=False)
    return 0 if 'erro' not in out else 1


if __name__ == '__main__':
    sys.exit(main_cli(sys.argv[1:]))
