# -*- coding: utf-8 -*-
"""Planejamento Tributário — cenário atual × Reforma Tributária (módulo restrito ao Admin).

Lê os arquivos de UMA empresa e monta:
  • a carga sobre o consumo hoje (ICMS + PIS/COFINS, ou DAS no Simples) e ano a ano na transição (2026 a 2033);
  • os benefícios em uso — ICMS (C190/C850/C490 e E111 do SPED Fiscal), PIS/COFINS (EFD-Contribuições: monofásico,
    alíquota zero, monofásico pago como tributado, redução linear da LC 224) — e os que a empresa terá no IBS/CBS
    (enquadramento do produto pelo NCM, mesmas regras da Apuração Assistida: beneficios_rtc.classifica);
  • Lucro Presumido × Lucro Real (IRPJ, CSLL e PIS/COFINS), com o lucro da ECD (I355) ou da ECF (L300 e LALUR M300/M350).
Saídas: o painel técnico (HTML animado, para o escritório) e a apresentação para o cliente (3 telas 16:9, HTML animado
ou PDF), com as recomendações que o Admin revisa antes de exportar. Nenhuma informação sai do computador.

Fontes legais usadas nos cálculos (texto em vigor em 12/2026; revogados e redações anteriores fora):
  • LC 214/2025 — IBS/CBS: reduções por produto (arts. 125, 133, 135, 136, 138, 147, 148 e anexos), crédito amplo
    (art. 47), Imposto Seletivo (art. 409 e Anexo XVII; lista de NCM da Calculadora oficial da RFB), transição (arts. 343 e ss.).
  • Resolução do Senado nº 61/2026 (DOU 11/12/2026) — alíquota de referência da CBS para 2027: 10,5%; em 2027 e 2028 a
    CBS é cobrada com 0,1 ponto a menos (10,4%) e o IBS a 0,1% (0,05% UF + 0,05% município).
  • EC 132/2023 — ICMS reduzido a 90%, 80%, 70% e 60% em 2029, 2030, 2031 e 2032 e extinto em 2033.
  • Lei 9.249/1995, art. 15, e Lei 9.430/1996 — presunção do IRPJ/CSLL; LC 224/2025, art. 4º, §§ 4º, VII, e 5º —
    acréscimo de 10% nos percentuais de presunção sobre a receita que exceder R$ 5 milhões no ano (há decisões
    judiciais contra; o cálculo mostra com e sem).
  • Leis 10.637/2002 e 10.833/2003 — PIS/COFINS não cumulativos (1,65% + 7,6%); Lei 9.718/1998 — cumulativos (0,65% + 3%).
O IBS de 2029 em diante ainda não tem alíquota fixada: é PARÂMETRO (estimativa ajustável na tela).
"""
import os
import re
import sys
import json
import html as _h
import unicodedata
from collections import defaultdict

ANOS = list(range(2026, 2034))
CBS = {2026: 0.0, 2027: 10.4, 2028: 10.4}            # 2026: 0,9% de teste, compensado (sem custo)
IBS_TESTE = {2027: 0.1, 2028: 0.1}
ICMS_FATOR = {2026: 1, 2027: 1, 2028: 1, 2029: .9, 2030: .8, 2031: .7, 2032: .6, 2033: 0}
IBS_PARTE = {2029: .1, 2030: .2, 2031: .3, 2032: .4, 2033: 1}
CBS_REF = 10.5
PRESUNCAO = {'comercio': ('Comércio / indústria', 8.0, 12.0), 'servicos': ('Prestação de serviços', 32.0, 32.0),
             'transporte': ('Transporte de cargas', 8.0, 12.0), 'combustiveis': ('Revenda de combustíveis', 1.6, 12.0),
             'transp_pass': ('Transporte de passageiros', 16.0, 12.0)}
ALIQ_MODAL = {'RO': 19.5}
LIMITE_LC224 = 5_000_000.0

PARAM_PADRAO = {'regime': 'auto', 'atividade': 'comercio', 'ibs': 17.5, 'pct_simples': 0.0, 'outras_desp': 0.0,
                'lc224': True, 'recs': None, 'base_lucro': 'auto'}


# ------------------------------------------------------------------ utilidades
def _n(s):
    s = str(s or '').strip()
    if not s:
        return 0.0
    try:
        return float(s.replace('.', '').replace(',', '.')) if ',' in s else float(s)
    except ValueError:
        return 0.0


def _ler(path):
    for enc in ('utf-8', 'latin-1'):
        try:
            with open(path, 'r', encoding=enc) as fh:
                return fh.read().splitlines()
        except UnicodeDecodeError:
            continue
    return []


def _sem_acento(s):
    return ''.join(c for c in unicodedata.normalize('NFD', str(s or '').upper()) if unicodedata.category(c) != 'Mn')


def _comp(dt):            # 'DDMMAAAA' -> 'AAAA-MM'
    d = re.sub(r'\D', '', dt or '')
    return f'{d[4:8]}-{d[2:4]}' if len(d) == 8 else ''


def _so(s):
    return re.sub(r'\D', '', str(s or ''))


def tipo_arquivo(path):
    if path.lower().endswith('.pdf'):
        try:
            import pdfplumber
            with pdfplumber.open(path) as pdf:
                txt = _sem_acento(' '.join((pg.extract_text() or '') for pg in pdf.pages[:2]))
        except Exception:  # noqa: BLE001
            return 'simples'
        if re.search(r'PGDAS|SIMPLES NACIONAL|\(RPA\)|RBT12', txt):
            return 'simples'
        if 'BALANCETE' in txt:
            return 'balancete'
        return 'simples'
    try:
        with open(path, 'rb') as fh:
            ini = fh.read(4000).decode('latin-1', 'ignore')
    except OSError:
        return ''
    ln = next((l for l in ini.splitlines() if l.startswith('|0000|')), '')
    c = ln.split('|')
    if len(c) < 6:
        return ''
    if c[2].upper() == 'LECD':
        return 'ecd'
    if c[2].upper() == 'LECF':
        return 'ecf'
    if re.fullmatch(r'\d{8}', c[4] or '') and re.fullmatch(r'\d{8}', c[5] or ''):
        return 'fiscal'
    if len(c) > 7 and re.fullmatch(r'\d{8}', c[6] or '') and re.fullmatch(r'\d{8}', c[7] or ''):
        return 'efdc'
    return ''


# ------------------------------------------------------------------ leitura: SPED Fiscal
def ler_fiscal(path):
    import evolucao_tributaria as et
    m = et.ler_sped(path)
    cab = m['cab']
    uf = (cab.get('uf') or '').upper()
    prod, it_sai, it_ent = {}, defaultdict(float), defaultdict(float)
    benef = {'reducao': [0.0, 0.0], 'isencao': [0.0, 0.0], 'diferimento': [0.0, 0.0]}    # [base, valor]
    canc = False
    ind = ''
    for ln in _ler(path):
        c = ln.split('|')
        if len(c) < 4:
            continue
        r = c[1]
        if r == '0200' and len(c) > 8:
            prod[c[2]] = (_so(c[8]), c[3].strip())
        elif r == 'C100' and len(c) > 6:
            ind, canc = c[2], c[6] in ('02', '03', '04', '05')
        elif r == 'C170' and not canc and len(c) > 11:
            v = _n(c[7]) - _n(c[8])
            s, g = et.classifica_cfop(c[11])
            if s == 'saida' and g == 'venda':
                it_sai[c[3]] += v
            elif s == 'entrada' and g == 'compra':
                it_ent[c[3]] += v
        elif r == 'C425' and len(c) > 5:
            it_sai[c[2]] += _n(c[5])
        elif r in ('C190', 'C850', 'C490') and not (r == 'C190' and canc) and len(c) > 5:
            cst, cfop, aliq, vopr = c[2].strip(), c[3].strip(), _n(c[4]), _n(c[5])
            s, g = et.classifica_cfop(cfop)
            if s != 'saida' or g != 'venda':
                continue
            f = cst[-2:]
            if f in ('20', '70') and r == 'C190' and len(c) > 10:
                red = _n(c[10])
                benef['reducao'][0] += red
                benef['reducao'][1] += red * aliq / 100
            elif f == '40':
                benef['isencao'][0] += vopr
                benef['isencao'][1] += vopr * ALIQ_MODAL.get(uf, 18.0) / 100
            elif f == '51':
                benef['diferimento'][0] += vopr
    tab, _ = et._descricoes(uf)
    e111 = defaultdict(float)
    for a in m['ajustes']:
        if a['reg'] != 'E111':
            continue
        ca = et._classifica_ajuste(a, tab)
        if ca['beneficio'] and ca.get('sinal', 1) and a['valor']:
            e111[(ca['titulo'] or a['cod'])[:90]] += a['valor']

    def por_ncm(itens):
        out = {}
        for cod, v in itens.items():
            ncm, desc = prod.get(cod, ('', ''))
            o = out.setdefault(ncm or '-', {'v': 0.0, 'd': desc})
            o['v'] += v
            if not o['d']:
                o['d'] = desc
        return out
    obrig = sum(o['valor'] for o in m['obrig'])
    e110 = m['e110'] or {}
    st_rec = sum(v.get('recolher', 0) for k, v in m['st'].items())
    return {'tipo': 'fiscal', 'arquivo': os.path.basename(path), 'comp': _comp(cab.get('dt_ini')),
            'nome': cab.get('nome', ''), 'cnpj': cab.get('cnpj', ''), 'uf': uf,
            'venda': m['fat']['venda'], 'devol_venda': m['ent']['devol_venda'],
            'compra': m['ent']['compra'], 'devol_compra': m['fat']['devol_compra'], 'frete': m['ent']['frete'],
            'energia': m['ent']['energia_com'], 'uso_ativo': m['ent']['uso_ativo'],
            'icms': obrig if obrig else e110.get('recolher', 0.0) + st_rec,
            'icms_origem': 'E116/E250' if obrig else 'E110/E210',
            'sai_ncm': por_ncm(it_sai), 'ent_ncm': por_ncm(it_ent),
            'benef': benef, 'e111': dict(e111)}


# ------------------------------------------------------------------ leitura: EFD-Contribuições
def ler_efdc(path):
    import efd_contribuicoes as ec
    d = ec.parse_efd_contribuicoes(path)
    prod, sai, ent = {}, defaultdict(float), defaultdict(float)
    sai_ncm_c180, ent_ncm_c190 = defaultdict(float), defaultdict(float)
    regime = ''
    ind, canc = '', False
    for ln in _ler(path):
        c = ln.split('|')
        if len(c) < 4:
            continue
        r = c[1]
        if r == '0110':
            regime = c[2]
        elif r == '0200' and len(c) > 8:
            prod[c[2]] = (_so(c[8]), c[3].strip())
        elif r == 'C100' and len(c) > 6:
            ind, canc = c[2], c[6] in ('02', '03', '04', '05')
        elif r == 'C170' and not canc and len(c) > 11:
            v = _n(c[7]) - _n(c[8])
            cf = c[11].strip()
            if ind == '1' and cf[:1] in '567':
                sai[c[3]] += v
            elif ind == '0' and cf[:1] in '123':
                ent[c[3]] += v
        elif r == 'C180' and len(c) > 8:
            sai_ncm_c180[(_so(c[6]), c[5])] += _n(c[8])
        elif r == 'C190' and len(c) > 8:
            ent_ncm_c190[(_so(c[6]), c[5])] += _n(c[8])

    def por_ncm(itens, extra):
        out = {}
        for cod, v in itens.items():
            ncm, desc = prod.get(cod, ('', ''))
            o = out.setdefault(ncm or '-', {'v': 0.0, 'd': desc})
            o['v'] += v
        for (ncm, cod), v in extra.items():
            o = out.setdefault(ncm or prod.get(cod, ('-', ''))[0] or '-', {'v': 0.0, 'd': prod.get(cod, ('', ''))[1]})
            o['v'] += v
        return out

    def rec(t):
        c = d[t].get('consolidacao') or {}
        return c.get('total_a_recolher', 0.0) if isinstance(c, dict) else 0.0
    nt = defaultdict(float)
    for x in d['pis'].get('nao_tributada_cst') or []:
        nt[x['cst']] += x['valor']
    emp = d.get('empresa') or {}
    return {'tipo': 'efdc', 'arquivo': os.path.basename(path), 'comp': _comp_br(emp.get('periodo_ini', '')),
            'nome': emp.get('nome', ''), 'cnpj': emp.get('cnpj', ''), 'regime': regime,
            'receita': (d.get('receita_bruta') or {}).get('valor', 0.0), 'pis': rec('pis'), 'cofins': rec('cofins'),
            'nao_trib': dict(nt), 'sai_ncm': por_ncm(sai, sai_ncm_c180), 'ent_ncm': por_ncm(ent, ent_ncm_c190)}


def _comp_br(s):          # 'DD/MM/AAAA' -> 'AAAA-MM'
    m = re.match(r'(\d{2})/(\d{2})/(\d{4})', s or '')
    return f'{m.group(3)}-{m.group(2)}' if m else ''


# ------------------------------------------------------------------ leitura: ECD (lucro e DRE pelos saldos antes do encerramento)
RX_IRCS = re.compile(r'IMPOSTO DE RENDA|\bIRPJ\b|CONTRIBUICAO SOCIAL|\bCSLL\b|PROVISAO P(ARA|\/) ?(O )?I\.?R')
RX_DED = re.compile(r'DEVOLU|CANCELAMENT|ABATIMENT|\bICMS\b|\bPIS\b|\bCOFINS\b|SIMPLES NACIONAL|\bISSQN?\b|DEDUC|\bIPI\b|'
                    r'IMPOSTOS? (E CONTRIBUICOES )?(INCIDENTES )?SOBRE (AS )?(VENDAS|RECEITA|FATURAMENTO)|TRIBUTOS SOBRE (VENDAS|RECEITA)')
RX_CUSTO = re.compile(r'CUSTO|\bCMV\b|\bCPV\b|\bCSP\b|MERCADORIAS? VENDIDAS|PRODUTOS VENDIDOS')
RX_REC = re.compile(r'RECEITA|VENDA|FATURAMENTO|PRESTACAO DE SERVIC')
RX_REC_FORA = re.compile(r'FINANCEIR|OUTRAS RECEITAS|NAO OPERACION|JUROS|DESCONTOS? OBTIDOS|RENDIMENTO|ALUGU')


def ler_ecd(path):
    contas, saldo = {}, defaultdict(float)
    dt_ini = dt_fin = nome = ''
    for ln in _ler(path):
        c = ln.split('|')
        if len(c) < 4:
            continue
        r = c[1]
        if r == '0000' and len(c) > 6:
            dt_ini, dt_fin, nome = c[3], c[4], c[5].strip()
        elif r == 'I050' and len(c) > 8:
            contas[c[6]] = (c[3], c[4], c[8].strip())
        elif r == 'I355' and len(c) > 5:
            v = _n(c[4])
            saldo[c[2]] += v if c[5].upper() == 'C' else -v
    dre = {'receita_bruta': 0.0, 'outras_receitas': 0.0, 'deducoes': 0.0, 'custos': 0.0, 'despesas': 0.0, 'ircs': 0.0}
    for cod, s in saldo.items():
        nm = _sem_acento(contas.get(cod, ('', '', ''))[2])
        if s > 0:
            if RX_REC.search(nm) and not RX_REC_FORA.search(nm):
                dre['receita_bruta'] += s
            else:
                dre['outras_receitas'] += s
        elif s < 0:
            v = -s
            if RX_IRCS.search(nm):
                dre['ircs'] += v
            elif RX_DED.search(nm):
                dre['deducoes'] += v
            elif RX_CUSTO.search(nm):
                dre['custos'] += v
            else:
                dre['despesas'] += v
    dre['lucro_antes'] = dre['receita_bruta'] + dre['outras_receitas'] - dre['deducoes'] - dre['custos'] - dre['despesas']
    dre['lucro_liquido'] = dre['lucro_antes'] - dre['ircs']
    return {'tipo': 'ecd', 'arquivo': os.path.basename(path), 'ano': dt_fin[4:8], 'dt_ini': dt_ini, 'dt_fin': dt_fin,
            'nome': nome, 'contas_resultado': len(saldo), 'dre': dre}


# ------------------------------------------------------------------ leitura: balancete do Domínio (PDF, mesmo leitor do módulo Contábil)
def _data_br(s):
    m = re.match(r'(\d{2})/(\d{2})/(\d{4})', s or '')
    return (int(m.group(3)), int(m.group(2))) if m else None


def ler_balancete(path):
    import balancete_core as bc
    d = bc.parse_balancete(path)
    md, dre = d.get('empresa') or {}, d.get('dre') or {}
    ircs = 0.0
    ant_res = 0.0
    for c in d.get('todas') or []:
        if c.get('sintetica') or c.get('grupo') not in ('RESULTADO_DESP', 'RESULTADO_REC'):
            continue
        ant_res += abs(c.get('saldo_anterior') or 0.0)
        if c['grupo'] == 'RESULTADO_DESP' and RX_IRCS.search(_sem_acento(c.get('descricao'))):
            ircs += (c.get('saldo_atual') or 0.0) or max(0.0, (c.get('debito') or 0.0) - (c.get('credito') or 0.0))
    ini, fim = _data_br(md.get('periodo_ini')), _data_br(md.get('periodo_fim'))
    # meses que o resultado acumula: contas de resultado com saldo anterior = acumulado desde janeiro
    if fim and ant_res > 0.01:
        meses = fim[1]
        desde = f'jan/{fim[0]}'
    elif ini and fim:
        meses = max(1, (fim[0] - ini[0]) * 12 + fim[1] - ini[1] + 1)
        desde = f'{_MESES[ini[1] - 1]}/{ini[0]}'
    else:
        meses, desde = 12, ''
    rotulo = f'{desde} a {_MESES[fim[1] - 1]}/{fim[0]}' if fim and desde else (md.get('periodo') or '')
    resultado = dre.get('resultado', 0.0)
    return {'tipo': 'balancete', 'arquivo': os.path.basename(path), 'nome': md.get('empresa') or '', 'periodo': rotulo, 'meses': meses,
            'ano': str(fim[0]) if fim else '', 'fim': f'{fim[0]}-{fim[1]:02d}' if fim else '',
            'dre': {'receita_bruta': dre.get('receita_bruta', 0.0), 'deducoes': dre.get('deducoes', 0.0), 'custos': dre.get('cmv', 0.0),
                    'despesas': max(0.0, (dre.get('despesa_total') or 0.0) - (dre.get('cmv') or 0.0) - ircs),
                    'ircs': ircs, 'lucro_liquido': resultado, 'lucro_antes': resultado + ircs},
            'avisos': list(d.get('avisos') or [])}


_MESES = ['jan', 'fev', 'mar', 'abr', 'mai', 'jun', 'jul', 'ago', 'set', 'out', 'nov', 'dez']


# ------------------------------------------------------------------ leitura: ECF (forma de tributação, lucro antes do IR e LALUR)
RX_L300_ANTES = re.compile(r'ANTES D[AO]S? (PROVIS|IMPOSTO|IR\b|IRPJ|CONTRIBUI|TRIBUT)|RESULTADO ANTES|LUCRO ANTES')
FORMA_TRIB = {'1': 'real', '2': 'real', '3': 'presumido', '4': 'presumido', '5': 'presumido', '6': 'arbitrado', '7': 'presumido',
              '8': 'imune', '9': 'isenta'}


def ler_ecf(path):
    out = {'tipo': 'ecf', 'arquivo': os.path.basename(path), 'forma': '', 'ano': '', 'lucro_antes': None,
           'ad_ir': 0.0, 'ex_ir': 0.0, 'ad_cs': 0.0, 'ex_cs': 0.0, 'nome': ''}
    for ln in _ler(path):
        c = ln.split('|')
        if len(c) < 4:
            continue
        r = c[1]
        if r == '0000' and len(c) > 11:
            out['nome'] = c[5].strip() if len(c) > 5 else ''
            out['ano'] = (c[10] if len(c) > 10 else '')[4:8]
        elif r == '0010' and len(c) > 5:
            out['forma'] = FORMA_TRIB.get(c[5].strip(), '')
        elif r == 'L300' and len(c) > 9 and out['lucro_antes'] is None:
            if RX_L300_ANTES.search(_sem_acento(c[3])):
                v = _n(c[8])
                out['lucro_antes'] = -v if c[9].upper() == 'D' else v
        elif r in ('M300', 'M350') and len(c) > 6:
            t, v = c[4].upper(), _n(c[6])
            k = 'ir' if r == 'M300' else 'cs'
            if t == 'A':
                out['ad_' + k] += v
            elif t == 'E':
                out['ex_' + k] += v
    return out


# ------------------------------------------------------------------ leitura: extrato do Simples Nacional (PGDAS-D, PDF)
_RX_V = r'(\d{1,3}(?:\.\d{3})*,\d{2})'


def ler_simples(path):
    import pdfplumber
    with pdfplumber.open(path) as pdf:
        txt = '\n'.join((p.extract_text() or '') for p in pdf.pages)
    t = re.sub(r'[ \t]+', ' ', txt)
    out = {'tipo': 'simples', 'arquivo': os.path.basename(path), 'comp': '', 'rpa': 0.0, 'rbt12': 0.0, 'das': 0.0, 'tributos': {}, 'nome': ''}
    m = re.search(r'Per[ií]odo de Apura[cç][aã]o[^\d]{0,40}(\d{2})/(\d{4})', t, re.I)
    if m:
        out['comp'] = f'{m.group(2)}-{m.group(1)}'
    m = re.search(r'\(RPA\)[^\n\d]{0,60}' + _RX_V, t)
    if m:
        out['rpa'] = _n(m.group(1))
    m = re.search(r'\(RBT12\)[^\n\d]{0,60}' + _RX_V, t)
    if m:
        out['rbt12'] = _n(m.group(1))
    m = re.search(r'Nome Empresarial:?\s*([^\n]+)', t, re.I)
    if m:
        out['nome'] = m.group(1).strip()[:80]
    # quadro "Total do Débito Exigível": IRPJ CSLL COFINS PIS/Pasep INSS/CPP ICMS IPI ISS Total
    cab = re.search(r'IRPJ\s+CSLL\s+COFINS\s+PIS/?\s*Pasep\s+INSS/?CPP\s+ICMS\s+IPI\s+ISS\s+Total', t, re.I)
    blocos = [mm for mm in re.finditer(r'Total do D[eé]bito Exig[ií]vel', t, re.I)]
    alvo = blocos[-1].end() if blocos else (cab.end() if cab else None)
    if alvo is not None:
        vals = re.findall(_RX_V, t[alvo:alvo + 900])
        if len(vals) >= 9:
            v = [_n(x) for x in vals[:9]]
            out['tributos'] = dict(zip(['irpj', 'csll', 'cofins', 'pis', 'cpp', 'icms', 'ipi', 'iss'], v[:8]))
            out['das'] = v[8]
        elif vals:
            out['das'] = _n(vals[-1])
    return out


# ------------------------------------------------------------------ leitura de todos os arquivos
def ler(caminhos):
    dados = {'fiscal': [], 'efdc': [], 'ecd': [], 'ecf': [], 'simples': [], 'balancete': [], 'avisos': [], 'ignorados': []}
    for p in caminhos:
        tp = tipo_arquivo(p)
        nome = os.path.basename(p)
        if not tp:
            dados['ignorados'].append(nome)
            dados['avisos'].append(f'{nome}: não reconheci o arquivo (SPED Fiscal, EFD-Contribuições, ECD, ECF, balancete ou extrato do Simples em PDF).')
            continue
        try:
            fn = {'fiscal': ler_fiscal, 'efdc': ler_efdc, 'ecd': ler_ecd, 'ecf': ler_ecf, 'simples': ler_simples, 'balancete': ler_balancete}[tp]
            dados[tp].append(fn(p))
        except Exception as e:  # noqa: BLE001
            dados['avisos'].append(f'{nome}: não consegui ler ({e}).')
    # mesmo mês repetido (retificadora): fica o último lido
    for k in ('fiscal', 'efdc', 'simples'):
        vistos = {}
        for x in dados[k]:
            vistos[x.get('comp') or x['arquivo']] = x
        if len(vistos) < len(dados[k]):
            dados['avisos'].append(f'{len(dados[k]) - len(vistos)} arquivo(s) de {ROTULO[k]} com competência repetida: usei um por mês.')
        dados[k] = sorted(vistos.values(), key=lambda x: x.get('comp') or '')
    dados['ecd'].sort(key=lambda x: x.get('ano') or '')
    dados['balancete'].sort(key=lambda x: x.get('fim') or '')
    dados['ecf'].sort(key=lambda x: x.get('ano') or '')
    # monofásico pago como tributado e redução linear da LC 224 (detectores que já existem no sistema)
    efdc_paths = [p for p in caminhos if tipo_arquivo(p) == 'efdc']
    fiscal_paths = [p for p in caminhos if tipo_arquivo(p) == 'fiscal']
    dados['mono_pago'] = 0.0
    dados['mono_itens'] = []
    if efdc_paths:
        try:
            import oportunidades as op
            r = op.analisar(efdc_paths, fiscal_paths)
            for o in r.get('oportunidades') or []:
                if o.get('tipo') == 'monofasico':
                    dados['mono_pago'] += o.get('valor', 0.0)
                    dados['mono_itens'].append({'titulo': o.get('titulo', ''), 'valor': o.get('valor', 0.0)})
        except Exception as e:  # noqa: BLE001
            dados['avisos'].append(f'Conferência do monofásico não rodou: {e}')
        try:
            import efd_reducao_linear as rl
            ap = dif = 0.0
            for p in efdc_paths:
                a = rl.resumo_alerta(rl.conferir(p))
                ap += a.get('ap_total') or 0.0
                dif += a.get('diferenca') or 0.0
            dados['lc224_pc'] = {'apurado': round(ap, 2), 'diferenca': round(dif, 2)}
        except Exception:  # noqa: BLE001
            dados['lc224_pc'] = None
    return dados


ROTULO = {'fiscal': 'SPED Fiscal', 'efdc': 'EFD-Contribuições', 'simples': 'extrato do Simples'}


# ------------------------------------------------------------------ cálculo
def _classe(ncm, desc):
    import beneficios_rtc as bt
    b = bt.classifica(ncm, desc) if ncm and ncm != '-' else None
    if not b:
        return 0, None
    return int(b['red']), b


def _is(ncm):
    try:
        import rtc_calc_dados as rc
    except Exception:  # noqa: BLE001
        return False
    n = _so(ncm)
    if not n or n in getattr(rc, 'IS_EXCECAO', []):
        return False
    return any(n.startswith(k) for k in rc.IS_PRODUTO)


def _mix(itens):
    """{ncm: {v, d}} -> frações por faixa de redução, total, ranking e vendas com Imposto Seletivo."""
    tot = sum(x['v'] for x in itens.values() if x['v'] > 0)
    fx = {100: 0.0, 60: 0.0, 0: 0.0}
    rank, is_v = [], 0.0
    for ncm, x in itens.items():
        if x['v'] <= 0:
            continue
        red, b = _classe(ncm, x.get('d', ''))
        fx[100 if red >= 100 else 60 if red >= 60 else 0] += x['v']
        sel = _is(ncm)
        if sel:
            is_v += x['v']
        rank.append({'ncm': ncm, 'desc': (x.get('d') or '')[:60], 'v': x['v'], 'red': red,
                     'enq': (b['nome'] if b else 'Alíquota cheia'), 'lei': (b['lei'] if b else ''), 'is': sel})
    rank.sort(key=lambda r: -r['v'])
    fr = {k: (v / tot if tot else 0.0) for k, v in fx.items()}
    return {'tot': tot, 'fr': fr, 'rank': rank[:15], 'is_v': is_v, 'is_fr': (is_v / tot if tot else 0.0), 'n': len(rank)}


def _soma_ncm(lista, chave):
    out = {}
    for x in lista:
        for ncm, o in (x.get(chave) or {}).items():
            a = out.setdefault(ncm, {'v': 0.0, 'd': o.get('d', '')})
            a['v'] += o['v']
            if not a['d']:
                a['d'] = o.get('d', '')
    return out


def _irpj(base):
    return max(0.0, base) * 0.15 + max(0.0, base - 240_000) * 0.10


def calcular(dados, par=None):
    p = dict(PARAM_PADRAO)
    p.update({k: v for k, v in (par or {}).items() if v is not None})
    F, E, S = dados['fiscal'], dados['efdc'], dados['simples']
    nf, ne, ns = len(F), len(E), len(S)
    ff, fe, fs = (12 / nf if nf else 0), (12 / ne if ne else 0), (12 / ns if ns else 0)
    av = list(dados.get('avisos') or [])
    ecd = dados['ecd'][-1] if dados['ecd'] else None
    ecf = dados['ecf'][-1] if dados['ecf'] else None
    nome = next((x['nome'] for x in F + E + S if x.get('nome')), '') or (ecd or {}).get('nome', '') or (ecf or {}).get('nome', '')
    cnpj = next((x['cnpj'] for x in F + E if x.get('cnpj')), '')
    uf = next((x['uf'] for x in F if x.get('uf')), '')
    comps = sorted({x['comp'] for x in F + E + S if x.get('comp')})
    periodo = (comps[0], comps[-1]) if comps else ('', '')

    # regime atual
    reg_auto = ''
    if S:
        reg_auto = 'simples'
    elif ecf and ecf['forma'] in ('real', 'presumido'):
        reg_auto = ecf['forma']
    elif E:
        reg_auto = 'real' if E[-1]['regime'] in ('1', '3') else 'presumido'
    else:
        reg_auto = 'presumido'
    regime = p['regime'] if p['regime'] in ('real', 'presumido', 'simples') else reg_auto

    # receita e compras anuais (meses dos arquivos, levados a 12)
    if F:
        receita = sum(x['venda'] - x['devol_venda'] for x in F) * ff
        rec_origem = f'SPED Fiscal ({nf} mês(es)): vendas menos devoluções'
    elif E:
        receita = sum(x['receita'] for x in E) * fe
        rec_origem = f'EFD-Contribuições ({ne} mês(es))'
    elif S:
        receita = sum(x['rpa'] for x in S) * fs
        rec_origem = f'extrato do Simples ({ns} mês(es))'
    elif ecd:
        receita = ecd['dre']['receita_bruta']
        rec_origem = f'ECD {ecd["ano"]}'
    else:
        receita, rec_origem = 0.0, ''
    if not receita:
        av.append('Sem receita nos arquivos: anexe o SPED Fiscal, a EFD-Contribuições ou o extrato do Simples.')
    compras = sum(x['compra'] - x['devol_compra'] for x in F) * ff
    fretes = sum(x['frete'] for x in F) * ff
    energia = sum(x['energia'] for x in F) * ff
    ativo = sum(x['uso_ativo'] for x in F) * ff
    icms = sum(x['icms'] for x in F) * ff
    pc_atual = sum(x['pis'] + x['cofins'] for x in E) * fe if E else None
    das = sum(x['das'] for x in S) * fs if S else None
    if nf and nf < 12:
        av.append(f'O SPED Fiscal tem {nf} mês(es): os valores anuais foram projetados para 12 meses.')

    # mix de vendas e compras por enquadramento na LC 214
    sai_e, sai_f = _soma_ncm(E, 'sai_ncm'), _soma_ncm(F, 'sai_ncm')
    ent_f, ent_e = _soma_ncm(F, 'ent_ncm'), _soma_ncm(E, 'ent_ncm')
    tot_e, tot_f = sum(v['v'] for v in sai_e.values()), sum(v['v'] for v in sai_f.values())
    base_rec = receita / (fe or ff or 1) if receita else 0
    if tot_e and (tot_e >= tot_f):
        mix_v, mix_fonte = _mix(sai_e), 'vendas por produto da EFD-Contribuições (C170/C180)'
    elif tot_f:
        mix_v, mix_fonte = _mix(sai_f), 'vendas por produto do SPED Fiscal (C170/C425)'
    else:
        mix_v, mix_fonte = None, ''
    mix_c = _mix(ent_f) if ent_f else (_mix(ent_e) if ent_e else None)
    if mix_v and receita and mix_v['tot'] * (ff or fe or 1) < receita * 0.3:
        av.append('As vendas com produto identificado cobrem menos de 30% da receita (NFC-e não traz o produto no SPED): '
                  'a proporção por produto foi completada pelas compras.')
        mix_v = None
    if not mix_v and mix_c:
        mix_v, mix_fonte = mix_c, 'estimada pelas compras por produto (o SPED não traz o produto das vendas por NFC-e)'
    if not mix_c and mix_v:
        mix_c = mix_v
    fr_v = mix_v['fr'] if mix_v else {100: 0.0, 60: 0.0, 0: 1.0}
    fr_c = mix_c['fr'] if mix_c else fr_v
    if not mix_v:
        av.append('Sem produtos identificados: toda a receita foi considerada com alíquota cheia de IBS/CBS.')

    # IBS/CBS: valor líquido por ponto percentual de alíquota (débito − crédito)
    pct_sn = max(0.0, min(100.0, float(p['pct_simples'] or 0))) / 100
    outras = max(0.0, float(p['outras_desp'] or 0))
    deb_1 = receita * (fr_v[0] + fr_v[60] * 0.4) / 100
    cred_1 = (compras * (1 - pct_sn) * (fr_c[0] + fr_c[60] * 0.4) + fretes + energia + ativo + outras) / 100
    k = deb_1 - cred_1
    ibs_cheio = float(p['ibs'] or 0)
    linha = []
    for a in ANOS:
        cbs_a = CBS.get(a, CBS_REF)
        ibs_a = IBS_TESTE.get(a, ibs_cheio * IBS_PARTE.get(a, 0))
        cbs_v, ibs_v = k * cbs_a, k * ibs_a
        if regime == 'simples' and das is not None:
            linha.append({'ano': a, 'das': das, 'total': das, 'icms': 0, 'pc': 0, 'cbs': 0, 'ibs': 0})
            continue
        ic = icms * ICMS_FATOR[a]
        pc = (pc_atual if pc_atual is not None else 0.0) if a == 2026 else 0.0
        linha.append({'ano': a, 'icms': ic, 'pc': pc, 'cbs': cbs_v, 'ibs': ibs_v, 'total': ic + pc + cbs_v + ibs_v,
                      'aliq_cbs': cbs_a, 'aliq_ibs': ibs_a})
    if regime != 'simples' and pc_atual is None:
        av.append('Sem a EFD-Contribuições, o PIS/COFINS de hoje não entrou na comparação (só o ICMS).')

    # Simples: continuar no DAS × recolher IBS/CBS por fora (só com a divisão dos tributos do extrato)
    simples = None
    if S and das is not None:
        trib = defaultdict(float)
        for x in S:
            for kk, v in (x.get('tributos') or {}).items():
                trib[kk] += v * fs
        alt = None
        if trib and F:
            alt = []
            for a in ANOS:
                if a == 2026:
                    alt.append({'ano': a, 'total': das})
                    continue
                parte_pc = trib['pis'] + trib['cofins']
                parte_ic = (trib['icms'] + trib['iss']) * (1 - ICMS_FATOR[a])
                cbs_a = CBS.get(a, CBS_REF)
                ibs_a = IBS_TESTE.get(a, ibs_cheio * IBS_PARTE.get(a, 0))
                alt.append({'ano': a, 'total': das - parte_pc - parte_ic + k * (cbs_a + ibs_a)})
        simples = {'das': das, 'aliq': (das / receita * 100 if receita else 0), 'tributos': dict(trib), 'por_fora': alt,
                   'com_compras': bool(F)}
        if not F:
            av.append('Simples: sem o SPED Fiscal não há compras; a opção de IBS/CBS "por fora" ficou sem os créditos.')

    # Presumido × Real
    pres_nome, p_ir, p_cs = PRESUNCAO.get(p['atividade'], PRESUNCAO['comercio'])
    exc = max(0.0, receita - LIMITE_LC224)

    def presumido(lc224):
        b_ir = receita * p_ir / 100 + (exc * p_ir / 100 * 0.10 if lc224 else 0)
        b_cs = receita * p_cs / 100 + (exc * p_cs / 100 * 0.10 if lc224 else 0)
        return {'base_ir': b_ir, 'base_cs': b_cs, 'irpj': _irpj(b_ir), 'csll': max(0.0, b_cs) * 0.09}
    pres = presumido(bool(p['lc224']))
    pres_sem = presumido(False)
    nt = defaultdict(float)
    for x in E:
        for cst, v in x['nao_trib'].items():
            nt[cst] += v * fe
    rec_trib = max(0.0, receita - sum(nt.values())) if E else receita
    mono_c = 0.0
    if mix_c:
        try:
            import oportunidades as op
            fonte = ent_f or ent_e
            tot_c = sum(v['v'] for v in fonte.values() if v['v'] > 0) or 1
            mono_c = sum(v['v'] for n, v in fonte.items() if v['v'] > 0 and op._regra_ncm(n)) / tot_c
        except Exception:  # noqa: BLE001
            mono_c = 0.0
    cred_nc = (compras * (1 - mono_c) + fretes + energia) * 0.0925
    if regime == 'presumido' and pc_atual is not None:
        pc_pres, pc_real = pc_atual, max(0.0, rec_trib * 0.0925 - cred_nc)
        pc_pres_orig, pc_real_orig = 'EFD-Contribuições (valor a recolher)', 'simulado: 9,25% sobre a receita tributada menos créditos de compras, fretes e energia'
    elif regime == 'real' and pc_atual is not None:
        pc_pres, pc_real = rec_trib * 0.0365, pc_atual
        pc_pres_orig, pc_real_orig = 'simulado: 3,65% sobre a receita tributada', 'EFD-Contribuições (valor a recolher)'
    else:
        pc_pres, pc_real = rec_trib * 0.0365, max(0.0, rec_trib * 0.0925 - cred_nc)
        pc_pres_orig = 'simulado: 3,65% sobre a receita'
        pc_real_orig = 'simulado: 9,25% sobre a receita menos créditos de compras, fretes e energia'
    # base do lucro do Lucro Real: o Admin escolhe entre balancete, ECD e ECF (as que foram anexadas)
    bal = dados.get('balancete', [])[-1] if dados.get('balancete') else None
    bases = []
    if bal:
        bases.append({'id': 'balancete', 'rot': f'Balancete {bal["periodo"]}'})
    if ecd:
        bases.append({'id': 'ecd', 'rot': f'ECD {ecd["ano"]}'})
    if ecf and ecf['lucro_antes'] is not None:
        bases.append({'id': 'ecf', 'rot': f'ECF {ecf["ano"]}'})
    ids = [b['id'] for b in bases]
    base = p.get('base_lucro') if p.get('base_lucro') in ids else (ids[0] if ids else '')
    lucro, lucro_orig, dre_base, rec_base, frase_base = None, '', None, 0.0, ''
    if base == 'balancete':
        f12 = 12 / (bal['meses'] or 12)
        dre_base = {k: v * f12 for k, v in bal['dre'].items()}
        lucro, rec_base = dre_base['lucro_antes'], dre_base['receita_bruta']
        lucro_orig = f'balancete de {bal["periodo"]}' + (f' ({bal["meses"]} meses, levado a 12)' if bal['meses'] != 12 else '')
        frase_base = f'No balancete de {bal["periodo"]}'
        if bal['meses'] != 12:
            av.append(f'O balancete cobre {bal["meses"]} mês(es) de resultado ({bal["periodo"]}): lucro e receita foram levados a 12 meses.')
        if not bal['dre']['ircs']:
            av.append('O balancete não tem provisão de IRPJ/CSLL: o lucro considerado é o resultado do balancete. Confira se já tem os ajustes do mês (depreciação, provisões).')
        av.extend(f'Balancete: {a}' for a in bal.get('avisos') or [])
    elif base == 'ecf':
        lucro, lucro_orig, frase_base = ecf['lucro_antes'], f'ECF {ecf["ano"]} (L300)', f'Na ECF de {ecf["ano"]}'
        if ecd and ecd['ano'] == ecf['ano']:
            dre_base, rec_base = ecd['dre'], ecd['dre']['receita_bruta']
    elif base == 'ecd':
        dre_base = ecd['dre']
        lucro, rec_base = dre_base['lucro_antes'], dre_base['receita_bruta']
        lucro_orig, frase_base = f'ECD {ecd["ano"]} (saldos antes do encerramento, I355)', f'Na ECD de {ecd["ano"]}'
    real = None
    if lucro is not None:
        ad_ir = ex_ir = ad_cs = ex_cs = 0.0
        if ecf and (base == 'ecf' or (base == 'ecd' and ecd['ano'] == ecf['ano'])):
            ad_ir, ex_ir, ad_cs, ex_cs = ecf['ad_ir'], ecf['ex_ir'], ecf['ad_cs'], ecf['ex_cs']
        elif ecf and base == 'balancete' and (ecf['ad_ir'] or ecf['ex_ir']):
            av.append(f'As adições e exclusões do LALUR da ECF {ecf["ano"]} não foram aplicadas ao balancete (outro período).')
        b_ir, b_cs = lucro + ad_ir - ex_ir, lucro + ad_cs - ex_cs
        real = {'lucro': lucro, 'ad_ir': ad_ir, 'ex_ir': ex_ir, 'ad_cs': ad_cs, 'ex_cs': ex_cs, 'base_ir': b_ir, 'base_cs': b_cs,
                'irpj': _irpj(b_ir), 'csll': max(0.0, b_cs) * 0.09, 'com_lalur': bool(ecf and (ad_ir or ex_ir))}
        if not ecf:
            av.append('Sem a ECF, o Lucro Real usa o lucro contábil, sem as adições e exclusões do LALUR.')
    elif regime != 'simples':
        av.append('Sem balancete, ECD ou ECF não há lucro para calcular o IRPJ e a CSLL no Lucro Real: a comparação mostra só o PIS/COFINS.')
    margem = (lucro / (rec_base or receita) * 100) if (lucro is not None and (rec_base or receita)) else None
    P = pres['irpj'] + pres['csll']
    L_eq = (P + 24_000) / 0.34 if P > 0.24 * 240_000 else P / 0.24
    margem_eq = L_eq / receita * 100 if receita else None
    comp = {'pres': {**pres, 'pc': pc_pres, 'pc_orig': pc_pres_orig}, 'pres_sem224': pres_sem,
            'real': ({**real, 'pc': pc_real, 'pc_orig': pc_real_orig} if real else {'pc': pc_real, 'pc_orig': pc_real_orig}),
            'atividade': pres_nome, 'p_ir': p_ir, 'p_cs': p_cs, 'excesso': exc, 'lc224': bool(p['lc224']),
            'lucro_orig': lucro_orig, 'bases': bases, 'base': base, 'dre_base': dre_base, 'frase_base': frase_base, 'margem': margem, 'margem_eq': margem_eq, 'rec_trib': rec_trib, 'cred_nc': cred_nc, 'mono_c': mono_c}
    if real:
        tp = pres['irpj'] + pres['csll'] + pc_pres
        tr = real['irpj'] + real['csll'] + pc_real
        comp['tot_pres'], comp['tot_real'] = tp, tr
        comp['dif_2026'] = tp - tr
        comp['dif_2027'] = P - (real['irpj'] + real['csll'])
        comp['efeito_lc224'] = (pres['irpj'] + pres['csll']) - (pres_sem['irpj'] + pres_sem['csll'])

    # benefícios
    b_icms = []
    bf = {'reducao': [0, 0], 'isencao': [0, 0], 'diferimento': [0, 0]}
    e111 = defaultdict(float)
    for x in F:
        for kk in bf:
            bf[kk][0] += x['benef'][kk][0] * ff
            bf[kk][1] += x['benef'][kk][1] * ff
        for t, v in x['e111'].items():
            e111[t] += v * ff
    if bf['isencao'][0]:
        b_icms.append({'tit': 'Isenção nas vendas (CST 40)', 'base': bf['isencao'][0], 'valor': bf['isencao'][1], 'est': True,
                       'det': f'ICMS que seria devido à alíquota modal de {ALIQ_MODAL.get(uf, 18.0):g}%'.replace('.', ',')})
    if bf['reducao'][0]:
        b_icms.append({'tit': 'Redução de base de cálculo (CST 20/70)', 'base': bf['reducao'][0], 'valor': bf['reducao'][1], 'est': False,
                       'det': 'valor da redução (C190) × alíquota da operação'})
    if bf['diferimento'][0]:
        b_icms.append({'tit': 'Diferimento (CST 51)', 'base': bf['diferimento'][0], 'valor': 0.0, 'est': False,
                       'det': 'imposto adiado para a etapa seguinte'})
    for t, v in sorted(e111.items(), key=lambda kv: -kv[1])[:6]:
        b_icms.append({'tit': t.capitalize() if t.isupper() else t, 'base': 0.0, 'valor': v, 'est': False, 'det': 'ajuste da apuração (E111)'})
    b_pc = []
    aliq_pc = 9.25 if regime == 'real' else 3.65
    if nt.get('04'):
        b_pc.append({'tit': 'Monofásico (CST 04)', 'base': nt['04'], 'valor': nt['04'] * aliq_pc / 100, 'st': 'ok',
                     'det': 'revenda de produto com o imposto concentrado na indústria'})
    if nt.get('06'):
        b_pc.append({'tit': 'Alíquota zero (CST 06)', 'base': nt['06'], 'valor': nt['06'] * aliq_pc / 100, 'st': 'ok', 'det': 'cesta básica e outros produtos com alíquota zero'})
    if nt.get('05'):
        b_pc.append({'tit': 'Substituição tributária (CST 05)', 'base': nt['05'], 'valor': 0.0, 'st': 'ok', 'det': 'imposto recolhido pelo substituto'})
    if nt.get('07') or nt.get('08') or nt.get('09'):
        v = nt.get('07', 0) + nt.get('08', 0) + nt.get('09', 0)
        b_pc.append({'tit': 'Isenção, não incidência ou suspensão (CST 07/08/09)', 'base': v, 'valor': v * aliq_pc / 100, 'st': 'ok', 'det': ''})
    if dados.get('mono_pago'):
        b_pc.append({'tit': 'Monofásico pago como tributado', 'base': 0.0, 'valor': dados['mono_pago'], 'st': 'nao',
                     'det': 'pago a mais no período dos arquivos · pode ser recuperado (5 anos)'})
    lc = dados.get('lc224_pc') or {}
    if lc.get('apurado'):
        b_pc.append({'tit': 'Redução linear da LC 224 sobre a alíquota zero', 'base': 0.0, 'valor': lc['apurado'], 'st': 'at',
                     'det': '10% do benefício passou a ser devido em 2026' + (f' · diferença a conferir {_brl(lc["diferenca"])}' if abs(lc.get('diferenca') or 0) >= 0.01 else '')})

    res = {'empresa': {'nome': nome, 'cnpj': cnpj, 'uf': uf}, 'periodo': periodo, 'regime': regime, 'regime_auto': reg_auto,
           'arquivos': {k: [x['arquivo'] for x in dados.get(k, [])] for k in ('fiscal', 'efdc', 'ecd', 'ecf', 'balancete', 'simples')},
           'receita': receita, 'rec_origem': rec_origem, 'compras': compras, 'fretes': fretes, 'energia': energia, 'ativo': ativo,
           'icms': icms, 'icms_origem': (F[0]['icms_origem'] if F else ''), 'pc_atual': pc_atual, 'das': das,
           'mix_v': mix_v, 'mix_c': mix_c, 'mix_fonte': mix_fonte, 'k': k, 'deb_1': deb_1, 'cred_1': cred_1,
           'linha': linha, 'simples': simples, 'comp': comp, 'b_icms': b_icms, 'b_pc': b_pc,
           'mono_pago': dados.get('mono_pago', 0.0), 'par': p, 'avisos': av, 'ecd': ecd, 'ecf': ecf, 'bal': bal}
    res['recs_sugeridas'] = recomendacoes(res)
    return res


def _brl(v, cents=True):
    v = v or 0.0
    s = f'{abs(v):,.2f}' if cents else f'{abs(v):,.0f}'
    s = s.replace(',', 'X').replace('.', ',').replace('X', '.')
    return ('−' if v < 0 else '') + 'R$ ' + s


def _mil(v):
    """R$ 601 mil · R$ 1,2 milhão — números para o cliente."""
    v = v or 0.0
    a = abs(v)
    sinal = '−' if v < 0 else ''
    if a >= 1_000_000:
        s = f'{a / 1_000_000:,.1f}'.replace('.', ',')
        return f'{sinal}R$ {s} {"milhão" if a < 2_000_000 else "milhões"}'
    if a >= 1000:
        return f'{sinal}R$ {a / 1000:,.0f} mil'.replace(',', '.')
    return f'{sinal}R$ {a:,.0f}'.replace(',', '.')


def _pct(v, d=1):
    return (f'{v:.{d}f}%').replace('.', ',') if v is not None else '—'


# ------------------------------------------------------------------ recomendações (texto padrão, revisado pelo Admin)
def recomendacoes(r):
    recs = []
    c = r['comp']
    if r['regime'] != 'simples' and c.get('dif_2027') is not None:
        if r['regime'] == 'presumido' and c['dif_2027'] > 10_000:
            recs.append(f'Avaliar a mudança para o Lucro Real em 2027: a economia estimada é de {_mil(c["dif_2027"])} por ano. '
                        'A escolha é feita no primeiro pagamento do ano e vale para o ano inteiro.')
        elif r['regime'] == 'real' and c['dif_2027'] < -10_000:
            recs.append(f'Avaliar a mudança para o Lucro Presumido em 2027: a economia estimada é de {_mil(-c["dif_2027"])} por ano. '
                        'A escolha é feita no primeiro pagamento do ano e vale para o ano inteiro.')
        else:
            recs.append('Manter o regime atual: a diferença entre Lucro Presumido e Lucro Real é pequena com o lucro de hoje.')
    if r.get('mono_pago', 0) >= 100:
        recs.append(f'Pedir a restituição do PIS/COFINS pago a mais em produtos monofásicos ({_mil(r["mono_pago"])} no período analisado) '
                    'e conferir os 5 anos anteriores.')
    mv = r.get('mix_v') or {}
    if mv.get('is_v'):
        recs.append('Rever o preço dos produtos que terão Imposto Seletivo a partir de 2027 '
                    f'(cerca de {_pct(mv["is_fr"] * 100, 0)} das vendas).')
    if (r['par'].get('pct_simples') or 0) > 0:
        recs.append('Revisar as compras de fornecedores do Simples Nacional: eles geram pouco crédito de IBS/CBS. '
                    'Negociar preço ou dar preferência a quem gera crédito integral.')
    tot_b = sum(b['valor'] for b in r['b_icms'])
    if tot_b >= 1000:
        recs.append(f'Planejar a saída dos benefícios de ICMS, que terminam em 2033 (cerca de {_mil(tot_b)} por ano hoje).')
    li = {x['ano']: x for x in r['linha']}
    if li and li[2026]['total'] and r['regime'] != 'simples':
        var = (li[2033]['total'] / li[2026]['total'] - 1) * 100
        if var > 3:
            recs.append('Revisar preços e margens para a transição: o imposto sobre as vendas tende a subir até 2033.')
    if r['regime'] == 'simples' and r.get('simples') and r['simples'].get('por_fora'):
        recs.append('Avaliar, a partir de 2027, recolher o IBS e a CBS fora do DAS se a empresa vende para outras empresas: '
                    'o cliente dela passa a ter crédito integral.')
    if not r.get('ecd') and not r.get('ecf') and not r.get('bal') and r['regime'] != 'simples':
        recs.append('Enviar o balancete, o balanço (ECD) ou a ECF para completar a comparação entre Lucro Presumido e Lucro Real.')
    if r['regime'] == 'simples' and not (r.get('simples') or {}).get('por_fora'):
        recs.append('Enviar o SPED Fiscal com as compras para simularmos o IBS e a CBS fora do DAS.')
    if len(recs) < 2:
        recs.append('Exigir nota fiscal de todos os fornecedores: na Reforma, o crédito depende do imposto destacado na nota.')
    if len(recs) < 3:
        recs.append('Refazer esta análise todo ano, até 2033, conforme as alíquotas forem sendo fixadas.')
    return recs[:5]


# ------------------------------------------------------------------ HTML: estilo comum
_CSS_BASE = '''
*{box-sizing:border-box}body{margin:0;font-family:"Segoe UI",system-ui,-apple-system,sans-serif;color:#1f2550;background:#f4f5f9}
.num{font-variant-numeric:tabular-nums;white-space:nowrap}
@keyframes sobe{from{opacity:0;transform:translateY(14px)}to{opacity:1;transform:none}}
@keyframes cresceY{from{transform:scaleY(0)}to{transform:scaleY(1)}}
@keyframes cresceX{from{transform:scaleX(0)}to{transform:scaleX(1)}}
@keyframes traco{from{stroke-dashoffset:var(--L)}to{stroke-dashoffset:0}}
.an{animation:sobe .7s cubic-bezier(.2,.7,.2,1) both}
@media print{*{animation:none!important;transition:none!important}}
'''
_JS_CONTA = '''<script>(function(){if(document.body.classList.contains('print'))return;
document.querySelectorAll('[data-v]').forEach(function(el){var fim=+el.dataset.v,fmt=el.dataset.f||'mil',t0=null,txt=el.textContent;
function f(v){if(fmt==='brl')return 'R$ '+v.toLocaleString('pt-BR',{minimumFractionDigits:2,maximumFractionDigits:2});
if(fmt==='pct')return v.toLocaleString('pt-BR',{minimumFractionDigits:1,maximumFractionDigits:1})+'%';
var a=Math.abs(v);if(a>=1e6)return 'R$ '+(v/1e6).toLocaleString('pt-BR',{minimumFractionDigits:1,maximumFractionDigits:1})+(a<2e6?' milhão':' milhões');
if(a>=1e3)return 'R$ '+Math.round(v/1e3).toLocaleString('pt-BR')+' mil';return 'R$ '+Math.round(v).toLocaleString('pt-BR');}
function p(t){if(!t0)t0=t;var k=Math.min(1,(t-t0)/1200);k=1-Math.pow(1-k,3);el.textContent=f(fim*k);if(k<1)requestAnimationFrame(p);else el.textContent=txt;}
requestAnimationFrame(p);});})();</script>'''


def _e(s):
    return _h.escape(str(s if s is not None else ''))


def _mes_br(comp):
    m = ['jan', 'fev', 'mar', 'abr', 'mai', 'jun', 'jul', 'ago', 'set', 'out', 'nov', 'dez']
    return f'{m[int(comp[5:7]) - 1]}/{comp[:4]}' if comp and len(comp) == 7 else ''


def _regime_rot(r):
    return {'presumido': 'Lucro Presumido', 'real': 'Lucro Real', 'simples': 'Simples Nacional'}.get(r, r)


# ------------------------------------------------------------------ HTML: apresentação para o cliente (3 telas 16:9)
def html_cliente(r, logo='', imprimir=False):
    emp = r['empresa']
    per = f'movimento de {_mes_br(r["periodo"][0])} a {_mes_br(r["periodo"][1])}' if r['periodo'][0] else ''
    sub = ' · '.join(x for x in [_e(emp['nome']), _regime_rot(r['regime']), per] if x)
    li = {x['ano']: x for x in r['linha']}
    simples = r['regime'] == 'simples'
    t26, t27, t33 = li[2026]['total'], li[2027]['total'], li[2033]['total']
    if simples and r.get('simples') and r['simples'].get('por_fora'):
        pf = {x['ano']: x['total'] for x in r['simples']['por_fora']}
    else:
        pf = None

    def var(a, b):
        d = b - a
        if abs(d) < 500:
            return '<span class="neu">praticamente igual</span>'
        cl = 'bom' if d < 0 else 'mau'
        return f'<span class="{cl}">{_mil(abs(d))} {"a menos" if d < 0 else "a mais"} por ano ({_pct((b / a - 1) * 100 if a else 0, 1)})</span>'

    topo = lambda tit, n: f'''<div class="top"><span class="lg">{f'<img src="{logo}">' if logo else ''}</span><div><h1>{tit}</h1><p>{sub}</p></div>
      <div class="pg"><b>Planejamento Tributário</b>Reforma Tributária · {n} de 3</div></div>'''
    rod = ('<div class="foot"><span>Valores calculados a partir dos arquivos fiscais e contábeis da empresa, levados a 12 meses. '
           'CBS de 2027 conforme a Resolução do Senado nº 61/2026. De 2029 em diante os valores são estimativas: '
           f'a alíquota do IBS ainda não foi fixada (considerado {_pct(r["par"]["ibs"], 1)}).</span><span>Liddera · Inteligência em Negócios</span></div>')
    # ---- tela 1
    if simples:
        rot1, rot2, rot3 = 'Hoje · DAS do Simples Nacional', '2027 · continuando no Simples', '2033 · continuando no Simples'
        tit1 = 'Quanto a empresa paga no Simples, hoje e com a Reforma'
    else:
        rot1, rot2, rot3 = 'Hoje · ICMS + PIS/COFINS', '2027 · entra a CBS no lugar do PIS/COFINS', '2033 · Reforma completa (estimativa)'
        tit1 = 'Quanto a empresa paga de imposto sobre as vendas, hoje e com a Reforma'
    pct_fat = (t26 / r['receita'] * 100) if r['receita'] else 0
    cards = f'''<div class="g3">
      <div class="card an" style="border-top:6px solid #2b3270"><div class="lb">{rot1}</div><div class="big num" data-v="{t26:.2f}">{_mil(t26)}</div><div class="mut">por ano · {_pct(pct_fat)} do faturamento</div></div>
      <div class="card an" style="border-top:6px solid #4f5bd5;animation-delay:.12s"><div class="lb">{rot2}</div><div class="big num" data-v="{t27:.2f}">{_mil(t27)}</div><div class="vr">{var(t26, t27)}</div></div>
      <div class="card an" style="border-top:6px solid #16a34a;animation-delay:.24s"><div class="lb">{rot3}</div><div class="big num" data-v="{t33:.2f}">{_mil(t33)}</div><div class="vr">{var(t26, t33)}</div></div></div>'''
    # gráfico de linha
    W, H = 860, 300
    vals = [li[a]['total'] for a in ANOS]
    serie2 = [pf[a] for a in ANOS] if pf else None
    todos = vals + (serie2 or [])
    lo, hi = min(todos), max(todos)
    pad = (hi - lo) * 0.25 or hi * 0.05 or 1
    lo, hi = lo - pad, hi + pad
    step = (W - 80) / 7
    def pts(vs):
        return [(40 + i * step, 34 + (hi - v) / (hi - lo) * (H - 90)) for i, v in enumerate(vs)]
    P1 = pts(vals)
    path1 = 'M' + ' L'.join(f'{x:.0f},{y:.0f}' for x, y in P1)
    L1 = sum(((P1[i + 1][0] - P1[i][0]) ** 2 + (P1[i + 1][1] - P1[i][1]) ** 2) ** .5 for i in range(7))
    fases = (f'<rect x="{P1[1][0]-30:.0f}" y="12" width="{P1[2][0]-P1[1][0]+60:.0f}" height="{H-52}" rx="10" fill="#eef0fb"/>'
             f'<rect x="{P1[3][0]-30:.0f}" y="12" width="{P1[6][0]-P1[3][0]+60:.0f}" height="{H-52}" rx="10" fill="#fff4ec"/>'
             f'<rect x="{P1[7][0]-30:.0f}" y="12" width="60" height="{H-52}" rx="10" fill="#e8f7ef"/>')
    area = path1 + f' L{P1[-1][0]:.0f},{H-40} L{P1[0][0]:.0f},{H-40} Z'
    dots = ''.join(f'<g class="pt" style="animation-delay:{0.3 + i * 0.12:.2f}s"><circle cx="{x:.0f}" cy="{y:.0f}" r="{8 if i in (0, 1, 7) else 5}" fill="{"#f26b2a" if i in (0, 1, 7) else "#2b3270"}" stroke="#fff" stroke-width="3"/>'
                   f'<text x="{x:.0f}" y="{y-16:.0f}" text-anchor="middle" font-size="14" font-weight="700" fill="#1f2550">{_mil(v).replace("R$ ", "")}</text></g>'
                   f'<text x="{x:.0f}" y="{H-14}" text-anchor="middle" font-size="14" font-weight="600" fill="#6b7099">{a}</text>'
                   for i, (a, v, (x, y)) in enumerate(zip(ANOS, vals, P1)))
    s2 = ''
    if serie2:
        P2 = pts(serie2)
        s2 = '<path d="M' + ' L'.join(f'{x:.0f},{y:.0f}' for x, y in P2) + '" fill="none" stroke="#16a34a" stroke-width="3" stroke-dasharray="7 6"/>'
    leg = ('<span style="color:#4f5bd5">■ 2027–2028: CBS</span><span style="color:#f26b2a">■ 2029–2032: ICMS diminui e entra o IBS</span>'
           '<span style="color:#16a34a">■ 2033: só CBS e IBS</span>')
    if simples:
        leg = '<span style="color:#2b3270">— continuando no Simples</span>' + ('<span style="color:#16a34a">- - - IBS e CBS fora do DAS</span>' if serie2 else '')
    svg = (f'<svg viewBox="0 0 {W} {H}" width="100%"><defs><linearGradient id="g" x1="0" x2="0" y1="0" y2="1"><stop offset="0" stop-color="#2b3270" stop-opacity=".16"/>'
           f'<stop offset="1" stop-color="#2b3270" stop-opacity="0"/></linearGradient></defs>{"" if simples else fases}<path d="{area}" fill="url(#g)" class="fade"/>'
           f'<path d="{path1}" fill="none" stroke="#2b3270" stroke-width="3.5" stroke-linejoin="round" class="linha" style="--L:{L1:.0f};stroke-dasharray:{L1:.0f}"/>{s2}{dots}</svg>')
    # explicação
    mv = r.get('mix_v') or {'fr': {100: 0, 60: 0, 0: 1}}
    fz, f6 = mv['fr'][100] * 100, mv['fr'][60] * 100
    exp = []
    if not simples:
        d = t33 - t26
        exp.append(f'A Reforma tende a <b>{"reduzir" if d < -0.01 * t26 else "aumentar" if d > 0.01 * t26 else "manter"}</b> o imposto sobre as vendas da empresa.')
        if fz + f6 >= 10:
            exp.append(f'<b>{_pct(fz + f6, 0)} do que a empresa vende</b> terá imposto zero ou desconto de 60% (cesta básica, alimentos, higiene e outros).')
        if r['fretes'] + r['energia'] + r['ativo'] + (r['par'].get('outras_desp') or 0) > 0:
            exp.append('<b>Energia, frete e compras para uso</b> passam a gerar crédito, o que hoje não acontece em boa parte dos casos.')
        if fz + f6 < 10:
            exp.append('<b>A maior parte das vendas</b> terá a alíquota normal, com crédito sobre as compras.')
    else:
        exp.append('No Simples, a empresa continua pagando tudo no DAS: o PIS/COFINS dentro do DAS vira CBS em 2027.')
        if pf:
            melhor = pf[2033] < t33
            exp.append(f'Recolher o IBS e a CBS fora do DAS custaria <b>{_mil(abs(pf[2033] - t33))} {"a menos" if melhor else "a mais"}</b> em 2033, '
                       'mas dá crédito integral para quem compra da empresa.')
    t1 = f'''<section class="slide">{topo("Planejamento Tributário", 1)}<div class="body"><div class="q">Resumo</div><h2>{tit1}</h2>{cards}
      <div class="g2"><div class="card an" style="padding:16px 20px;animation-delay:.3s"><div class="leg">{leg}</div>{svg}</div>
      <div class="card dark an" style="animation-delay:.4s"><div class="q" style="color:#ff9d5c">O que explica</div>{''.join(f'<p>{x}</p>' for x in exp)}
      <p class="nota">Os números de 2027 já usam a alíquota oficial. De 2029 em diante são estimativas e serão revistos quando o IBS for fixado.</p></div></div></div>{rod}</section>'''

    # ---- tela 2 · produtos
    fc = max(0.0, 100 - fz - f6)
    rv = r['receita']
    exemplos_z = [x['desc'] for x in (mv.get('rank') or []) if x['red'] >= 100 and x['desc']][:4]
    exemplos_6 = [x['desc'] for x in (mv.get('rank') or []) if 60 <= x['red'] < 100 and x['desc']][:3]
    def seg(f, cor, txt):
        return f'<div style="width:{f:.2f}%;background:{cor}" class="sg">{_pct(f, 0) if f >= 5 else ""}</div>' if f > 0 else ''
    barra = seg(fz, '#16a34a', '') + seg(f6, '#4f5bd5', '') + seg(fc, '#2b3270', '')
    leg2 = (f'<div><b style="color:#16a34a">Sem imposto</b><br>{_e(", ".join(e.title() for e in exemplos_z) or "Cesta básica, hortifrúti e ovos")}<br><span class="mut num">{_mil(rv * fz / 100)} por ano</span></div>'
            f'<div><b style="color:#4f5bd5">Imposto com 60% de desconto</b><br>{_e(", ".join(e.title() for e in exemplos_6) or "Alimentos, higiene e limpeza, medicamentos, insumos agropecuários")}<br><span class="mut num">{_mil(rv * f6 / 100)} por ano</span></div>'
            f'<div><b style="color:#2b3270">Imposto normal</b><br>Demais produtos, com direito a crédito sobre as compras<br><span class="mut num">{_mil(rv * fc / 100)} por ano</span></div>')
    pontos = []
    if mv.get('is_v'):
        pontos.append(('🍷', 'Produtos com Imposto Seletivo', f'A partir de 2027, parte das vendas ({_pct(mv["is_fr"] * 100, 0)}) paga também o Imposto Seletivo.',
                       'O que fazer: rever o preço desses produtos.'))
    if (r['par'].get('pct_simples') or 0) > 0:
        pontos.append(('🤝', 'Compras de fornecedores do Simples', f'Cerca de {_pct(r["par"]["pct_simples"], 0)} das compras vêm de fornecedores do Simples, que geram pouco crédito.',
                       'O que fazer: negociar preço ou dar preferência a quem gera crédito integral.'))
    if r.get('mono_pago', 0) >= 100:
        pontos.append(('💰', 'Valor a recuperar agora', f'Foram pagos {_mil(r["mono_pago"])} de PIS/COFINS a mais em produtos que já tinham o imposto pago pela indústria.',
                       'O que fazer: pedir a restituição e conferir os 5 anos anteriores.'))
    tot_b = sum(b['valor'] for b in r['b_icms'])
    if tot_b >= 1000 and len(pontos) < 3:
        pontos.append(('📅', 'Benefícios de ICMS terminam em 2033', f'Hoje a empresa usa cerca de {_mil(tot_b)} por ano em benefícios de ICMS, que acabam com o fim do ICMS.',
                       'O que fazer: acompanhar a transição e os preços a partir de 2029.'))
    if r['compras'] and len(pontos) < 3 and not simples:
        pontos.append(('🧾', 'Crédito sobre as compras', 'Com a CBS e o IBS, o imposto pago nas compras, fretes e energia vira crédito integral.',
                       'O que fazer: exigir nota fiscal de todos os fornecedores.'))
    extras = ([('🏷️', 'IBS e CBS fora do DAS', 'A partir de 2027 a empresa pode recolher o IBS e a CBS fora do DAS, em vez de dentro dele.',
                'O que fazer: avaliar se os clientes da empresa são outras empresas.'),
               ('🤝', 'Crédito para quem compra', 'Quem compra de empresa do Simples só aproveita como crédito o que foi pago dentro do DAS.',
                'O que fazer: conversar com os principais clientes empresariais.')] if simples else
              [('🧾', 'Nota fiscal de tudo', 'Na Reforma, só gera crédito o que vem com nota fiscal e imposto destacado.',
                'O que fazer: exigir nota fiscal de todos os fornecedores e prestadores.')])
    extras.append(('📌', 'Acompanhamento', 'As alíquotas do IBS de 2029 em diante ainda serão fixadas.', 'O que fazer: refazer esta análise todo ano.'))
    for x in extras:
        if len(pontos) >= 3:
            break
        if all(x[1] != y[1] for y in pontos):
            pontos.append(x)
    cards2 = ''.join(f'<div class="card at an" style="animation-delay:{.2 + i * .12:.2f}s"><span class="ic">{ic}</span><h3>{_e(t)}</h3><p>{_e(d)}</p><div class="ac">{_e(a)}</div></div>'
                     for i, (ic, t, d, a) in enumerate(pontos[:3]))
    obs = (f'<b>Base:</b> {_e(r["mix_fonte"])}.' if r.get('mix_fonte') else '')
    if not r.get('mix_v'):
        barra = '<div class="sg" style="width:100%;background:#c9cdf0;color:#1f2550;font-size:16px">Produtos não identificados nos arquivos</div>'
        leg2 = ('<div style="grid-column:1/-1">Para mostrar quais produtos terão imposto zero ou desconto de 60%, é preciso o SPED Fiscal ou a EFD-Contribuições '
                'com o cadastro de produtos.</div>')
    t2 = f'''<section class="slide">{topo("Como ficam os seus produtos", 2)}<div class="body"><div class="q">Os seus produtos</div><h2>Como ficam as vendas da empresa na Reforma</h2>
      <div class="card an"><div class="barra">{barra}</div><div class="leg2" style="grid-template-columns:{max(fz,14):.1f}fr {max(f6,20):.1f}fr {max(fc,25):.1f}fr">{leg2}</div></div>
      <div class="g3" style="margin-top:22px">{cards2}</div>
      <div class="obs">{obs}</div></div>{rod}</section>'''

    # ---- tela 3 · regime
    c = r['comp']
    recs = r['par'].get('recs') if r['par'].get('recs') else r['recs_sugeridas']
    recs_html = ''.join(f'<li>{_e(x)}</li>' for x in recs if str(x).strip())
    if simples:
        bloco = f'''<div class="card an"><div class="lb">DAS por ano</div><div class="big num" data-v="{r["das"] or 0:.2f}">{_mil(r["das"] or 0)}</div>
          <div class="mut">alíquota efetiva de {_pct(r["simples"]["aliq"] if r.get("simples") else 0)} do faturamento</div>
          <p class="txt">No Simples Nacional, a Reforma não muda o cálculo do DAS: o PIS/COFINS dentro do DAS passa a ser CBS em 2027, e o ICMS/ISS vai virando IBS
          até 2033. A partir de 2027 a empresa pode escolher recolher o IBS e a CBS fora do DAS, o que dá crédito integral aos clientes que são empresas.</p></div>'''
        tit3, q3 = 'Simples Nacional na Reforma', 'Regime de tributação'
    else:
        tp, tr = c.get('tot_pres'), c.get('tot_real')
        if tp is not None:
            mx = max(tp, tr) or 1
            barras = (f'<div class="br"><span>Lucro Presumido</span><i style="width:{tp / mx * 62:.1f}%;background:#9aa0c4"></i><b class="num">{_mil(tp)}</b></div>'
                      f'<div class="br"><span>Lucro Real</span><i style="width:{tr / mx * 62:.1f}%;background:linear-gradient(90deg,#2b3270,#4f5bd5)"></i><b class="num">{_mil(tr)}</b></div>')
            d26, d27 = c['dif_2026'], c['dif_2027']
            melhor = 'Lucro Real' if d27 > 0 else 'Lucro Presumido'
            box = (f'<div class="g2b"><div class="eco"><div>Diferença hoje (2026)</div><b class="num">{_mil(abs(d26))}</b><small>por ano a favor do {"Lucro Real" if d26 > 0 else "Lucro Presumido"}</small></div>'
                   f'<div class="eco b"><div>A partir de 2027, com a CBS</div><b class="num">{_mil(abs(d27))}</b><small>por ano a favor do {melhor} · o PIS/COFINS deixa de existir nos dois regimes</small></div></div>')
            marg = ''
            if c.get('margem_eq') is not None and c.get('margem') is not None:
                marg = (f'<p class="txt">O Lucro Real compensa enquanto o lucro da empresa ficar <b>abaixo de cerca de {_pct(c["margem_eq"])} do faturamento</b>. '
                        f'{_e(c.get("frase_base") or "No último balanço")} ele foi de <b>{_pct(c["margem"])}</b>.</p>')
            bloco = f'<div class="card an"><div class="lb">Impostos federais por ano (IRPJ, CSLL e PIS/COFINS) · 2026</div>{barras}{box}{marg}</div>'
        else:
            bloco = ('<div class="card an"><div class="lb">Lucro Presumido × Lucro Real</div><p class="txt">Para comparar os dois regimes é preciso o lucro da empresa. '
                     'Com o balancete, o balanço (ECD) ou a ECF, esta tela mostra quanto a empresa pagaria em cada regime.</p></div>')
        tit3, q3 = 'Lucro Presumido ou Lucro Real?', 'Regime de tributação'
    passos = [('Dezembro/2026', 'Reunião de decisão do regime e revisão de preços'),
              ('Janeiro/2027', 'Início da CBS' + (' e do Imposto Seletivo' if mv.get('is_v') else '') + ' · opção pelo regime no 1º pagamento do ano'),
              ('2027', 'Acompanhar os primeiros meses com a CBS e o crédito das compras'),
              ('2029', 'Nova revisão: começa a troca do ICMS pelo IBS')]
    tl = ''.join(f'<div><b>{a}</b><span>{_e(b)}</span></div>' for a, b in passos)
    t3 = f'''<section class="slide s3">{topo(tit3, 3)}<div class="body"><div class="q">{q3}</div><h2>{tit3}</h2>
      <div class="g2c">{bloco}<div class="card dark an" style="animation-delay:.2s"><div class="q" style="color:#ff9d5c">Nossas recomendações</div><ol class="rec">{recs_html}</ol>
      <div class="ass">Liddera · Inteligência em Negócios</div></div></div>
      <div class="card an tlc" style="margin-top:22px;padding:20px 26px;animation-delay:.35s"><div class="q" style="margin-bottom:12px">Próximos passos</div><div class="tl">{tl}</div></div></div>{rod}</section>'''

    css = _CSS_BASE + '''
body{background:#dfe2ec}.slide{width:1600px;height:900px;margin:0 auto 26px;position:relative;overflow:hidden;background:#f4f5f9;box-shadow:0 10px 40px #1d225233}
body.print{background:#f4f5f9}body.print .slide{margin:0;box-shadow:none;page-break-after:always;break-after:page}
@page{size:1600px 900px;margin:0}
.top{height:118px;background:linear-gradient(110deg,#1d2252 0%,#2b3270 70%,#3a3f86 100%);display:flex;align-items:center;padding:0 56px;gap:20px;color:#fff;position:relative}
.top:after{content:"";position:absolute;left:0;right:0;bottom:0;height:5px;background:linear-gradient(90deg,#f26b2a,#ff9d5c)}
.lg img{width:74px;height:74px;border-radius:99px;display:block}
.top h1{margin:0;font-size:30px;font-weight:700}.top p{margin:4px 0 0;font-size:15px;color:#c9cdf0}
.top .pg{margin-left:auto;text-align:right;font-size:13px;color:#c9cdf0}.top .pg b{display:block;color:#fff;font-size:15px}
.body{padding:30px 56px 0}.q{font-size:15px;font-weight:700;color:#f26b2a;letter-spacing:.08em;text-transform:uppercase}
h2{font-size:30px;margin:6px 0 18px;font-weight:700}
.foot{position:absolute;left:56px;right:56px;bottom:16px;font-size:11.5px;color:#8a8fb0;display:flex;justify-content:space-between;gap:20px;border-top:1px solid #e1e3ee;padding-top:10px}
.card{background:#fff;border-radius:18px;box-shadow:0 8px 24px #1d22520f;padding:22px 26px}.dark{background:#1d2252;color:#fff}
.dark p{font-size:16.5px;line-height:1.55;color:#dfe2fb;margin:10px 0}.dark b{color:#fff}.dark .nota{font-size:14px;color:#c9cdf0;border-top:1px solid #ffffff26;padding-top:12px;margin-top:16px}
.g3{display:grid;grid-template-columns:repeat(3,1fr);gap:20px}.g2{display:grid;grid-template-columns:900px 1fr;gap:26px;margin-top:22px}
.g2c{display:grid;grid-template-columns:1.1fr 1fr;gap:26px}
.lb{font-size:15px;font-weight:600;color:#6b7099}.big{font-size:44px;font-weight:800;letter-spacing:-.5px}.mut{color:#6b7099;font-size:15px}
.vr{font-size:15px;font-weight:700}.bom{color:#15803d}.mau{color:#b91c1c}.neu{color:#6b7099}
.leg{display:flex;gap:22px;font-size:13px;font-weight:600;margin-bottom:4px}
.linha{animation:traco 1.6s .3s ease-out both}.pt{animation:sobe .5s both}.fade{animation:sobe 1s .8s both}
.barra{display:flex;height:74px;border-radius:14px;overflow:hidden}.sg{display:flex;align-items:center;justify-content:center;color:#fff;font-weight:800;font-size:20px;transform-origin:left;animation:cresceX 1s cubic-bezier(.2,.7,.2,1) both}
.leg2{display:grid;margin-top:14px;font-size:15px;line-height:1.45;gap:16px}
.at h3{margin:10px 0 8px;font-size:19px}.at p{margin:0;font-size:15.5px;line-height:1.5;color:#3d4270}
.ic{display:inline-grid;place-items:center;width:46px;height:46px;border-radius:14px;font-size:24px;background:#f1f2f8}
.ac{margin-top:14px;padding:10px 12px;border-radius:10px;background:#f4f5f9;font-size:14.5px;font-weight:600}
.obs{margin-top:14px;font-size:12.5px;color:#8a8fb0}
.br{display:flex;align-items:center;gap:14px;margin:12px 0}.br span{width:150px;font-weight:700;font-size:16px}.br i{display:block;height:30px;border-radius:8px;transform-origin:left;animation:cresceX 1s .3s both}.br b{font-size:18px}
.g2b{display:grid;grid-template-columns:1fr 1fr;gap:16px;margin-top:16px}.eco{background:#e8f7ef;border-radius:14px;padding:14px 18px;color:#15803d}.eco div{font-size:14px;font-weight:700}
.eco b{display:block;font-size:32px;font-weight:800}.eco small{font-size:12.5px}.eco.b{background:#eef0fb;color:#2b3270}
.txt{font-size:15px;line-height:1.5;color:#3d4270;margin:16px 0 0}
.rec{margin:10px 0 0;padding-left:22px;font-size:15px;line-height:1.42;color:#dfe2fb}.rec li{margin-bottom:8px}
.s3 h2{margin-bottom:12px}.s3 .card{padding:18px 24px}.s3 .tlc{margin-top:16px!important;padding:16px 24px!important}
.ass{margin-top:14px;padding-top:12px;border-top:1px solid #ffffff26;font-size:14px;color:#c9cdf0}
.tl{display:grid;grid-template-columns:repeat(4,1fr);position:relative}.tl:before{content:"";position:absolute;left:8px;right:8px;top:9px;height:3px;background:#e1e3ee}
.tl div{position:relative;padding:30px 18px 0 0}.tl div:before{content:"";position:absolute;left:0;top:0;width:20px;height:20px;border-radius:99px;background:#f26b2a;border:4px solid #fff;box-shadow:0 0 0 2px #f26b2a}
.tl b{display:block;font-size:16px}.tl span{display:block;font-size:14.5px;color:#4b5180;margin-top:4px;line-height:1.4}
'''
    return (f'<!doctype html><html lang="pt-BR"><head><meta charset="utf-8"><title>Planejamento Tributário · {_e(emp["nome"])}</title><style>{css}</style></head>'
            f'<body class="{"print" if imprimir else ""}">{t1}{t2}{t3}{"" if imprimir else _JS_CONTA}</body></html>')


# ------------------------------------------------------------------ HTML: painel / relatório técnico (escritório)
def html_tecnico(r, logo=''):
    emp, c = r['empresa'], r['comp']
    li = {x['ano']: x for x in r['linha']}
    simples = r['regime'] == 'simples'
    per = f'{_mes_br(r["periodo"][0])} a {_mes_br(r["periodo"][1])}' if r['periodo'][0] else '—'
    arq = r['arquivos']
    chips = ''.join(f'<span class="chip {"ok" if arq[k] else "no"}">{"✓ " + str(len(arq[k])) if arq[k] else "—"} {rot}</span>'
                    for k, rot in [('fiscal', 'SPED Fiscal'), ('efdc', 'EFD-Contribuições'), ('balancete', 'Balancete'), ('ecd', 'ECD'), ('ecf', 'ECF'), ('simples', 'Extrato do Simples')])
    t26, t27, t33 = li[2026]['total'], li[2027]['total'], li[2033]['total']
    kp = [('Receita anual', r['receita'], r['rec_origem']), ('Tributos sobre consumo hoje' if not simples else 'DAS por ano', t26,
           ('ICMS + PIS/COFINS' if not simples else 'extrato do Simples')),
          ('2027 · CBS', t27, f'{_brl(t27 - t26)} ({_pct((t27 / t26 - 1) * 100 if t26 else 0)})'),
          ('2033 · estimativa', t33, f'{_brl(t33 - t26)} ({_pct((t33 / t26 - 1) * 100 if t26 else 0)})')]
    if c.get('dif_2027') is not None and not simples:
        kp.append(('Real × Presumido (2027+)', c['dif_2027'], 'positivo = Real mais barato'))
    kpis = ''.join(f'<div class="k an" style="animation-delay:{i * .07:.2f}s"><small>{_e(a)}</small><b class="num" data-v="{v:.2f}" data-f="brl">{_brl(v)}</b><em>{_e(d)}</em></div>'
                   for i, (a, v, d) in enumerate(kp))
    # barras empilhadas
    mx = max([x['total'] for x in r['linha']] + [1]) * 1.12
    H = 260
    cores = [('icms', '#f59e0b', 'ICMS'), ('pc', '#94a3b8', 'PIS/COFINS'), ('cbs', '#4f46e5', 'CBS'), ('ibs', '#14b8a6', 'IBS'), ('das', '#2b3270', 'DAS')]
    cols = ''
    for i, x in enumerate(r['linha']):
        seg = ''
        for kk, cor, rot in cores:
            v = x.get(kk) or 0
            if v > 0:
                seg += f'<i style="height:{v / mx * H:.1f}px;background:{cor}" title="{rot}: {_brl(v)}"></i>'
        cols += (f'<div class="col"><b class="num">{_mil(x["total"]).replace("R$ ", "")}</b><div class="stk" style="animation-delay:{.1 + i * .08:.2f}s">{seg}</div>'
                 f'<span>{x["ano"]}</span></div>')
    leg = ''.join(f'<span><i style="background:{cor}"></i>{rot}</span>' for kk, cor, rot in cores if any((x.get(kk) or 0) > 0 for x in r['linha']))
    tab_anos = ''.join(f'<tr><td>{x["ano"]}</td><td class="r">{_brl(x.get("icms", 0))}</td><td class="r">{_brl(x.get("pc", 0))}</td>'
                       f'<td class="r">{_brl(x.get("cbs", 0))}<small>{_pct(x.get("aliq_cbs"), 1) if x.get("aliq_cbs") else ""}</small></td>'
                       f'<td class="r">{_brl(x.get("ibs", 0))}<small>{_pct(x.get("aliq_ibs"), 2) if x.get("aliq_ibs") else ""}</small></td><td class="r"><b>{_brl(x["total"])}</b></td></tr>'
                       for x in r['linha'])
    # memória IBS/CBS
    mv, mc = r.get('mix_v') or {}, r.get('mix_c') or {}
    fr = mv.get('fr', {100: 0, 60: 0, 0: 1})
    frc = mc.get('fr', fr)
    mem = f'''<table><tr><td>Débito por ponto de alíquota</td><td class="r">{_brl(r["deb_1"])}</td><td>receita × (cheia {_pct(fr[0] * 100)} + 40% × reduzida {_pct(fr[60] * 100)}; zero {_pct(fr[100] * 100)} sem débito)</td></tr>
      <tr><td>Crédito por ponto de alíquota</td><td class="r">{_brl(r["cred_1"])}</td><td>compras {_brl(r["compras"])} × (1 − {_pct(r["par"]["pct_simples"], 0)} do Simples) × mix das compras (cheia {_pct(frc[0] * 100)}, reduzida {_pct(frc[60] * 100)}) + fretes {_brl(r["fretes"])} + energia/comunicação {_brl(r["energia"])} + uso/ativo {_brl(r["ativo"])} + outras despesas {_brl(r["par"]["outras_desp"])}</td></tr>
      <tr><td><b>Líquido por ponto</b></td><td class="r"><b>{_brl(r["k"])}</b></td><td>CBS do ano = líquido × alíquota da CBS; IBS do ano = líquido × alíquota do IBS</td></tr></table>'''
    rank = ''.join(f'<tr><td>{_e(x["desc"] or "—")}<small>NCM {_e(x["ncm"])}</small></td><td><span class="pill {"z" if x["red"] >= 100 else "s" if x["red"] >= 60 else "c"}">'
                   f'{"Zero" if x["red"] >= 100 else "−60%" if x["red"] >= 60 else "Cheia"}</span>{" <span class=\'pill is\'>IS</span>" if x["is"] else ""}</td>'
                   f'<td>{_e(x["enq"])}<small>{_e(x["lei"])}</small></td><td class="r">{_brl(x["v"])}</td></tr>' for x in (mv.get('rank') or []))
    # benefícios
    bi = ''.join(f'<tr><td>{_e(b["tit"])}<small>{_e(b["det"])}{" · estimado" if b["est"] else ""}</small></td><td class="r">{_brl(b["base"]) if b["base"] else "—"}</td>'
                 f'<td class="r"><b>{_brl(b["valor"]) if b["valor"] else "—"}</b></td><td>termina em 2033 com o ICMS</td></tr>' for b in r['b_icms']) or \
        '<tr><td colspan="4" class="vz">Nenhum benefício de ICMS identificado no SPED Fiscal.</td></tr>'
    bp = ''.join(f'<tr><td><span class="pill {"z" if b["st"] == "ok" else "c" if b["st"] == "nao" else "s"}">{"aproveita" if b["st"] == "ok" else "não aproveita" if b["st"] == "nao" else "atenção"}</span> {_e(b["tit"])}'
                 f'<small>{_e(b["det"])}</small></td><td class="r">{_brl(b["base"]) if b["base"] else "—"}</td><td class="r"><b>{_brl(b["valor"]) if b["valor"] else "—"}</b></td></tr>' for b in r['b_pc']) or \
        '<tr><td colspan="3" class="vz">Sem EFD-Contribuições: benefícios de PIS/COFINS não analisados.</td></tr>'
    # Presumido × Real
    pr = c['pres']
    rl = c['real']
    if not simples:
        linhas_pr = [('Base do IRPJ', pr['base_ir'], rl.get('base_ir')), ('IRPJ (15% + adicional de 10%)', pr['irpj'], rl.get('irpj')),
                     ('Base da CSLL', pr['base_cs'], rl.get('base_cs')), ('CSLL (9%)', pr['csll'], rl.get('csll')),
                     ('PIS/COFINS', pr['pc'], rl.get('pc'))]
        trs = ''.join(f'<tr><td>{a}</td><td class="r">{_brl(b)}</td><td class="r">{_brl(cc) if cc is not None else "—"}</td></tr>' for a, b, cc in linhas_pr)
        if c.get('tot_pres') is not None:
            trs += f'<tr class="tt"><td>Total federal</td><td class="r">{_brl(c["tot_pres"])}</td><td class="r">{_brl(c["tot_real"])}</td></tr>'
        notas_pr = [f'Presunção: {_e(c["atividade"])} · IRPJ {_pct(c["p_ir"])} e CSLL {_pct(c["p_cs"])} da receita.',
                    (f'LC 224/2025: +10% na presunção sobre {_brl(c["excesso"])} (receita acima de R$ 5 milhões) — efeito de {_brl(c.get("efeito_lc224", 0))} no ano. '
                     'Há decisões judiciais afastando o acréscimo.' if c['excesso'] > 0 else 'Receita abaixo de R$ 5 milhões: sem o acréscimo da LC 224/2025.')
                    + ('' if c['lc224'] else ' (acréscimo desligado nos parâmetros)'),
                    f'PIS/COFINS no Presumido: {_e(pr["pc_orig"])}. No Real: {_e(rl["pc_orig"])} (créditos estimados {_brl(c["cred_nc"])}; '
                    f'{_pct(c["mono_c"] * 100, 0)} das compras são monofásicas e não dão crédito).',
                    f'Lucro do Real: {_e(c["lucro_orig"]) or "não informado"}' + (f' · adições {_brl(rl.get("ad_ir"))} e exclusões {_brl(rl.get("ex_ir"))} do LALUR (IRPJ).' if rl.get('com_lalur') else '.'),
                    (f'Ponto de equilíbrio: o Real compensa com lucro até {_pct(c["margem_eq"])} da receita (margem do balanço: {_pct(c["margem"])}).' if c.get('margem') is not None else '')]
        db = c.get('dre_base')
        dre_html = ''
        if db:
            lb = [('Receita bruta', db.get('receita_bruta')), ('(−) Deduções', -(db.get('deducoes') or 0)), ('(−) Custos (CMV)', -(db.get('custos') or 0)),
                  ('(−) Despesas', -(db.get('despesas') or 0))]
            if db.get('outras_receitas'):
                lb.append(('Outras receitas', db['outras_receitas']))
            lb += [('Lucro antes do IRPJ e da CSLL', db.get('lucro_antes')), ('(−) IRPJ/CSLL provisionados', -(db.get('ircs') or 0)), ('Lucro líquido', db.get('lucro_liquido'))]
            dre_html = (f'<h2 style="margin-top:14px">DRE da base escolhida · {_e(c["lucro_orig"])}</h2><table>' +
                        ''.join(f'<tr{" class=tt" if "Lucro" in a else ""}><td>{a}</td><td class="r">{_brl(v or 0)}</td></tr>' for a, v in lb) + '</table>')
        sec_pr = f'''<section class="card an" id="regime"><h2>Lucro Presumido × Lucro Real</h2><table><tr><th></th><th class="r">Lucro Presumido</th><th class="r">Lucro Real</th></tr>{trs}</table>
          {f'<div class="kk"><div><small>Diferença 2026 (positivo = Real mais barato)</small><b>{_brl(c["dif_2026"])}</b></div><div><small>Diferença 2027 em diante (só IRPJ/CSLL)</small><b>{_brl(c["dif_2027"])}</b></div><div><small>Sem o acréscimo da LC 224</small><b>{_brl(c["dif_2027"] - c.get("efeito_lc224", 0))}</b></div></div>' if c.get("dif_2026") is not None else ''}
          <ul class="nt">{''.join(f'<li>{x}</li>' for x in notas_pr if x)}</ul>{dre_html}</section>'''
    else:
        s = r.get('simples') or {}
        tb = ''.join(f'<tr><td>{k.upper()}</td><td class="r">{_brl(v)}</td></tr>' for k, v in (s.get('tributos') or {}).items() if v)
        sec_pr = f'''<section class="card an" id="regime"><h2>Simples Nacional</h2><p>DAS anual {_brl(s.get("das"))} · alíquota efetiva {_pct(s.get("aliq"))}.</p>
          {f'<table><tr><th>Tributo no DAS (anual)</th><th class="r">Valor</th></tr>{tb}</table>' if tb else '<p class="vz">O extrato não trouxe a divisão por tributo.</p>'}
          <ul class="nt"><li>2027: o PIS/COFINS dentro do DAS passa a ser CBS; 2029 a 2033: ICMS/ISS do DAS vira IBS gradualmente.</li>
          <li>Opção de recolher IBS/CBS fora do DAS (regime regular): {'calculada com as compras do SPED Fiscal' if s.get('com_compras') else 'sem compras nos arquivos — créditos não considerados'}.</li></ul></section>'''
    avs = ''.join(f'<li>{_e(a)}</li>' for a in r['avisos']) or '<li>Sem observações.</li>'
    par = r['par']
    premissas = f'''<ul class="nt"><li>Regime considerado: <b>{_regime_rot(r["regime"])}</b>{" (detectado nos arquivos)" if par["regime"] == "auto" else " (escolhido nos parâmetros)"}.</li>
      <li>Valores anuais = meses dos arquivos levados a 12 meses. ICMS: obrigações a recolher do SPED ({_e(r["icms_origem"]) or "—"}).</li>
      <li>Proporção dos produtos: {_e(r["mix_fonte"]) or "sem produtos identificados"}. Enquadramento pelo NCM (LC 214/2025: Anexos I, VII, VIII, IX e XV e arts. 133, 147 e 148).</li>
      <li>CBS: 2027–2028 {_pct(10.4)} (referência de 10,5% da Resolução do Senado nº 61/2026, menos 0,1 ponto); 2029 em diante {_pct(CBS_REF)}. IBS: 0,1% em 2027–2028;
      {_pct(par["ibs"])} estimado para 2033 (ainda não fixado), com 10%, 20%, 30% e 40% dele em 2029–2032 enquanto o ICMS cai a 90%, 80%, 70% e 60% (EC 132/2023).</li>
      <li>2026: CBS 0,9% e IBS 0,1% de teste, compensados — sem custo.</li>
      <li>Compras de fornecedores do Simples: {_pct(par["pct_simples"], 0)} (sem crédito, conservador). Outras despesas com crédito: {_brl(par["outras_desp"])}.</li>
      <li>Imposto Seletivo: só sinalizado pelo NCM (lista da Calculadora oficial da RFB); o valor não entra nos totais.</li></ul>'''
    css = _CSS_BASE + '''
body{padding:0 0 40px}.hd{background:linear-gradient(110deg,#1d2252,#2b3270 70%,#3a3f86);color:#fff;padding:22px 34px;display:flex;gap:18px;align-items:center;position:relative}
.hd:after{content:"";position:absolute;left:0;right:0;bottom:0;height:4px;background:linear-gradient(90deg,#f26b2a,#ff9d5c)}
.hd img{width:58px;height:58px;border-radius:99px}.hd h1{margin:0;font-size:22px}.hd p{margin:3px 0 0;color:#c9cdf0;font-size:13px}
.hd .tg{margin-left:auto;font-size:11px;font-weight:800;letter-spacing:.1em;background:#ffffff1f;padding:5px 10px;border-radius:8px}
.wr{max-width:1320px;margin:0 auto;padding:18px 24px}.chips{display:flex;gap:8px;flex-wrap:wrap;margin-bottom:14px}
.chip{font-size:12px;font-weight:700;padding:6px 10px;border-radius:9px;background:#fff;box-shadow:0 1px 3px #0f17400f}.chip.ok{color:#15803d}.chip.no{color:#9aa0c4}
.kpis{display:grid;grid-template-columns:repeat(auto-fit,minmax(200px,1fr));gap:12px;margin-bottom:14px}
.k{background:#fff;border-radius:14px;padding:14px 16px;box-shadow:0 4px 14px #1d22520f;border-top:4px solid #4f46e5}.k small{display:block;font-size:11.5px;color:#6b7099;font-weight:700}
.k b{display:block;font-size:20px;margin:4px 0 2px}.k em{font-style:normal;font-size:11.5px;color:#8a8fb0}
.card{background:#fff;border-radius:16px;box-shadow:0 4px 14px #1d22520f;padding:18px 20px;margin-bottom:14px}h2{margin:0 0 10px;font-size:17px}
.g2{display:grid;grid-template-columns:1fr 1fr;gap:14px}
.chart{display:flex;align-items:flex-end;gap:14px;height:310px;padding:20px 8px 0;border-bottom:1px solid #e6e8f2}
.col{flex:1;display:flex;flex-direction:column;align-items:center;justify-content:flex-end;gap:6px}.col b{font-size:12px}
.col span{font-size:12px;font-weight:700;color:#6b7099;margin-top:4px}.stk{width:100%;max-width:64px;display:flex;flex-direction:column-reverse;transform-origin:bottom;animation:cresceY .9s cubic-bezier(.2,.7,.2,1) both}
.stk i{display:block;border-radius:3px;margin-top:2px}.lgd{display:flex;gap:14px;font-size:12px;color:#5b6488;margin:8px 0}.lgd i{display:inline-block;width:10px;height:10px;border-radius:3px;margin-right:6px}
table{width:100%;border-collapse:collapse;font-size:12.8px}th{text-align:left;font-size:10.5px;letter-spacing:.05em;text-transform:uppercase;color:#7a83a6;padding:8px;border-bottom:1px solid #eef0f6}
td{padding:8px;border-bottom:1px solid #f3f4f9;vertical-align:top}td small{display:block;color:#8a93b4;font-size:11px}.r{text-align:right}.tt td{font-weight:800;border-top:2px solid #e6e8f2}
.pill{display:inline-block;font-size:11px;font-weight:800;padding:2px 8px;border-radius:99px}.pill.z{background:#dcfce7;color:#15803d}.pill.s{background:#e0e7ff;color:#3730a3}
.pill.c{background:#fee2e2;color:#b91c1c}.pill.is{background:#fef3c7;color:#a16207}
.nt{margin:10px 0 0;padding-left:18px;font-size:12.5px;color:#4b5180;line-height:1.55}.vz{color:#9aa0c4}
.kk{display:grid;grid-template-columns:repeat(3,1fr);gap:10px;margin-top:12px}.kk div{background:#f4f5f9;border-radius:12px;padding:10px 12px}.kk small{display:block;font-size:11px;color:#6b7099;font-weight:700}.kk b{font-size:17px}
.nav{position:sticky;top:0;z-index:5;background:#f4f5f9ee;backdrop-filter:blur(6px);display:flex;gap:6px;padding:8px 0;margin-bottom:8px}.nav a{font-size:12.5px;font-weight:700;color:#4b5180;text-decoration:none;background:#fff;padding:6px 12px;border-radius:9px}
'''
    return f'''<!doctype html><html lang="pt-BR"><head><meta charset="utf-8"><title>Relatório técnico · Planejamento Tributário · {_e(emp["nome"])}</title><style>{css}</style></head><body>
<div class="hd">{f'<img src="{logo}">' if logo else ''}<div><h1>Planejamento Tributário · relatório técnico</h1><p>{_e(emp["nome"])}{" · CNPJ " + _e(emp["cnpj"]) if emp["cnpj"] else ""} · {_regime_rot(r["regime"])} · {per}</p></div><span class="tg">USO INTERNO</span></div>
<div class="wr"><div class="chips">{chips}</div><div class="nav"><a href="#transicao">Transição</a><a href="#produtos">Produtos</a><a href="#beneficios">Benefícios</a><a href="#regime">Regime</a><a href="#premissas">Premissas</a></div>
<div class="kpis">{kpis}</div>
<section class="card an" id="transicao"><h2>Tributos sobre consumo, ano a ano</h2><div class="lgd">{leg}</div><div class="chart">{cols}</div>
<table style="margin-top:12px"><tr><th>Ano</th><th class="r">ICMS</th><th class="r">PIS/COFINS</th><th class="r">CBS</th><th class="r">IBS</th><th class="r">Total</th></tr>{tab_anos}</table>
<h2 style="margin-top:16px">Memória do IBS/CBS</h2>{mem}</section>
<section class="card an" id="produtos"><h2>Produtos e enquadramento na LC 214/2025 <small style="font-weight:500;color:#7a83a6">· {_e(r["mix_fonte"])}</small></h2>
<table><tr><th>Produto</th><th>Faixa</th><th>Enquadramento</th><th class="r">Valor no período</th></tr>{rank or '<tr><td colspan="4" class="vz">Sem produtos identificados.</td></tr>'}</table></section>
<div class="g2" id="beneficios"><section class="card an"><h2>Benefícios de ICMS em uso</h2><table><tr><th>Benefício</th><th class="r">Base anual</th><th class="r">Valor anual</th><th>Na Reforma</th></tr>{bi}</table></section>
<section class="card an"><h2>PIS/COFINS · aproveita ou não</h2><table><tr><th>Item</th><th class="r">Receita anual</th><th class="r">Valor</th></tr>{bp}</table></section></div>
{sec_pr}
<section class="card an" id="premissas"><h2>Premissas e base legal</h2>{premissas}<h2 style="margin-top:14px">Observações sobre os arquivos</h2><ul class="nt">{avs}</ul></section>
</div>{_JS_CONTA}</body></html>'''


# ------------------------------------------------------------------ CLI
def main_cli(argv):
    def opt(nm):
        return argv[argv.index(nm) + 1] if nm in argv and argv.index(nm) + 1 < len(argv) else None
    js = opt('--json')
    try:
        fase = opt('--fase') or 'ler'
        if fase == 'ler':
            with open(opt('--lista'), encoding='utf-8') as fh:
                caminhos = json.load(fh)
            out = ler(caminhos)
        else:
            with open(opt('--dados'), encoding='utf-8') as fh:
                dados = json.load(fh)
            par = {}
            if opt('--param'):
                with open(opt('--param'), encoding='utf-8') as fh:
                    par = json.load(fh)
            res = calcular(dados, par)
            logo = ''
            try:
                import __main__ as _m
                logo = _m._logo_uri() if hasattr(_m, '_logo_uri') else ''
            except Exception:  # noqa: BLE001
                pass
            if opt('--html'):
                with open(opt('--html'), 'w', encoding='utf-8') as fh:
                    fh.write(html_tecnico(res, logo))
            if opt('--cliente'):
                with open(opt('--cliente'), 'w', encoding='utf-8') as fh:
                    fh.write(html_cliente(res, logo, imprimir='--imprimir' in argv))
            out = {'resumo': {'empresa': res['empresa'], 'regime': res['regime'], 'regime_auto': res['regime_auto'],
                              'receita': res['receita'], 'avisos': res['avisos'], 'periodo': res['periodo'],
                              'bases_lucro': res['comp'].get('bases') or [], 'base_lucro': res['comp'].get('base') or ''},
                   'recs_sugeridas': res['recs_sugeridas']}
    except Exception as e:  # noqa: BLE001
        import traceback
        out = {'erro': f'{e}', 'tb': traceback.format_exc()[-1500:]}
    if js:
        with open(js, 'w', encoding='utf-8') as fh:
            json.dump(out, fh, ensure_ascii=False)
    return 0


if __name__ == '__main__':
    sys.exit(main_cli(sys.argv[1:]))
