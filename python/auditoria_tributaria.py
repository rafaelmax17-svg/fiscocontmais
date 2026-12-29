# -*- coding: utf-8 -*-
"""Auditoria Tributária do SPED (menu Fiscal, toda a equipe) — NCM e ICMS de cada PRODUTO do SPED Fiscal, com planilha para o cliente.

Só audita: nada no SPED é alterado. Modelo aprovado pelo Rafael em 29/12/2026 (planilha com as abas Resumo, Ajustes, Todos os
produtos, Vendas, A confirmar e Regras de RO). Substitui no menu a "Auditoria do SPED Fiscal" (auditoria_sped.py), que auditava
item a item das notas; aquele arquivo continua no programa porque ncm_suspeito.py e revisao_saidas.py usam as funções dele.

  NCM      vazio, inexistente na tabela oficial ou que não combina com a descrição (ncm_descricao.py)
  ICMS     como o produto deve ser vendido em RO × como entrou (C170): S.T (Anexo VI, Parte 2), isento, base reduzida, monofásico,
           alíquotas — as tabelas de auditoria_sped.legenda + as regras que dependem da DESCRIÇÃO (_por_descricao)
  Cadastro alíquota do 0200 e CEST dos produtos de S.T
  Vendas   C190 das saídas por CST, CFOP e alíquota (a NFC-e não tem item no SPED)

Limites: só empresas de RO; períodos a partir de 02/2024 (alíquota geral de 19,5%). As regras por descrição foram lidas nos textos
consolidados da SEFIN-RO na data REVISAO: ao mudar a legislação, atualizar aqui, em st_ro_dados.py e em ricms_ro_benef.py.
"""
import json

import re
import sys
from collections import Counter, OrderedDict

import auditoria_sped as AS
import ncm_descricao as ND

REVISAO = '29/12/2026'
A12 = 'RICMS/RO, art. 12, I, "b"'
A19 = 'RICMS/RO, art. 12, I, "e"'
A25 = 'RICMS/RO, art. 12, I, "c", item 2, e § 2º'
ANEXO1_HF = 'RICMS/RO, Anexo I, Parte 2, item 15 (Tab. 1 da Parte 4)'
USO_FIM = {'556', '407', '551', '406', '553', '555', '557', '128', '126'}
COMPRA_FIM = {'101', '102', '111', '113', '116', '117', '118', '120', '121', '122', '401', '403', '651', '652', '653', '910', '151', '152', '408', '409'}
INSUMO = {'01', '02', '03', '05', '06', '10'}      # 0200 TIPO_ITEM que não é mercadoria de revenda nem produto acabado
CANC = {'02', '03', '04', '05'}
VENDA_FIM = {'101', '102', '103', '104', '105', '106', '401', '402', '403', '404', '405', '651', '652', '653', '654', '655', '656', '667', '922', '119', '120', '123'}
ESPECIE_PEIXE = re.compile(r'PIRARUCU|TAMBAQUI|PINTADO|SURUBIM|JATUARANA|MATRINCH|CURIMAT|CARANHA|PIAU\b|TAMBATINGA')
# itens vigentes do Anexo VI cujo NCM não está em st_ro_dados.py (conferidos no texto da SEFIN-RO em 29/12/2026)
ST_DIRETO = [('330610', '2002300', 'XIX', '23.0'), ('330690', '2002500', 'XIX', '25.0'), ('960321', '2005800', 'XIX', '58.0'), ('82122010', '2006400', 'XIX', '64.0'),
             ('220840', '0200400', 'III', '4.0'), ('22072', '0200400', 'III', '4.0')]
MIL = lambda n: f'{n:,.0f}'.replace(',', '.')

def _n(s):
    return AS._n(s)

def _pc(a):
    return f'{a:g}'.replace('.', ',') + '%'

def fmt_ncm(n):
    n = re.sub(r'\D', '', n or '')
    return f'{n[:4]}.{n[4:6]}.{n[6:]}' if len(n) == 8 and n.strip('0') else ('Sem NCM' if not n.strip('0') else n)

def fmt_cest(c):
    c = re.sub(r'\D', '', c or '')
    return f'{c[:2]}.{c[2:5]}.{c[5:]}' if len(c) == 7 else c

# ------------------------------------------------------------------ leitura
def ler(texto):
    emp, P, part = {}, OrderedDict(), {}
    cur, vendas, aj = None, OrderedDict(), 0.0
    for l in texto.split('\n'):
        if not l.startswith('|'):
            continue
        c = l.rstrip('\r').split('|')
        r = c[1]
        if r == '0000':
            emp = {'nome': c[6], 'cnpj': c[7], 'uf': c[9], 'ie': c[10], 'dt_ini': c[4], 'dt_fin': c[5]}
        elif r == '0005':
            emp['fantasia'] = c[2]
        elif r == '0150':
            part[c[2]] = {'nome': c[3], 'mun': c[8] if len(c) > 8 else ''}
        elif r == '0200':
            P[c[2]] = {'cod': c[2], 'desc': c[3], 'ean': c[4], 'tipo': c[7], 'ncm': re.sub(r'\D', '', c[8] if len(c) > 8 else ''),
                       'aliq': c[12] if len(c) > 12 else '', 'cest': re.sub(r'\D', '', c[13] if len(c) > 13 else ''), 'mov': []}
        elif r == 'C100':
            cur = {'es': 'E' if c[2] == '0' else 'S', 'prop': c[3] == '0', 'part': c[4], 'mod': c[5], 'ok': c[6] not in CANC, 'nf': c[8]}
        elif r[:1] in 'BD':
            cur = None
        elif r == 'C170' and cur and cur['ok'] and c[3] in P:
            P[c[3]]['mov'].append({'es': cur['es'], 'nf': cur['nf'], 'forn': (part.get(cur['part']) or {}).get('nome', ''),
                                   'uf': (part.get(cur['part']) or {}).get('mun', '')[:2], 'cst': c[10].zfill(3), 'cfop': c[11], 'vl': _n(c[7]),
                                   'bc': _n(c[13]), 'aliq': _n(c[14]), 'icms': _n(c[15])})
        elif r == 'C190' and cur and cur['ok'] and cur['es'] == 'S' and cur['mod'] in ('55', '65') and c[3][1:] in VENDA_FIM:
            v = vendas.setdefault((cur['mod'], c[2].zfill(3)[1:], c[3], _n(c[4])), [0, 0.0, 0.0])
            v[0] += 1
            v[1] += _n(c[5])
            v[2] += _n(c[7])
        elif r == 'E111' and c[2] == 'RO010011':
            aj += _n(c[4])
        elif r == '9999':
            break
    return emp, P, vendas, aj

# ------------------------------------------------------------------ como o produto é vendido em RO
def _st(cest, tab, item):
    return {'cat': 'ST', 'cst': '060', 'aliq': None, 'base': f'RICMS/RO, Anexo VI, Parte 2, Tab. {tab}, item {item}', 'cest': cest}

def _por_descricao(d, n, dt8, mov):
    """Regras em que o NCM sozinho não decide: a descrição diz qual é o produto."""
    T = lambda a, b: {'cat': 'Tributado', 'cst': '000', 'aliq': a, 'base': b, 'cest': ''}
    I = lambda b: {'cat': 'Isento', 'cst': '040', 'aliq': None, 'base': b, 'cest': ''}
    if re.search(r'^(BOTIJA|VASILHAME)', d) and n.startswith('7311'):
        return I('RICMS/RO, Anexo I, Parte 2, item 13')
    if n[:4] in ('0302', '0303', '0304'):
        if ESPECIE_PEIXE.search(d) and dt8 <= '20270731':
            return I('RICMS/RO, Anexo I, Parte 3, item 45')
        return {'cat': 'Base reduzida', 'cst': '020', 'aliq': 5.0, 'base': 'RICMS/RO, Anexo II, Parte 2, item 08 (carga de 5%)', 'cest': ''}
    if re.search(r'\bPOLPA\b', d) and n[:2] in ('08', '20', '21'):
        if re.search(r'\b(ACAI|CUPUACU)\b', d):
            return I('RICMS/RO, Anexo I, Parte 2, item 26')
        if 'ACEROLA' in d:
            return I('RICMS/RO, Anexo I, Parte 2, item 59')
        return T(19.5, A19)
    if n[:2] in ('07', '08'):
        nat = f'{A12}, item 7 (hortifrutigranjeiros em estado natural)'
        if n[:4] == '0713':
            return T(12.0, f'{A12}, item 4 (feijão)') if d.startswith('FEIJAO') or n[:6] in ('071333', '071335') else T(19.5, A19)
        if n[:4] in ('0710', '0711', '0712', '0811', '0812', '0813', '0814') or n[:6] in ('080620', '080111') or n == '08042020' or n[:6] == '080410':
            return T(19.5, A19)
        if n[:4] == '0703' and n[:6] in ('070320', '070390'):          # alho e alho-poró não estão na Tabela 1
            return T(12.0, nat + '; não consta da isenção do Anexo I')
        if n[:4] in ('0808', '0802') or n[:5] in ('08012', '08013'):   # maçã, pera, castanha, noz, amêndoa, avelã: exceção do item 05
            return T(12.0, nat + '; exceção do Anexo I, Tab. 1, item 05')
        return I(ANEXO1_HF)
    if n[:4] == '0407':
        return T(12.0, f'{A12}, item 7 (ovos)')
    if n[:4] == '1106':
        return T(12.0, f'{A12}, item 5 (farinha de mandioca)') if n == '11062000' and 'TAPIOCA' not in d else T(19.5, A19)
    if n[:4] == '1102':
        return T(12.0, f'{A12}, item 13 (fubá)') if 'FUBA' in d else T(19.5, A19)
    if n[:4] == '1701':
        ok = n in ('17019900', '17011400') and not re.search(r'REFINADO|MASCAVO|DEMERARA|CONFEIT|IMPALPAVEL|RAPADURA|ORGANICO', d)
        return T(12.0, f'{A12}, item 10 (açúcar cristal)') if ok else T(19.5, A19)
    if n == '25010020':
        return T(12.0, f'{A12}, item 6 (sal de cozinha)')
    if n[:4] == '0401' and n not in ('04011010', '04012010'):
        return T(19.5, A19)                                            # creme de leite: fora da ST e não é leite fresco
    if n[:4] == '1901':
        if n[:6] == '190120' and re.search(r'BOLO|\bPAO\b|\bPAES\b', d) and not re.search(r'PAO DE QUEIJO', d):
            return _st('1704600' if 'BOLO' in d else '1704610', 'XVII', '46.0' if 'BOLO' in d else '46.10')
        return T(19.5, A19)
    if n[:5] == '19059' and re.search(r'^(PAO|BOLO|SALG)', d) and mov and all(m['cst'][1:] == '60' and m['uf'] == '11' for m in mov):
        r = _st('', 'XVII', '44.4, Nota 1 (pão de panificadora)')
        r['panif'] = True
        return r
    if n[:4] == '0207':
        return _st('1708702', 'XVII', '87.2') if re.search(r'^(PERU|CHESTER)', d) else _st('1708700', 'XVII', '87.0')
    if n[:4] == '1601':
        return (_st('1707800', 'XVII', '78.0') if d.startswith('MORT') else _st('1707700', 'XVII', '77.0')
                if re.search(r'^(LING|SALSICHA)', d) else _st('1707600', 'XVII', '76.0'))
    if n[:4] == '2203':
        return _st('0302101', 'IV', '21.1') if re.search(r'LONG NECK|GARRAFA|\bLN\b|600 ?ML', d) else _st('0302103', 'IV', '21.3')
    if n[:5] == '02101' or n[:4] == '0209' or n == '15011000' or n == '15012000':
        return _st('1708701', 'XVII', '87.1')
    if n[:4] == '2204' and dt8 < '20260901':
        return _st('0202400', 'III', '24.0')
    if n[:4] == '2206' or n == '22089000':                              # vários CEST para o mesmo NCM: o genérico, se a descrição não diz
        return _st('0299900', 'III', '999.0')
    if n[:4] == '9619':
        if re.search(r'FRALDA|LENCO|TAPETE', d):                        # fralda saiu da ST em 01/05/2024 (Dec. 29.048/24)
            return T(19.5, A19) if dt8 >= '20240501' or 'FRALDA' not in d else _st('2004800', 'XIX', '48.0')
        return _st('2004900', 'XIX', '49.0') if re.search(r'TAMPAO|\bOB\b|O\.B', d) else _st('2005000', 'XIX', '50.0')
    if n[:4] == '7013' or n in ('40149090', '39249000', '39269040', '39241000'):    # na lista só como mamadeira, chupeta ou bico
        if 'MAMADEIRA' in d:
            return _st('2006300', 'XIX', '63.0')
        return _st('2004000', 'XIX', '40.0') if re.search(r'CHUPETA|\bBICO\b', d) else T(19.5, A19)
    for pre, cest, tab, item in ST_DIRETO:
        if n.startswith(pre):
            return _st(cest, tab, item)
    return None

def _regra(p, n, dt_ini, dt8):
    """Como o produto deve ser tributado na venda dentro de RO."""
    mov = p['mov']
    fins = {m['cfop'][1:] for m in mov}
    if p['tipo'] in ('07', '08') or (fins and fins <= USO_FIM):
        return {'cat': 'Uso e consumo', 'cst': '—', 'aliq': None, 'base': 'Não é mercadoria de venda', 'cest': ''}
    if p['tipo'] in INSUMO:
        return {'cat': 'Insumo', 'cst': '—', 'aliq': None, 'base': 'Matéria-prima ou embalagem: não é vendida', 'cest': ''}
    if p['tipo'] == '09':
        return {'cat': 'Serviço', 'cst': '—', 'aliq': None, 'base': 'Serviço', 'cest': ''}
    if not n.strip('0'):
        return {'cat': 'A definir', 'cst': '—', 'aliq': None, 'base': 'Depende do NCM', 'cest': ''}
    d = ND.limpa(p['desc'])
    r = _por_descricao(d, n, dt8, mov)
    if r:
        return r
    leg, _c, base, info = AS.legenda(n, dt8, dt_ini, p['cest'])
    if leg == 'S.T':
        m = info['st']
        base = f"RICMS/RO, Anexo VI, Parte 2, Tab. {m['tab']} (CEST {m['cest']})"
        return {'cat': 'ST', 'cst': '060', 'aliq': None, 'base': base, 'cest': re.sub(r'\D', '', m['cest'])}
    if leg == 'Monofásico':
        return {'cat': 'Monofásico', 'cst': '061', 'aliq': None, 'base': 'Convênio ICMS 199/22 (GLP e diesel) ou 15/23 (gasolina)', 'cest': '0601100' if n.startswith('271119') else ''}
    # segmentos em que só o CEST decide (autopeças, construção, elétricos, medicamentos): se comprou com ST, é do segmento
    seg = AS._st_item(n, '')[1] if any(m['cst'][1:] in ('10', '30', '60', '70') for m in mov) else None      # sem olhar o CEST do cadastro, que pode estar errado
    if seg and n[:4] not in ('1806', '1901', '2106', '2202'):
        m = seg
        return {'cat': 'ST', 'cst': '060', 'aliq': None, 'base': f"RICMS/RO, Anexo VI, Parte 2, Tab. {m['tab']} (conforme o CEST)", 'cest': '', 'segmento': True}
    cat = {'Isento': 'Isento', 'Redução de BC': 'Base reduzida', 'Diferido': 'Diferido', 'Suspenso': 'Suspenso'}.get(leg, 'Tributado')
    if cat != 'Tributado':
        b = info.get('benef') or {}
        return {'cat': cat, 'cst': {'Isento': '040', 'Base reduzida': '020', 'Diferido': '051', 'Suspenso': '050'}[cat], 'aliq': b.get('carga') or None,
                'base': base, 'cest': ''}
    a = info['aliq'][0]
    base = A25 if a == 25 else A19 if a == 19.5 else A12 if a == 12 else f'Lei 688/96, {info["aliq"][2]}'
    return {'cat': 'Tributado', 'cst': '000', 'aliq': a, 'base': base, 'cest': '', 'cond': bool(info.get('benef_cond'))}

def rotulo(r):
    c = r['cat']
    if c == 'Tributado':
        return f"Tributado {_pc(r['aliq'])} (CST 000)"
    if c == 'Base reduzida':
        return 'Base reduzida' + (f", carga {_pc(r['aliq'])}" if r['aliq'] else '') + ' (CST 020)'
    return {'ST': 'ST – já recolhido (CST 060)', 'Isento': 'Isento (CST 040)', 'Monofásico': 'Monofásico (CST 061)', 'Diferido': 'Diferido (CST 051)',
            'Suspenso': 'Suspenso (CST 050)'}.get(c, c)

NOME_CST = {'00': 'Tributado', '10': 'ST retida', '20': 'Base reduzida', '30': 'Isento com ST', '40': 'Isento', '41': 'Não tributado', '50': 'Suspenso', '51': 'Diferido',
            '60': 'ST', '61': 'Monofásico', '70': 'Base reduzida com ST', '90': 'Outras'}

def _confere(r, mov, n):
    """(ok, mensagem) — como entrou × como deve ser vendido. Sem movimento no mês: (None, '')."""
    cat, a = r['cat'], r['aliq']
    if cat == 'Uso e consumo':
        cred = sum(m['icms'] for m in mov if m['es'] == 'E' and m['cfop'][1:] not in ('551', '406'))
        return (False, 'Uso e consumo não dá crédito de ICMS: retirar o crédito.') if cred > 0.009 else (True, '')
    if cat in ('Insumo', 'Serviço'):
        return True, ''
    if not mov or cat == 'A definir':
        return None, ''
    ts = {m['cst'][1:] for m in mov}
    ruins = []
    for m in mov:
        t = m['cst'][1:]
        inter = m['cfop'][:1] in '23'
        if cat == 'ST':
            g = t in ('10', '30', '60', '70')
        elif cat == 'Isento':
            g = t == '40'
        elif cat == 'Monofásico':
            g = t in ('61', '15', '53', '02')
        elif cat == 'Base reduzida':
            g = t == '20' or (t == '00' and inter)
        elif cat in ('Diferido', 'Suspenso'):
            g = t in ('50', '51', '00', '20', '40', '41', '90')
        else:
            g = (t == '00' and (abs(m['aliq'] - a) < 0.01 or (inter and m['aliq'] in (4.0, 7.0, 12.0)))) or t == '51' or (t == '20' and (r.get('cond') or inter)) \
                or (r.get('cond') and t in ('40', '41'))
        if not g:
            ruins.append(m)
    if not ruins:
        return True, ''
    tr = {m['cst'][1:] for m in ruins}
    if cat == 'Isento':
        q = '"não tributado"' if '41' in tr else '"outras"' if '90' in tr else 'tributada' if '00' in tr else 'ST' if '60' in tr else 'outro CST'
        return False, f'Corrigir para isento: a nota entrou como {q}, mas a lei dá isenção.'
    if cat == 'ST':
        return False, 'Produto está na lista de ST. Vender com CST 060.'
    if cat == 'Tributado':
        if '40' in tr and n[:4] in ('0808', '0703'):
            return False, f"Compra de outro estado isenta está certa. Na venda, {'alho é tributado' if n[:4] == '0703' else 'maçã e pera são tributadas'} a 12%."
        if '40' in tr:
            return False, f'Não é isento. Vender tributado a {_pc(a)}.'
        if '41' in tr:
            return False, f'"Não tributado" não se aplica. Vender tributado a {_pc(a)}.'
        if '90' in tr:
            return False, f'CST 090 (outras) não define a venda. Vender tributado a {_pc(a)}.'
        if tr & {'60', '10', '30', '70'}:
            return False, f'Produto fora da lista de ST de Rondônia. Vender tributado a {_pc(a)}.'
        if '20' in tr:
            return False, f'Não há redução de base para este produto. Vender tributado a {_pc(a)}.'
        if '61' in tr:
            return False, f'Não é combustível monofásico. Vender tributado a {_pc(a)}.'
        al = max(m['aliq'] for m in ruins)
        return False, f'Alíquota correta é {_pc(a)}, não {_pc(al)}.'
    return False, f'Vender como {rotulo(r)}.'

def _confirmar(p, n, r, d):
    """Pontos que a descrição do cadastro não fecha: conferir no rótulo ou com o fornecedor."""
    o = []
    if p['ncm'].startswith('220299') and re.search(r'^IOG', d):
        o.append('Descrito como iogurte, com NCM de bebida láctea. Confirmar no rótulo: se for iogurte, o NCM é 0403.20.00. O ICMS não muda (19,5%).')
    if re.search(r'^(DOBRADINHA|BUCHO)', d) and not p['ncm'].startswith('0504'):
        o.append('Se for bucho (estômago), o NCM é 0504.00.11, que não consta da lista de ST. Confirmar com o frigorífico.')
    if re.search(r'^PAO (DE )?QUEIJO', d) and n.startswith('1901'):
        o.append('Massa pronta de pão de queijo. Confirmar com o fornecedor se entra na ST (CEST 17.046.15).')
    if d.startswith('SAL ROSA') and n != '25010020':
        o.append('Confirmar se é sal de mesa. Se for, o NCM é 2501.00.20 e a alíquota é 12% (sal de cozinha).')
    if d.startswith('ACUCAR') and r['aliq'] == 12 and 'CRISTAL' not in d:
        o.append('Alíquota de 12% vale para açúcar cristal. Confirmar no rótulo que não é refinado.')
    if n[:4] in ('0302', '0303') and r['cat'] == 'Isento' and not p['ncm'].strip('0'):
        o.append('NCM indicado para peixe fresco. Se for congelado, usar o NCM da posição 0303. A isenção exige peixe criado em cativeiro.')
    if n == '33074100' and 'REPEL' in d:
        o.append('NCM é de incenso (25%). Se o rótulo tiver registro de repelente de insetos, o NCM passa para 3808 e a alíquota para 19,5%.')
    if re.search(r'^FEIJAO DE CORDA|\bFAVA\b', d):
        o.append('Se vendido verde (na vagem), o NCM é da posição 0708.')
    if n == '31010000':
        o.append('Se for esterco animal para uso agropecuário, há isenção (Anexo I, Parte 3, item 18).')
    if not n.strip('0') or (not ND.familia(p['desc']) and not p['ncm'].strip('0')):
        o.append('Cadastrado sem NCM, e a descrição não basta para indicar o código. Conferir a nota de compra ou a embalagem.')
    if r.get('panif'):
        o.append('Mantido como ST porque a nota do item 44.4 considera já tributado o pão feito por panificadora. Confirmar se o fabricante é panificadora.')
    if r.get('segmento'):
        o.append('Comprado com ST. Confirmar o CEST: a ST só vale se a peça for do segmento da lista (autopeças, construção, elétricos ou medicamentos).')
    if p['tipo'] == '07' and n[:2].isdigit() and 2 <= int(n[:2]) <= 21 and any(m['cfop'][1:] in ('556', '407') for m in p['mov']) and ND.familia(p['desc']) \
            and re.search(r'CONSERVA|EXTRATO|MOLHO|BISC', d):
        o.append('Lançado como uso e consumo, mas parece produto de revenda. Conferir.')
    return ' '.join(o)

# ------------------------------------------------------------------ auditoria
def _com_ia(cf, p, ia, tabela):
    """Junta a análise de NCM pela IA (função auditoriaNcm na nuvem) às regras por família (ncm_descricao): a regra local, quando
    reconhece o produto, vale; a IA cobre o que as regras não reconhecem e sugere o NCM de quem está sem NCM.
    Devolve (cf, obs extra)."""
    if not ia:
        return cf, ''
    sug = re.sub(r'\D', '', ia.get('ncm') or '')
    if sug and (len(sug) != 8 or (tabela and sug not in tabela)):
        sug = ''
    alta = ia.get('conf') == 'alta'
    mot = str(ia.get('motivo') or '').strip().rstrip('.')
    obs = str(ia.get('confirmar') or '').strip()
    atual = re.sub(r'\D', '', p['ncm'] or '')
    if cf.get('vazio') or cf['motivo'] == 'NCM não existe na tabela oficial':
        if not cf['sug'] and sug:
            cf = dict(cf, sug=sug)
    elif cf['ok'] and sug and sug != atual:
        if alta:
            cf = {'ok': False, 'sug': sug, 'motivo': mot or 'O NCM do cadastro não corresponde ao produto', 'trocado': bool(ia.get('trocado')) and ND.macro(sug) != ND.macro(atual)}
        elif not obs:
            obs = f'Pela descrição, o NCM pode ser {fmt_ncm(sug)}' + (f': {mot[0].lower() + mot[1:]}' if mot else '') + '. Confirmar no rótulo antes de trocar.'
    if obs and not obs.endswith('.'):
        obs += '.'
    return cf, obs


def preparar(texto, tabela=None):
    """O que vai para a análise de NCM na nuvem: só descrição e NCM (+ descrição oficial do NCM). Nada de nome, CNPJ, IE,
    fornecedor ou nota."""
    emp, P, _v, _a = ler(texto)
    if not emp:
        raise ValueError('O arquivo não é um SPED Fiscal (EFD ICMS/IPI).')
    out = []
    for p in P.values():
        if p['tipo'] == '09' or len((p['desc'] or '').strip()) < 3:
            continue
        n = re.sub(r'\D', '', p['ncm'] or '')
        n = n if n.strip('0') else ''
        out.append({'i': len(out), 'cod': p['cod'], 'd': re.sub(r'\d{9,}', '', p['desc'])[:120], 'n': n, 'nd': _desc_ncm(n, tabela)})
    return out


def _desc_ncm(n, tabela):
    """Descrição do NCM com a posição (o subitem sozinho costuma ser só "Outros")."""
    if not n or not tabela or n not in tabela:
        return ''
    import consulta_ncm as CN
    try:
        h = [x['descricao'].rstrip(':') for x in CN.hierarquia(n, tabela) if x['nivel'] != 'Capítulo']
    except Exception:  # noqa: BLE001
        h = [CN._limpa(tabela.get(n, ''))]
    pos = h[0] if h else ''
    folha = h[-1] if h else ''
    return (pos if folha in ('Outros', 'Outras', pos) else f'{pos} › {folha}')[:100]


def analisar(texto, tabela=None, ia=None):
    emp, P, vendas, aj = ler(texto)
    if not emp:
        raise ValueError('O arquivo não é um SPED Fiscal (EFD ICMS/IPI).')
    if emp['uf'] != 'RO':
        raise ValueError(f"Esta auditoria usa o RICMS de Rondônia, e a empresa do arquivo é de {emp['uf'] or 'outro estado'}.")
    dt = emp['dt_ini']
    dt8 = dt[4:] + dt[2:4] + dt[:2]
    if dt8 < '20240201':
        raise ValueError('A auditoria vale para períodos a partir de fevereiro de 2024, quando a alíquota geral de 19,5% já estava em vigor.')
    if not P:
        raise ValueError('O SPED não tem produtos cadastrados (registro 0200).')
    linhas = []
    for p in P.values():
        if p['tipo'] == '09':
            continue
        cf = ND.conferir(p['desc'], p['ncm'], tabela)
        cf, obs_ia = _com_ia(cf, p, (ia or {}).get(p['cod']), tabela)
        n = cf['sug'] or ('' if cf.get('vazio') else p['ncm'])
        # preferir compras; sem compra no mês, usa os outros movimentos
        com = [m for m in p['mov'] if m['es'] == 'E' and m['cfop'][1:] in COMPRA_FIM | USO_FIM]
        mov = com or p['mov']
        q = dict(p, mov=mov)
        r = _regra(q, n, dt, dt8)
        ok, msg = _confere(r, mov, n)
        d = ND.limpa(p['desc'])
        # NCM de outro tipo de produto, mas a tributação da nota é a do produto descrito: só o NCM está errado
        trocado = cf['trocado'] and not cf.get('vazio')
        if trocado and ok:
            r0 = _regra(q, p['ncm'], dt, dt8)
            if _confere(r0, mov, p['ncm'])[0] is False:
                trocado = False
        if r['cat'] in ('Uso e consumo', 'Insumo'):
            trocado = False
        cad = _n(p['aliq'])
        if r['cat'] in ('Uso e consumo', 'Insumo', 'A definir'):
            cok = '—'
        elif not cad:
            cok = 'Não informada'
        elif r['cat'] == 'Tributado':
            cok = 'Correta' if abs(cad - r['aliq']) < 0.01 else 'Corrigir'
        else:
            cok = 'Corrigir' if cad in (17.0, 17.5) else 'Correta'
        # CEST de ST: aceita qualquer CEST vigente da lista que cubra o NCM (há vários por tamanho de embalagem)
        cest = r['cest']
        if cest and p['cest'] != cest and p['cest'] and _cest_cobre(p['cest'], n) and not _cest_por_desc(n):
            cest = p['cest']
        at = []
        for k in sorted({(m['cst'], m['aliq'] if m['cst'][1:] == '00' else 0) for m in mov}):
            t = NOME_CST.get(k[0][1:], 'CST') + (f' {_pc(k[1])}' if k[0][1:] == '00' else '') + f' (CST {k[0]})'
            if t not in at:
                at.append(t)
        linhas.append({'cod': p['cod'], 'ean': p['ean'], 'desc': p['desc'], 'ncm': p['ncm'], 'novo': n, 'ncmok': cf['ok'], 'mot': cf['motivo'], 'cest': p['cest'], 'cestn': cest,
                       'atual': ' / '.join(at) or 'Sem compra no mês', 'cat': r['cat'], 'regra': rotulo(r), 'aliq': r['aliq'] if r['cat'] == 'Tributado' else None, 'ok': ok, 'msg': msg,
                       'base': r['base'], 'cad': cad, 'cok': cok, 'vl': round(sum(m['vl'] for m in mov if m['es'] == 'E'), 2), 'trocado': trocado,
                       'nf': sorted({(m['nf'], m['forn']) for m in mov if m['es'] == 'E'}) if trocado else [],
                       'obs': ' '.join(x for x in (_confirmar(q, n, r, d), obs_ia) if x)})
    return {'emp': emp, 'linhas': linhas, 'vendas': _vendas(vendas, linhas, dt8), 'e111': aj}

def _cest_por_desc(n):
    return n[:4] in ('0207', '1601', '2203', '0209') or n[:5] == '02101'

def _cest_cobre(cest, n):
    import st_entrada_ro as SE
    r = SE._lista()[1].get(cest)
    return bool(r) and any(n.startswith(x) for x in r['ncm'])

def tipo_ajuste(l):
    if l['trocado']:
        return 'Produto trocado'
    a, b = not l['ncmok'], l['ok'] is False
    return 'NCM e ICMS' if a and b else 'NCM' if a else 'ICMS' if b else ''

def texto_ajuste(l):
    mot = l['mot'] + '.' if l['mot'] else ''
    if l['trocado']:
        nfs = ', '.join(f'{a} ({b[:28].strip()})' for a, b in l['nf'][:3])
        mot += f" O item da NF {nfs} parece ser outro produto lançado neste código: conferir a nota." if nfs else ' Conferir a nota de compra.'
    return (mot + ' ' + l['msg']).strip()

INTERNAS = (9.0, 12.0, 17.0, 19.5, 25.0, 26.0, 27.0, 34.0, 36.0, 37.0, 39.0)

def _vendas(v, linhas, dt8):
    pomar = any(l['novo'][:4] in ('0808', '0703') for l in linhas)
    out = []
    for (mod, t, cf, al), (n, vl, im) in v.items():
        ref, txt, sit = None, '', 'Correto'
        fora = cf[:1] != '5'
        if t == '00' and al == 0:
            ref, txt = 19.5, 'Venda tributada com alíquota zerada. Localizar os produtos no sistema de vendas e informar a alíquota.'
        elif t == '00' and not fora and al not in INTERNAS:
            if al == 4:
                ref, txt = 19.5, 'A alíquota de 4% só existe na compra ou venda de importado entre estados. Na venda dentro de Rondônia, usar a alíquota do produto.'
            elif al == 7:
                ref, txt = 12.0, ('Rondônia não tem alíquota interna de 7%.' + (' Provável maçã, pera ou alho. Na venda, usar 12%.' if pomar else ' Usar a alíquota do produto.'))
                ref = 12.0 if pomar else 19.5
            else:
                ref, txt = 19.5, 'Alíquota não existe em Rondônia. A geral é 19,5%.'
        elif t == '00' and fora and al not in (4.0, 7.0, 12.0):
            sit, txt = 'Conferir', 'Venda para outro estado: as alíquotas são 4%, 7% ou 12%.'
        elif t == '90':
            sit = 'Conferir'
            if al:
                txt = 'CST 090 com imposto destacado. Se a venda é tributada, o CST é 000.'
            else:
                ref, txt = 19.5, 'CST 090 (outras) sem imposto na venda. Definir se é tributado, isento ou ST.'
        elif t == '41':
            sit, txt = 'Conferir', 'CST 041 (não tributado) na venda. Conferir se o produto é isento (040) ou tributado (000).'
        else:
            txt = {'40': 'Isento.', '60': 'ST já recolhido.', '61': 'Combustível com ICMS monofásico.', '20': 'Base reduzida.', '10': 'ST retida pela empresa.',
                   '51': 'Diferido.', '50': 'Suspenso.'}.get(t, 'Alíquota existente em Rondônia.' if not fora else 'Alíquota interestadual.')
        if ref:
            sit = 'Conferir'
        out.append({'mod': {'65': 'NFC-e', '55': 'NF-e'}[mod], 'cst': '0' + t, 'cfop': cf, 'aliq': al, 'n': n, 'vl': round(vl, 2), 'icms': round(im, 2), 'ref': ref, 'sit': sit, 'txt': txt})
    out.sort(key=lambda x: (x['sit'] == 'Correto', -x['vl']))
    return out

def resumo(res):
    ls = res['linhas']
    aj = [l for l in ls if tipo_ajuste(l)]
    return {'empresa': res['emp']['nome'], 'cnpj': res['emp']['cnpj'], 'periodo': f"{res['emp']['dt_ini'][2:4]}/{res['emp']['dt_ini'][4:]}", 'produtos': len(ls),
            'ncm': sum(not l['ncmok'] for l in ls), 'icms': sum(l['ok'] is False for l in ls), 'ajustes': len(aj), 'corretos': len(ls) - len(aj),
            'trocados': sum(l['trocado'] for l in ls), 'cadastro': sum(l['cok'] == 'Corrigir' for l in ls), 'confirmar': sum(bool(l['obs']) for l in ls),
            'zerada': round(sum(v['vl'] for v in res['vendas'] if v['cst'] == '000' and v['aliq'] == 0), 2)}

from auditoria_tributaria_saida import gerar_html, gerar_xlsx  # noqa: E402  (planilha e painel)

def main_cli(argv):
    """auditoria-tributaria --sped arq.txt [--tabela ncm.json] [--ia ia.json] --json saida.json [--html arq.html] [--xlsx arq.xlsx]
       auditoria-tributaria --fase preparar --sped arq.txt [--tabela ncm.json] --json envio.json   (descrição + NCM para a IA)
       ia.json = {código do produto: {ncm, conf, trocado, motivo, confirmar}} devolvido pela função auditoriaNcm"""
    def opt(n):
        return argv[argv.index(n) + 1] if n in argv and argv.index(n) + 1 < len(argv) else None
    from fiscal_core import _read_text
    import consulta_ncm as CN
    try:
        texto = _read_text(opt('--sped'))
        if '|0000|' not in texto[:2000]:
            raise ValueError('O arquivo não é um SPED Fiscal (EFD ICMS/IPI).')
        if re.match(r'\s*\|0000\|\d{3}\|\d\|\d?\|', texto) and '|C100|' not in texto and '|A001|' in texto:
            raise ValueError('Este arquivo é da EFD-Contribuições. Selecione o SPED Fiscal.')
        tab, _fonte = CN._tabela(opt('--tabela'))
        if opt('--fase') == 'preparar':
            out = {'envio': preparar(texto, tab or None)}
            with open(opt('--json'), 'w', encoding='utf-8') as fh:
                json.dump(out, fh, ensure_ascii=False)
            return 0
        ia = None
        if opt('--ia'):
            with open(opt('--ia'), encoding='utf-8') as fh:
                ia = json.load(fh)
        res = analisar(texto, tab or None, ia)
        if opt('--html'):
            with open(opt('--html'), 'w', encoding='utf-8') as fh:
                fh.write(gerar_html(res))
        if opt('--xlsx'):
            gerar_xlsx(res, opt('--xlsx'))
        out = resumo(res)
    except Exception as ex:  # noqa: BLE001
        out = {'erro': str(ex)}
    if opt('--json'):
        with open(opt('--json'), 'w', encoding='utf-8') as fh:
            json.dump(out, fh, ensure_ascii=False)
    else:
        print(json.dumps(out, ensure_ascii=False))
    return 0

if __name__ == '__main__':
    sys.exit(main_cli(sys.argv[1:]))
