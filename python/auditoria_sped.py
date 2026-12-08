# -*- coding: utf-8 -*-
"""Auditoria do SPED Fiscal (menu Fiscal) — tributação do ICMS de TODAS as notas: entradas (NF-e) e saídas (NF-e e NFC-e).

Para empresas do Lucro Real e do Presumido (EFD ICMS/IPI). Só lê: nada no SPED é alterado. Cada item recebe:
  LEGENDA      como o produto é tributado em RO pelo NCM: S.T (Anexo VI) · Isento (Anexo I) · Redução de BC (Anexo II) ·
               Diferido (Anexo III) · Suspenso (Anexo V) · Monofásico (combustível) · Tributado
  CONDICIONAL  a exceção/condição da regra (alíquota específica, condição do benefício, etc.)
  RESULTADO    Correto (bate com a regra geral ou com a exceção da CONDICIONAL) · Divergente (não bate com nenhuma)
  APONTAMENTO  o que está errado e o que seria o certo; BASE LEGAL.

Fontes das regras (só texto vigente; revogados e redações anteriores fora):
  S.T          RICMS/RO, Anexo VI, Parte 2 — st_ro_dados.py (consolidado até o decreto indicado em VERSAO)
  Benefícios   RICMS/RO, Anexos I, II, III e V — ricms_ro_benef.py
  Alíquotas    Lei 688/96, art. 27, I (internas) e art. 27-A (Fecoep); Resoluções do Senado 22/89 e 13/12 (interestaduais)
  Entradas     as regras da Análise Tributária (auditoria_tributacao.py): S.T, crédito, alíquota, DIFAL, combustível, cadastro

Itens: entradas pelo C170; saídas pelo C170 quando existe; senão pelo XML da nota (NF-e de emissão própria e NFC-e
normalmente não têm C170). Nota de saída sem C170 e sem XML entra no resumo como "sem itens".
"""
import os
import re
import sys
import json
import html as _h
from collections import Counter, defaultdict
import xml.etree.ElementTree as ET

import auditoria_tributacao as AT
import ricms_ro_benef as BEN

NS = '{http://www.portalfiscal.inf.br/nfe}'
CANC = {'02', '03', '04', '05'}
ORDEM = {'Correto': 0, 'Nota': 0, 'Divergente': 2}
LEGENDAS = ['S.T', 'Tributado', 'Uso e consumo', 'Redução de BC', 'Isento', 'Diferido', 'Suspenso', 'Monofásico']
LEG_ANEXO = {'S.T': 'Anexo VI', 'Redução de BC': 'Anexo II', 'Isento': 'Anexo I', 'Diferido': 'Anexo III', 'Suspenso': 'Anexo V'}
# saídas que são venda/transferência de mercadoria (onde a tributação do produto se aplica)
VENDA_FIM = {'101', '102', '103', '104', '105', '106', '109', '110', '111', '112', '113', '114', '115', '116', '117', '118', '119',
             '120', '122', '123', '124', '125', '151', '152', '153', '155', '156', '401', '402', '403', '405', '408', '409',
             '651', '652', '653', '654', '655', '656', '667', '910', '911'}
FIM_ST_SUBST = {'401', '402', '403', '408', '409'}          # saída do substituto (retém)
CST_SEM_DEBITO = {'40', '41', '50', '51', '60', '61', '30'}


def _n(s):
    return AT._n(s)


def _fm(v):
    return AT._fm(v)


def _pc(v):
    return AT._pc(v)


def _br(d):
    d = d or ''
    if len(d) == 8 and d.isdigit():
        return f'{d[:2]}/{d[2:4]}/{d[4:]}'
    if len(d) >= 10 and d[4] == '-':
        return f'{d[8:10]}/{d[5:7]}/{d[:4]}'
    return d


def _aaaammdd(d):
    d = d or ''
    if len(d) == 8 and d.isdigit():
        return d[4:] + d[2:4] + d[:2]
    if len(d) >= 10 and d[4] == '-':
        return d[:4] + d[5:7] + d[8:10]
    return ''


# ------------------------------------------------------------------ legenda (como o NCM é tributado em RO)
_ST = None


def _st():
    global _ST
    if _ST is None:
        lista, rev, mod = AT._tabela_st()
        _ST = (lista, rev, getattr(mod, 'VERSAO', ''))
    return _ST


def _benef(ncm, data8):
    """Benefício vigente para o NCM na data (aaaammdd): a regra de prefixo mais longo."""
    best, tam = None, 0
    for r in BEN.REGRAS:
        if r.get('ate') and data8 and data8 > r['ate']:
            continue
        if r.get('so_importacao'):          # só importação do exterior: não vale para compra/venda no país
            continue
        for p in r.get('ncm') or []:
            if ncm.startswith(p) and len(p) > tam:
                best, tam = r, len(p)
    return best


# posições de NCM que a tabela da S.T cita inteiras, mas que reúnem produtos de vários tipos — ex.: 2106.90 está na Tabela IV
# (bebidas energéticas e hidroeletrolíticas), mas também é gelatina, pó para sobremesa, complemento alimentar…: só com o CEST
from st_entrada_ro import AMPLOS      # posições amplas da lista da ST (2106.90, 2106, 1806, 1901, 2207): só com o CEST


def _st_item(ncm, cest):
    """(regra S.T, por_cest_so) — mesma regra do Corretor (st_entrada_ro.produto_st): nas tabelas de produto específico
    (bebidas, cigarros, cimento, pneus, alimentos, higiene, sorvetes, tintas, combustíveis e lâmpadas) basta o NCM; nas de SEGMENTO
    (II autopeças, XI construção, XIII elétricos, XIV medicamentos, XXIV/XXV veículos) e no plástico (cap. 39) o mesmo NCM serve a
    produtos fora do segmento, então só é S.T quando o item traz o CEST da tabela. Sem CEST, devolve a regra em por_cest_so
    para a CONDICIONAL."""
    import st_entrada_ro as SE
    r, _mot = SE.produto_st(ncm, cest)
    if r and _mot.startswith('NCM') and any(ncm.startswith(p) and p in AMPLOS for p in r['ncm']):
        return None, r                  # NCM amplo (ex.: 2106.90 = preparações alimentícias diversas): só com o CEST
    if r:
        return r, None
    lista, _rev, _v = _st()
    m = AT._melhor(ncm, lista)
    if m and m['tab'] in ('VII', 'X'):  # combustíveis/lubrificantes e lâmpadas: o NCM já define o produto (o monofásico é tratado antes)
        return m, None
    return None, m


_APLICACAO = re.compile(r'para (o |a |os |as )?(uso|utiliza|aproveitamento|emprego|fins|tratamento|atendimento|prestação|produção|enfrentamento|'
                        r'fracionamento|diagnóstico)|destinad|utilizad[oa]s? (no|na|em|exclusivamente)|empregad|aplicad|industriais|agrícolas|'
                        r'Convênio ICMS 52/91|efetuad[oa]s? pel|realizad[oa]s? (pel|por|no âmbito|n[oa]s? )', re.I)


def _benef_direto(r):
    """O benefício vale para QUALQUER produto com o NCM (o NCM define o produto)? Senão — depende do destinatário, da
    aplicação/segmento (ex.: máquinas industriais do Conv. 52/91, energia solar, hospitais) ou de condição fora da nota —, o
    produto fica "Tributado" e o benefício vai para a CONDICIONAL (vale como exceção)."""
    if r.get('anexo') == 'I' and 'Tabela' in (r.get('desc') or ''):      # isenção por lista descritiva: o NCM sozinho não basta
        return False
    return not r.get('condicionado') and not _APLICACAO.search(r.get('desc') or '') and len(r.get('ncm') or []) <= 30


def _pcu(v):
    return _pc(v).replace(' ', '')


def legenda(ncm, data8, dt_ini, cest=''):
    """(legenda, condicional, base_legal, info)  info = {'st': regra, 'benef': regra, 'aliq': (a, rot, disp, ver)}
    CONDICIONAL no estilo da planilha da equipe: curta, em maiúsculas, só quando há exceção à regra do produto
    (ex.: "CFOP 5405 CST 60 ALIQUOTA 0 QUANDO AUTOPEÇAS (CEST 01.999.00)", "ALIQUOTA 12%")."""
    lista, rev, _v = _st()
    info = {}
    cond = []
    if not ncm:
        return 'Tributado', 'PRODUTO SEM NCM NO CADASTRO (0200)', 'Guia Prático da EFD, registro 0200', info
    a = AT._aliq_interna(ncm, dt_ini)
    info['aliq'] = a
    if a[1] != 'demais produtos':
        cond.append(f'ALIQUOTA {_pcu(a[0])}')
    if ncm.startswith(AT.COMB_MONO):
        return 'Monofásico', 'CST 61 - ICMS MONOFASICO', 'LC 192/2022; Convênios ICMS 199/2022 e 15/2023', info
    m, so_cest = _st_item(ncm, cest)
    cest_n = re.sub(r'\D', '', cest or '')
    if not m and cest_n:
        # o CEST do próprio item identifica o produto: se é um CEST que saiu da S.T, a regra é essa — sem condicional de
        # outro segmento (ex.: isotônico CEST 03.015.00 não é "sorvete", refrigerante CEST 03.011.00 não é "bebida S.T").
        rv_c = next((r for r in rev if re.sub(r'\D', '', r.get('cest', '')) == cest_n), None)
        if rv_c:
            info['st_rev'] = rv_c
            cond.append(f"SAIU DA S.T{(' EM ' + rv_c['revogado_em']) if rv_c.get('revogado_em') else ''} (CEST {rv_c['cest']})")
            return 'Tributado', ' · '.join(cond), f'Lei 688/96, {a[2]}', info
        if so_cest and re.sub(r'\D', '', so_cest.get('cest', '')) != cest_n:
            so_cest = None                 # o CEST informado não é o do segmento: a exceção não se aplica a este item
    if so_cest:
        info['st_cest'] = so_cest
        seg = (getattr(AT._tabela_st()[2], 'TABELAS', {}).get(so_cest['tab'], {}) or {}).get('nome', '')
        cond.insert(0, f"CFOP 5405 CST 60 ALIQUOTA 0 QUANDO {seg.upper() or 'TABELA ' + so_cest['tab']} (CEST {so_cest['cest']})")
    if m:
        info['st'] = m
        base = f"RICMS/RO, Anexo VI, Parte 2, Tabela {m['tab']} (CEST {m['cest']})"
        return 'S.T', ' · '.join(cond), base, info
    b = _benef(ncm, data8)
    if b and not _benef_direto(b):
        info['benef_cond'] = b
        cst_b = {'I': 'CST 40', 'II': 'CST 20', 'III': 'CST 51', 'V': 'CST 50'}[b['anexo']]
        cond.insert(0, f"{cst_b}{(' CARGA ' + _pcu(b['carga'])) if b.get('carga') else ''} QUANDO SE ENQUADRAR NO ANEXO {b['anexo']}, "
                       f"PARTE {b['parte']}, ITEM {b['item']}")
        b = None
    if b:
        info['benef'] = b
        leg = {'I': 'Isento', 'II': 'Redução de BC', 'III': 'Diferido', 'V': 'Suspenso'}[b['anexo']]
        if b['anexo'] == 'II':
            c = 'CST 20' + (f" CARGA {_pcu(b['carga'])}" if b.get('carga') else (f" REDUÇÃO DE BASE {_pcu(b['reducao'])}" if b.get('reducao') else ''))
        else:
            c = {'I': 'CST 40', 'III': 'CST 51', 'V': 'CST 50'}[b['anexo']]
        cond.insert(0, c)
        base = f"RICMS/RO, Anexo {b['anexo']}, Parte {b['parte']}, item {b['item']}"
        return leg, ' · '.join(x for x in cond if x), base, info
    mr = None if any(ncm.startswith(p) for p in AMPLOS) else AT._melhor(ncm, rev)
    if mr:
        info['st_rev'] = mr
        cond.append(f"SAIU DA S.T{(' EM ' + mr['revogado_em']) if mr.get('revogado_em') else ''}")
    return 'Tributado', ' · '.join(cond), f'Lei 688/96, {a[2]}', info


# ------------------------------------------------------------------ leitura: SPED (entradas e saídas) + XMLs
def ler_sped(texto):
    """emp, notas, itens  (itens só do C170; nota sem C170 fica com 'tem_item' False e os C190)"""
    linhas = texto.split('\n')
    cut = next((i for i, l in enumerate(linhas) if l.startswith('|9999|')), None)
    if cut is not None:
        linhas = linhas[:cut + 1]
    emp, p0200, p0150 = {}, {}, {}
    notas, itens = [], []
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
            p0150[c[2]] = {'nome': c[3], 'cnpj': c[5] or c[6], 'mun': c[8] if len(c) > 8 else ''}
        elif r == '0200':
            p0200[c[2]] = {'desc': c[3], 'tipo': c[7] if len(c) > 7 else '', 'ncm': re.sub(r'\D', '', c[8] if len(c) > 8 else ''),
                           'cest': c[13] if len(c) > 13 else ''}
        elif r == 'C100':
            nota = None
            if c[6] in CANC or c[5] not in ('55', '65'):
                continue
            part = p0150.get(c[4], {})
            ch = c[9] or ''
            nota = {'idx': len(notas), 'es': 'E' if c[2] == '0' else 'S', 'emissao': c[3], 'mod': c[5], 'num': c[8], 'ser': c[7],
                    'chave': ch, 'dt': c[10], 'dt_es': c[11], 'part': part.get('nome', ''), 'part_doc': part.get('cnpj', ''),
                    'uf': AT.UF_IBGE.get((part.get('mun') or '')[:2], ''), 'vl': _n(c[12]), 'tem_item': False, 'c190': [], 'c197': []}
            notas.append(nota)
        elif nota is None:
            continue
        elif r == 'C170':
            nota['tem_item'] = True
            p = p0200.get(c[3], {})
            itens.append(dict(nota_idx=nota['idx'], item=c[2], cod=c[3], desc=p.get('desc') or c[4], ncm=p.get('ncm', ''),
                              cest=p.get('cest', ''), tipo=p.get('tipo', ''), cst=(c[10] or '').zfill(3), cfop=c[11], vl=_n(c[7]) - _n(c[8]),
                              bc=_n(c[13]), aliq=_n(c[14]), icms=_n(c[15]), bcst=_n(c[16]), st=_n(c[18]), fonte='SPED',
                              ipi=_n(c[24]) if len(c) > 24 else 0.0, cstpis=c[25] if len(c) > 25 else '',
                              vpis=_n(c[30]) if len(c) > 30 else 0.0, vcof=_n(c[36]) if len(c) > 36 else 0.0, nat=c[12],
                              num_item=c[2], sem_item=False))
        elif r == 'C190':
            nota['c190'].append({'cst': c[2], 'cfop': c[3], 'aliq': _n(c[4]), 'vl': _n(c[5]), 'bc': _n(c[6]), 'icms': _n(c[7])})
        elif r == 'C197':
            nota['c197'].append(c[2])
    return emp, notas, itens


def _t(el, path):
    x = el.find(path) if el is not None else None
    return (x.text or '').strip() if x is not None and x.text else ''


def ler_xml(txt):
    """Nota (NF-e/NFC-e) com os itens e o ICMS de cada item, ou None."""
    try:
        root = ET.fromstring(txt.encode('utf-8') if isinstance(txt, str) else txt)
    except ET.ParseError:
        return None
    inf = root.find(f'.//{NS}infNFe')
    if inf is None:
        return None
    ide, emit, dest = inf.find(f'{NS}ide'), inf.find(f'{NS}emit'), inf.find(f'{NS}dest')
    chave = (inf.get('Id') or '')[3:]
    doc = {'chave': chave, 'mod': _t(ide, f'{NS}mod'), 'num': _t(ide, f'{NS}nNF'), 'ser': _t(ide, f'{NS}serie'),
           'data': (_t(ide, f'{NS}dhEmi') or _t(ide, f'{NS}dEmi'))[:10], 'tp': _t(ide, f'{NS}tpNF'),
           'emit': _t(emit, f'{NS}CNPJ') or _t(emit, f'{NS}CPF'), 'dest_nome': _t(dest, f'{NS}xNome'),
           'dest_doc': _t(dest, f'{NS}CNPJ') or _t(dest, f'{NS}CPF'), 'dest_uf': _t(dest, f'{NS}enderDest/{NS}UF'),
           'ind_ie': _t(dest, f'{NS}indIEDest'), 'itens': [],
           'inf_cpl': _t(inf.find(f'{NS}infAdic'), f'{NS}infCpl')}
    for det in inf.findall(f'{NS}det'):
        p = det.find(f'{NS}prod')
        g = det.find(f'{NS}imposto/{NS}ICMS')
        ic = list(g)[0] if g is not None and len(g) else None
        cst = _t(ic, f'{NS}CST') or _t(ic, f'{NS}CSOSN')
        doc['itens'].append({'item': det.get('nItem') or '', 'cod': _t(p, f'{NS}cProd'), 'desc': _t(p, f'{NS}xProd'),
                             'ncm': _t(p, f'{NS}NCM'), 'cest': _t(p, f'{NS}CEST'), 'cfop': _t(p, f'{NS}CFOP'),
                             'vl': _n(_t(p, f'{NS}vProd')) - _n(_t(p, f'{NS}vDesc')),
                             'cst': (_t(ic, f'{NS}orig') or '0') + cst if cst else '', 'csosn': len(cst) == 3,
                             'bc': _n(_t(ic, f'{NS}vBC')), 'aliq': _n(_t(ic, f'{NS}pICMS')), 'icms': _n(_t(ic, f'{NS}vICMS')),
                             'pred': _n(_t(ic, f'{NS}pRedBC')), 'st': _n(_t(ic, f'{NS}vICMSST')), 'cbenef': _t(p, f'{NS}cBenef')})
    return doc


def ler_xmls(caminhos):
    from fiscal_core import coletar_xmls, _read_text
    docs, lidos, erros = {}, 0, 0
    for c in coletar_xmls(caminhos or []):
        try:
            d = ler_xml(_read_text(c))
        except Exception:
            d = None
        if not d or not d['chave']:
            erros += 1 if d is None else 0
            continue
        lidos += 1
        docs[d['chave']] = d
    return docs, lidos, erros


# ------------------------------------------------------------------ regras das saídas
def _auditar_saida(it, nota, dt_ini, leg, info):
    """[(resultado, tema, texto, base, impacto)]  impacto > 0: ICMS a menor (risco); < 0: ICMS pago a mais."""
    ach = []
    cf, cst = it['cfop'] or '', (it['cst'] or '').zfill(3)
    fim, cst2, orig = cf[1:], cst[-2:], cst[:1]
    if it.get('csosn'):
        return []
    venda = fim in VENDA_FIM
    interna, inter = cf[:1] == '5', cf[:1] == '6'
    # conta do ICMS
    if it['bc'] > 0 and it['aliq'] > 0 and abs(round(it['bc'] * it['aliq'] / 100, 2) - it['icms']) > 0.05:
        ach.append(('Divergente', 'Cálculo', f"ICMS do item ({_fm(it['icms'])}) diferente de base × alíquota ({_fm(it['bc'] * it['aliq'] / 100)})",
                    'Guia Prático da EFD ICMS/IPI, registro C170', round(it['bc'] * it['aliq'] / 100 - it['icms'], 2)))
    if not venda:
        return ach
    a_int = info.get('aliq') or AT._aliq_interna(it['ncm'] or '', dt_ini)
    # combustível monofásico
    if leg == 'Monofásico':
        if cst2 not in ('61', '60', '02', '15', '53'):
            ach.append(('Divergente', 'Combustível', f'Combustível com CST {cst}: no ICMS monofásico a saída usa CST 61',
                        'LC 192/2022; Convênios ICMS 199/2022 e 15/2023', 0.0))
        return ach
    # ---- produto da S.T de RO
    if leg == 'S.T' and interna:
        tab = f"Tabela {info['st']['tab']}, CEST {info['st']['cest']}"
        if fim in FIM_ST_SUBST or cst2 in ('10', '70'):
            if it['st'] <= 0 and cst2 in ('10', '70'):
                ach.append(('Divergente', 'S.T sem retenção', f'Saída como substituto (CST {cst}) sem ICMS-ST retido no item: com CST {cst} o item '
                            'tem que trazer a base e o ICMS-ST retido', f'RICMS/RO, Anexo VI ({tab})', 0.0))
        elif it['icms'] > 0:
            ach.append(('Divergente', 'S.T saiu com ICMS próprio', f"Produto da S.T de RO ({tab}) saiu com CST {cst} e ICMS próprio de R$ {_fm(it['icms'])}: "
                        f'na saída do substituído o certo é CFOP 5405 e CST {orig}60, sem débito (o ICMS já foi pago na entrada).',
                        f'RICMS/RO, Anexo VI, Parte 2 ({tab})', -it['icms']))
        elif cst2 not in ('60', '61', '30', '40', '41'):
            ach.append(('Divergente', 'CST da S.T', f'Produto da S.T de RO ({tab}) saiu sem débito, mas com CST {cst}: o certo é CST {orig}60',
                        f'RICMS/RO, Anexo VI, Parte 2 ({tab})', 0.0))
        elif fim not in ('405', '656', '667') and cst2 == '60':
            ach.append(('Divergente', 'CFOP da S.T', f'Produto da S.T com CST {cst} saiu com CFOP {cf}: o CFOP da saída do substituído é 5405',
                        'Convênio s/nº de 1970 (Tabela de CFOP); RICMS/RO, Anexo VI', 0.0))
        return ach
    bc_ = info.get('benef_cond')
    if bc_ and leg == 'Tributado':
        esp = {'I': ('40', '41'), 'II': ('20', '70'), 'III': ('51',), 'V': ('50',)}[bc_['anexo']]
        if cst2 in esp:
            return [('Nota', '', f"Saiu com o benefício (CST {cst}): vale se a operação é a da CONDICIONAL.", '', 0.0)]
    if info.get('st_cest') and interna and (cst2 == '60' or fim == '405') and it['icms'] <= 0:
        return [('Nota', '', 'Saiu como S.T: vale se o produto é do segmento da tabela (informe o CEST no cadastro).', '', 0.0)]
    # ---- produto fora da S.T saindo como S.T
    if interna and (cst2 == '60' or fim == '405') and leg != 'S.T':
        vr = round(it['vl'] * a_int[0] / 100, 2)
        rv = info.get('st_rev')
        quando = f" (saiu da S.T{(' em ' + rv['revogado_em']) if rv and rv.get('revogado_em') else ''}, Tabela {rv['tab']})" if rv else ''
        ach.append(('Divergente', 'Saída sem débito fora da S.T', f"NCM {it['ncm'] or '(vazio)'} não está na S.T de RO{quando}, mas saiu como S.T "
                    f"(CST {cst} / CFOP {cf}) sem débito: o certo é CFOP 5102, CST {orig}00 e alíquota de {_pc(a_int[0])} (≈ R$ {_fm(vr)} de débito).",
                    'RICMS/RO, Anexo VI, Parte 2; Lei 688/96, art. 27', vr))
        return ach
    # ---- benefícios: a nota bate com a regra geral OU com a exceção (benefício) → Correto; com nenhuma → Divergente.
    # Quando o benefício depende de condição fora da nota (destinatário, programa, termo), a CONDICIONAL mostra a condição.
    b = info.get('benef')
    if b and b.get('operacoes') == 'internas' and inter:
        b = None                            # benefício só para operação interna: na interestadual vale a regra geral
        leg = 'Tributado'
    if leg == 'Isento':
        base_b = f"RICMS/RO, Anexo I, Parte {b['parte']}, item {b['item']}"
        if it['icms'] > 0 and not b.get('condicionado'):
            ach.append(('Divergente', 'Isento saiu tributado', f"Produto isento no Anexo I (item {b['item']}) saiu com ICMS de R$ {_fm(it['icms'])}: "
                        f'o certo é CST {orig}40, sem débito.', base_b, -it['icms']))
        elif it['icms'] > 0:
            ach.append(('Nota', '', 'Saiu tributado: a isenção só vale quando a operação cumpre a condição da CONDICIONAL.', base_b, 0.0))
        elif b.get('condicionado'):
            ach.append(('Nota', '', 'Saiu isento: vale se a operação cumpre a condição da CONDICIONAL.', base_b, 0.0))
        return ach
    if leg == 'Redução de BC':
        base_b = f"RICMS/RO, Anexo II, Parte {b['parte']}, item {b['item']}"
        if cst2 == '00' and it['icms'] > 0 and not b.get('condicionado'):
            dif = round(-(it['icms'] - it['vl'] * b['carga'] / 100), 2) if b.get('carga') else 0.0
            ach.append(('Divergente', 'Redução não aplicada', f"Produto com redução de base no Anexo II (item {b['item']}) saiu com a base cheia "
                        f"(CST {cst}): o certo é CST {orig}20" + (f", carga de {_pc(b['carga'])}" if b.get('carga') else '') + '.', base_b, dif))
        elif cst2 in ('20', '70') and b.get('carga') and it['vl'] > 0 and it['icms'] > 0:
            ef = it['icms'] / it['vl'] * 100
            if abs(ef - b['carga']) > 0.3:
                dif = round(it['vl'] * (b['carga'] - ef) / 100, 2)
                ach.append(('Divergente', 'Carga da redução', f"Carga efetiva de {_pc(round(ef, 2))} (ICMS ÷ valor do item); a redução do item {b['item']} "
                            f"leva a carga a {_pc(b['carga'])}" + (f' (débito a menor ≈ R$ {_fm(dif)})' if dif > 0 else f' (débito a mais ≈ R$ {_fm(-dif)})')
                            + '.', base_b, dif))
        return ach
    if leg in ('Diferido', 'Suspenso'):
        esp = '51' if leg == 'Diferido' else '50'
        if cst2 != esp and it['icms'] > 0 and not b.get('condicionado'):
            ach.append(('Divergente', f'{leg} saiu tributado', f"Produto com {leg.lower()} no Anexo {b['anexo']} (item {b['item']}) saiu com ICMS "
                        f"(CST {cst}): o certo é CST {orig}{esp}.", f"RICMS/RO, Anexo {b['anexo']}, Parte {b['parte']}, item {b['item']}", -it['icms']))
        return ach
    # ---- tributado
    if interna:
        if cst2 in CST_SEM_DEBITO and it['icms'] <= 0:
            vr = round(it['vl'] * a_int[0] / 100, 2)
            ach.append(('Divergente', 'Saída sem débito sem benefício', f"Saiu sem débito (CST {cst}), mas o NCM {it['ncm']} não tem isenção, redução, "
                        f"diferimento, suspensão nem S.T em RO: o certo é CST {orig}00 a {_pc(a_int[0])} (≈ R$ {_fm(vr)} de débito).",
                        f"Lei 688/96, {a_int[2]}", vr))
        elif cst2 == '20' and not b:
            ach.append(('Divergente', 'Redução sem previsão', f"Saiu com redução de base (CST {cst}), mas o NCM {it['ncm']} não tem redução no Anexo II: "
                        f"o certo é CST {orig}00 com a base cheia a {_pc(a_int[0])}.", 'RICMS/RO, Anexo II; Lei 688/96, art. 27', 0.0))
        elif cst2 == '00' and it['aliq'] > 0 and abs(it['aliq'] - a_int[0]) > 0.009 and not (
                'Fecoep' in str(a_int[1]) and abs(it['aliq'] - (a_int[0] - 2)) < 0.01):     # Fecoep (2%) destacado à parte (pFCP)
            geral = AT._aliq_interna('99999999', dt_ini)[0]
            if a_int[3] and abs(it['aliq'] - geral) < 0.01:
                ach.append(('Nota', '', f"Saiu a {_pc(it['aliq'])} (alíquota geral): {a_int[3]}.", f'Lei 688/96, {a_int[2]}', 0.0))
            else:
                dif = round(it['bc'] * (a_int[0] - it['aliq']) / 100, 2)
                ach.append(('Divergente', 'Alíquota interna', f"Saiu a {_pc(it['aliq'])}; para {a_int[1]} a alíquota interna é {_pc(a_int[0])}"
                            + (f' (débito a menor ≈ R$ {_fm(dif)})' if dif > 0 else f' (débito a mais ≈ R$ {_fm(-dif)})') + '.',
                            f'Lei 688/96, {a_int[2]}', dif))
    elif inter and it['aliq'] > 0:
        esp = 4.0 if orig in AT.ORIGEM_IMPORTADA else 12.0
        if abs(it['aliq'] - esp) > 0.009:
            dif = round(it['bc'] * (esp - it['aliq']) / 100, 2)
            ach.append(('Divergente', 'Alíquota interestadual', f"Saída de RO para outro estado a {_pc(it['aliq'])} com origem {orig}: o certo é {_pc(esp)}"
                        + (' (produto importado: origem 1, 2, 3 ou 8)' if esp == 4.0 else ' (produto nacional)') + '.',
                        'Resoluções do Senado 22/1989 e 13/2012', dif))
    return ach


# ------------------------------------------------------------------ linguagem simples (tela e planilha para a equipe)
# Cada tipo de divergência vira um "problema" com título, como deve ser e o que fazer — sem LEGENDA/CONDICIONAL.
PROBLEMAS = {
    'Saída sem débito fora da S.T': ('Produto fora da S.T vendido como S.T (sem ICMS)', 'CFOP 5102 · CST 00 · ICMS na alíquota interna',
                                     'Emitir com CFOP 5102, CST 00 e destacar o ICMS'),
    'S.T saiu com ICMS próprio': ('Produto da S.T vendido com ICMS próprio', 'CFOP 5405 · CST 60 · sem débito (o ICMS já foi pago na entrada)',
                                  'Emitir com CFOP 5405 e CST 60, sem destacar ICMS'),
    'CST da S.T': ('Produto da S.T com CST errado', 'CST 60', 'Corrigir o CST para 60'),
    'CFOP da S.T': ('Produto da S.T com CFOP errado', 'CFOP 5405', 'Corrigir o CFOP para 5405'),
    'S.T sem retenção': ('Saída como substituto sem ICMS-ST retido', 'Base e ICMS-ST retido informados no item', 'Informar a base e o ICMS-ST retido'),
    'Isento saiu tributado': ('Produto isento vendido com ICMS', 'CST 40 · sem débito', 'Emitir com CST 40, sem ICMS'),
    'Redução não aplicada': ('Redução de base não aplicada', 'CST 20 com a carga do Anexo II', 'Aplicar a redução de base (CST 20)'),
    'Carga da redução': ('Carga da redução diferente do Anexo II', 'Carga prevista no Anexo II', 'Ajustar a base reduzida para a carga do Anexo II'),
    'Diferido saiu tributado': ('Produto com diferimento vendido com ICMS', 'CST 51 · sem débito', 'Emitir com CST 51'),
    'Suspenso saiu tributado': ('Produto com suspensão vendido com ICMS', 'CST 50 · sem débito', 'Emitir com CST 50'),
    'Saída sem débito sem benefício': ('Vendido sem ICMS sem ter benefício', 'CST 00 · ICMS na alíquota interna', 'Emitir com CST 00 e destacar o ICMS'),
    'Redução sem previsão': ('Redução de base sem previsão no Anexo II', 'CST 00 · base cheia', 'Emitir com CST 00 e base cheia'),
    'Alíquota interna': ('Alíquota interna diferente da prevista', 'Alíquota interna do produto (Lei 688/96, art. 27)', 'Usar a alíquota interna do produto'),
    'Alíquota interestadual': ('Alíquota interestadual errada', '12% (nacional) ou 4% (importado)', 'Usar 12% (nacional) ou 4% (importado)'),
    'Cálculo': ('ICMS diferente de base × alíquota', 'ICMS = base × alíquota', 'Refazer o cálculo do ICMS do item'),
    'Combustível': ('Combustível com CST errado', 'CST 61 (ICMS monofásico)', 'Usar CST 61'),
    'ICMS-ST': ('Substituição tributária na compra em desacordo', 'Entrada conforme a situação do produto na S.T de RO', 'Conferir a S.T do produto na nota de compra'),
    'Crédito ICMS': ('Crédito de ICMS indevido ou com valor errado', 'Crédito igual ao permitido pela nota e pela lei', 'Corrigir o crédito no SPED'),
    'Uso e consumo com crédito': ('Crédito de ICMS em material de uso e consumo', 'Sem crédito (só a partir de 2033 — LC 87/1996, art. 33, I)',
                                  'Retirar o crédito do SPED'),
    'Alíquota': ('Alíquota da compra em desacordo', 'Alíquota correta da operação', 'Conferir a alíquota da nota de compra'),
    'DIFAL': ('DIFAL não lançado na compra de uso/consumo ou ativo', 'Ajuste do DIFAL na nota (C197 RO40000001/2)', 'Lançar o DIFAL'),
    'PIS/COFINS': ('Crédito de PIS/COFINS em produto monofásico', 'Sem crédito de PIS/COFINS', 'Retirar o crédito de PIS/COFINS'),
    'Cadastro': ('Tipo do item no cadastro (0200) diferente da operação', 'Tipo do item coerente com o uso (revenda, uso e consumo, ativo)',
                 'Corrigir o tipo do item no cadastro (0200)'),
}


def _regra_simples(leg, info, es):
    """Como o produto é tributado em RO, em uma frase."""
    a = info.get('aliq') or (0, '', '', None)
    if leg == 'S.T':
        st = info.get('st') or {}
        return f"Substituição tributária (CEST {st.get('cest', '')})" + (' · sai com CFOP 5405 e CST 60, sem ICMS' if es == 'S' else ' · entra com ICMS-ST')
    if leg == 'Uso e consumo':
        return 'Uso e consumo · sem crédito de ICMS'
    if leg == 'Monofásico':
        return 'Combustível · ICMS monofásico (CST 61)'
    if leg in ('Isento', 'Redução de BC', 'Diferido', 'Suspenso'):
        b = info.get('benef') or {}
        t = {'Isento': 'Isento', 'Redução de BC': 'Redução de base', 'Diferido': 'Diferido', 'Suspenso': 'Suspenso'}[leg]
        t += f" (Anexo {b.get('anexo', '')}, item {b.get('item', '')})" if b else ''
        if leg == 'Redução de BC' and b.get('carga'):
            t += f" · carga {_pc(b['carga'])}"
        return t
    t = f"Tributado · alíquota interna {_pc(a[0])}" if a and a[0] else 'Tributado'
    if 'Fecoep' in str(a[1]):
        t += ' (com 2% de Fecoep)'
    rv = info.get('st_rev')
    if rv:
        t += f" · saiu da S.T{(' em ' + rv['revogado_em']) if rv.get('revogado_em') else ''}"
    bc = info.get('benef_cond')
    if bc:
        t += f" · pode ter benefício do Anexo {bc['anexo']}, item {bc['item']}, conforme a operação"
    sc = info.get('st_cest')
    if sc:
        seg = (getattr(AT._tabela_st()[2], 'TABELAS', {}).get(sc['tab'], {}) or {}).get('nome', '') or f"Tabela {sc['tab']}"
        t += f" · é S.T só se for do segmento {seg.lower()} (CEST {sc['cest']})"
    return t


def _como_esta(es, it):
    cf, cst = it.get('cfop') or '', (it.get('cst') or '').zfill(3) if it.get('cst') else ''
    pre = ' · '.join(x for x in (f'CFOP {cf}' if cf else '', f'CST {cst}' if cst else '') if x)
    icms = it.get('icms') or 0
    if es == 'E':
        return f"{pre} · " + (f"crédito de R$ {_fm(icms)}" if icms > 0 else 'sem crédito')
    return f"{pre} · " + (f"ICMS {_pc(it.get('aliq') or 0)} (R$ {_fm(icms)})" if icms > 0 else 'sem ICMS')


def _corrigir(tema, apont):
    m = re.search(r'o (?:certo|correto) é (.+?)(?:\.(?:\s|$)|$)', apont or '')
    if m:
        return 'Corrigir para: ' + m.group(1).strip()
    return PROBLEMAS.get(tema, ('', '', 'Conferir o apontamento'))[2]


# ------------------------------------------------------------------ análise
def analisar(texto, xml_caminhos=None):
    emp, notas, itens = ler_sped(texto)
    dt_ini = emp.get('dt_ini', '')
    st_lista, st_rev, st_ver = _st()
    xmls, lidos, erros_xml = ler_xmls(xml_caminhos) if xml_caminhos else ({}, 0, 0)
    por_nota = defaultdict(list)
    for it in itens:
        por_nota[it['nota_idx']].append(it)
    linhas = []
    sem_itens = []
    simples = 0
    for n in notas:
        its = por_nota.get(n['idx'], [])
        fonte = 'SPED'
        if its and n['chave'] in xmls:
            # o CEST costuma não estar no 0200: pega o do XML (mesmo item ou mesmo código/NCM)
            dx = xmls[n['chave']]['itens']
            por_n = {str(int(x['item'])) if str(x['item']).isdigit() else x['item']: x for x in dx}
            for it in its:
                if not it.get('cest'):
                    x = por_n.get(str(int(it['item'])) if str(it['item']).isdigit() else it['item'])
                    if not x or re.sub(r'\D', '', x.get('ncm') or '') != re.sub(r'\D', '', it.get('ncm') or ''):
                        x = next((y for y in dx if re.sub(r'\D', '', y.get('ncm') or '') == re.sub(r'\D', '', it.get('ncm') or '') and y.get('cest')), None)
                    if x and x.get('cest'):
                        it['cest'] = x['cest']
            for it in its:                      # ICMS destacado na nota (para avisar no uso e consumo)
                x = por_n.get(str(int(it['item'])) if str(it['item']).isdigit() else it['item'])
                if x:
                    it['icms_xml'] = x.get('icms') or 0.0
        if not its and n['es'] == 'S':
            d = xmls.get(n['chave'])
            if d:
                fonte = 'XML'
                its = [dict(x, nota_idx=n['idx'], tipo='', sem_item=False, fonte='XML') for x in d['itens']]
                if not n['uf'] and d.get('dest_uf'):
                    n['uf'] = d['dest_uf']
        if not its:
            sem_itens.append({'es': n['es'], 'mod': n['mod'], 'num': n['num'], 'data': _br(n['dt']), 'chave': n['chave'], 'vl': n['vl']})
            continue
        data8 = _aaaammdd(n['dt']) or _aaaammdd(dt_ini)
        for it in its:
            ncm = re.sub(r'\D', '', it.get('ncm') or '')
            leg, cond, base_leg, info = legenda(ncm, data8, dt_ini, it.get('cest') or '')
            aviso = ''
            if n['es'] == 'E':
                st_it = [info['st']] if info.get('st') else []
                aj = AT._auditar(dict(it, ncm=ncm, cst=it['cst']), n, dt_ini, st_it, st_rev)
                if info.get('st_cest'):         # segmento só pelo CEST: entrar com ou sem ST bate com a regra ou com a exceção
                    aj = [a for a in aj if a[1] != 'ICMS-ST']
                # USO E CONSUMO (CFOP x.556 / x.407 ou item tipo 07 no 0200): não dá crédito; avisa sempre, e o destaque também
                if (it.get('cfop') or '')[1:] in ('556', '407') or it.get('tipo') == '07':
                    leg = 'Uso e consumo'
                    aj = [a for a in aj if a[1] not in ('Crédito ICMS', 'ICMS-ST', 'Alíquota')]
                    if it['icms'] > 0:
                        aj.append(('Divergente', 'Uso e consumo com crédito', f"USO E CONSUMO com crédito de ICMS de R$ {_fm(it['icms'])} no SPED: "
                                   'uso e consumo não dá direito a crédito', 'LC 87/96, art. 33, I'))
                    elif (it.get('icms_xml') or 0) > 0:
                        aviso = f"USO E CONSUMO · nota com ICMS destacado de R$ {_fm(it['icms_xml'])} — sem crédito no SPED (correto)"
                    else:
                        aviso = 'USO E CONSUMO · sem crédito de ICMS'
                ach = []
                geral = AT._aliq_interna('99999999', dt_ini)[0]
                for s, tema, txt, base in aj:
                    if s == 'Info':
                        continue
                    if s == 'Verificar':
                        # o que depende de condição fora da nota vira observação (CONDICIONAL); o resto é divergência
                        a_i = info.get('aliq') or (0, '', '', None)
                        if tema == 'Crédito ICMS' and 'CIAP' in txt:
                            s = 'Nota'
                        elif tema == 'Alíquota' and (info.get('benef') or (a_i[3] and abs((it.get('aliq') or 0) - geral) < 0.01)):
                            s = 'Nota'
                        elif tema == 'Alíquota' and 'Fecoep' in str(a_i[1]) and abs((it.get('aliq') or 0) - (a_i[0] - 2)) < 0.01:
                            continue        # alíquota sem os 2% do Fecoep: o Fecoep vai destacado à parte na nota (pFCP)
                        else:
                            s = 'Divergente'
                    imp = it['icms'] if (s == 'Divergente' and tema in ('Crédito ICMS', 'Uso e consumo com crédito')) else 0.0
                    ach.append((s, tema, txt, base, imp))
            else:
                ach = _auditar_saida(dict(it, ncm=ncm), n, dt_ini, leg, info)
                if it.get('csosn'):
                    simples += 1
            notas_c = [a[2] for a in ach if a[0] == 'Nota']
            ach = [a for a in ach if a[0] != 'Nota']
            res = 'Divergente' if any(a[0] == 'Divergente' for a in ach) else 'Correto'
            pior = [a for a in ach if a[0] == 'Divergente']

            linhas.append({
                'es': n['es'], 'mod': n['mod'], 'nf': n['num'], 'serie': n['ser'], 'data': _br(n['dt']), 'chave': n['chave'],
                'part': n['part'], 'uf': n['uf'], 'item': it.get('item') or it.get('num_item') or '', 'cod': it.get('cod') or '',
                'desc': it.get('desc') or '', 'ncm': ncm, 'cst': (it.get('cst') or '').zfill(3) if it.get('cst') else '', 'cfop': it.get('cfop') or '',
                'vl': round(it.get('vl') or 0, 2), 'bc': round(it.get('bc') or 0, 2), 'aliq': it.get('aliq') or 0, 'icms': round(it.get('icms') or 0, 2),
                'st': round(it.get('st') or 0, 2), 'legenda': leg, 'cond': cond, 'res': res,
                'tema': pior[0][1] if pior else '', 'apont': ' | '.join(a[2] for a in pior) if pior else aviso,
                'base': ' | '.join(dict.fromkeys(a[3] for a in pior)) if pior else base_leg,
                'impacto': round(sum(a[4] for a in ach if a[0] != 'Correto'), 2), 'fonte': it.get('fonte') or fonte,
                'cest': it.get('cest') or '', 'regra': _regra_simples(leg, info, n['es']), 'como': _como_esta(n['es'], it),
                'corrigir': _corrigir(pior[0][1], pior[0][2]) if pior else (aviso or '')})
    return resumir(emp, linhas, sem_itens, simples, st_ver, lidos, erros_xml)


def resumir(emp, linhas, sem_itens, simples, st_ver, lidos, erros_xml):
    res_c = Counter(l['res'] for l in linhas)
    leg_c = Counter(l['legenda'] for l in linhas)
    tipos = defaultdict(lambda: [0, 0.0])
    for l in linhas:
        if l['res'] == 'Divergente':
            tipos[l['tema']][0] += 1
            tipos[l['tema']][1] += max(l['impacto'], 0)
    es = {k: {'Correto': 0, 'Divergente': 0} for k in ('E', 'S')}
    for l in linhas:
        es[l['es']][l['res']] += 1
    prod = defaultdict(lambda: {'q': 0, 'r': 0.0, 'desc': '', 'ncm': '', 'es': set()})
    for l in linhas:
        if l['res'] == 'Divergente':
            k = (l['cod'] or l['desc'], l['ncm'])
            p = prod[k]
            p['q'] += 1
            p['r'] += max(l['impacto'], 0)
            p['desc'], p['ncm'] = l['desc'], l['ncm']
            p['es'].add(l['es'])
    top = sorted(([v['desc'], v['ncm'], v['q'], round(v['r'], 2), ''.join(sorted(v['es']))] for v in prod.values()), key=lambda x: (-x[2], -x[3]))[:8]
    pb = defaultdict(lambda: {'itens': 0, 'notas': set(), 'impacto': 0.0, 'bases': Counter(), 'prods': Counter(), 'ex': '', 'es': set()})
    for l in linhas:
        if l['res'] == 'Divergente':
            g = pb[l['tema']]
            g['itens'] += 1
            g['notas'].add((l['es'], l['nf'], l['serie']))
            g['impacto'] += max(l['impacto'], 0)
            g['bases'][l['base'].split(' | ')[0]] += 1
            g['prods'][l['desc'][:40]] += 1
            g['es'].add(l['es'])
            if not g['ex']:
                g['ex'] = f"{l['desc']} (NCM {l['ncm']}{(' · CEST ' + l['cest']) if l.get('cest') else ''}) — NF {l['nf']}"
    problemas = []
    for t, g in sorted(pb.items(), key=lambda kv: -kv[1]['itens']):
        tit, deve, acao = PROBLEMAS.get(t, (t or 'Outros', '', 'Conferir o apontamento'))
        problemas.append({'tema': t, 'titulo': tit, 'deve': deve, 'acao': acao, 'itens': g['itens'], 'notas': len(g['notas']),
                          'impacto': round(g['impacto'], 2), 'base': g['bases'].most_common(1)[0][0] if g['bases'] else '',
                          'produtos': [p for p, _ in g['prods'].most_common(5)], 'exemplo': g['ex'],
                          'lado': 'entradas e saídas' if len(g['es']) > 1 else ('entradas' if 'E' in g['es'] else 'saídas')})
    risco = round(sum(l['impacto'] for l in linhas if l['res'] != 'Correto' and l['impacto'] > 0), 2)
    amais = round(-sum(l['impacto'] for l in linhas if l['res'] != 'Correto' and l['impacto'] < 0), 2)
    return {
        'empresa': emp.get('nome', ''), 'cnpj': emp.get('cnpj', ''), 'ie': emp.get('ie', ''),
        'periodo': f"{_br(emp.get('dt_ini'))} a {_br(emp.get('dt_fin'))}", 'dt_ini': emp.get('dt_ini', ''),
        'versao_st': st_ver, 'versao_benef': BEN.VERSAO, 'benef_carregado': BEN.CARREGADO,
        'itens': len(linhas), 'entradas': sum(1 for l in linhas if l['es'] == 'E'), 'saidas': sum(1 for l in linhas if l['es'] == 'S'),
        'resultado': {k: res_c.get(k, 0) for k in ('Correto', 'Divergente')},
        'legendas': [[k, leg_c[k]] for k in LEGENDAS if leg_c.get(k)],
        'tipos': sorted([[k, v[0], round(v[1], 2)] for k, v in tipos.items()], key=lambda x: -x[1]),
        'risco': risco, 'pago_a_mais': amais, 'sem_itens': sem_itens, 'simples': simples, 'por_es': es, 'top': top,
        'xml_lidos': lidos, 'xml_erros': erros_xml, 'linhas': linhas, 'problemas': problemas,
        'notas_div': len({(l['es'], l['nf'], l['serie']) for l in linhas if l['res'] == 'Divergente'}),
    }


# ------------------------------------------------------------------ HTML (o que aparece no sistema; versão simples para a equipe)
_CSS = r"""
*{box-sizing:border-box}html,body{margin:0}body{font-family:"Segoe UI",system-ui,sans-serif;background:#f3f5fa;color:#141b2d;font-size:13.5px;line-height:1.5}
.wrap{padding:20px 26px 30px;max-width:1600px;margin:0 auto}
.top{display:flex;justify-content:space-between;align-items:center;gap:16px;margin-bottom:14px}.top .id{display:flex;gap:14px;align-items:center}
.top img{width:52px;height:52px;border-radius:14px;background:#fff;box-shadow:0 6px 16px -10px #1f2a44}
.top h1{margin:0;font-size:21px}.top p{margin:2px 0 0;color:#5a6785;font-size:12.5px}
.aviso{background:#fff7ed;border:1px solid #fed7aa;color:#7c2d12;border-radius:12px;padding:10px 14px;margin:0 0 12px;font-size:12.5px}
.kp{display:grid;grid-template-columns:1.4fr 1fr 1fr 1fr;gap:12px;margin-bottom:16px}
.k{background:#fff;border-radius:16px;padding:14px 18px;box-shadow:0 1px 2px rgba(20,30,60,.05),0 10px 26px rgba(20,30,60,.06);animation:sobe .5s ease both}
.k span{color:#5a6785;font-size:12.5px;display:block}.k b{font-size:26px;display:block}
.k.big{display:flex;gap:16px;align-items:center}.k.big b.n{font-size:40px;line-height:1;color:#dc2626}.k.big b.n.ok{color:#16a34a}.k.big strong{font-size:16px;display:block}
h2{font-size:15px;margin:6px 0 10px}
.pb{background:#fff;border-radius:16px;margin-bottom:10px;box-shadow:0 1px 2px rgba(20,30,60,.05),0 10px 26px rgba(20,30,60,.06);border-left:6px solid #dc2626;
 padding:14px 18px;display:grid;grid-template-columns:1fr 220px;gap:18px;cursor:pointer;transition:transform .12s;animation:sobe .5s ease both}
.pb:hover{transform:translateY(-1px)}.pb.e{border-left-color:#f59e0b}
.pb h3{font-size:15.5px;margin:0}.pb .q{display:grid;grid-template-columns:120px 1fr;gap:3px 10px;margin-top:8px;font-size:13px}.pb .q i{font-style:normal;color:#5a6785;font-weight:600}
.pb .g{color:#15803d;font-weight:700}.pb .x{font-size:11.5px;color:#5a6785;margin-top:6px}
.pb .rt{text-align:right}.pb .rt b{font-size:26px;display:block}.pb .rt span{color:#5a6785;font-size:12px;display:block}.pb .rt em{display:inline-block;margin-top:8px;color:#4f46e5;font-weight:700;font-style:normal}
.ok0{background:#ecfdf5;border:1px solid #bbf7d0;color:#166534;border-radius:14px;padding:14px 18px;font-weight:600}
.card{background:#fff;border-radius:16px;padding:16px 18px;box-shadow:0 1px 2px rgba(20,30,60,.05),0 10px 26px rgba(20,30,60,.06);margin-top:16px}
.card h3{margin:0 0 10px;font-size:14px}
.chips{display:flex;gap:6px;flex-wrap:wrap;margin:0 0 12px;align-items:center}.ch{border:1px solid #d5dbe8;border-radius:20px;padding:5px 12px;font-size:12px;background:#fff;cursor:pointer}
.ch.on{background:#141733;color:#fff;border-color:#141733}.busca{margin-left:auto;border:1px solid #d5dbe8;border-radius:20px;padding:6px 14px;width:280px;font:inherit}
table.it{width:100%;border-collapse:collapse;font-size:12.3px}table.it th{text-align:left;font-size:10.5px;text-transform:uppercase;color:#5a6785;padding:8px;border-bottom:1px solid #e3e8f2;position:sticky;top:0;background:#fff;z-index:1}
table.it td{padding:8px;border-bottom:1px solid #eef1f6;vertical-align:top}table.it tr:hover td{background:#f8faff}
.r{display:inline-block;padding:3px 9px;border-radius:10px;font-weight:700;font-size:11px;white-space:nowrap}.r.Dive{background:#fee2e2;color:#991b1b}.r.Corr{background:#dcfce7;color:#166534}
.mut{color:#5a6785;font-size:11px}.es{font-size:10.5px;font-weight:700;color:#5a6785}.fix{color:#15803d;font-weight:600}
.pg{display:flex;gap:8px;align-items:center;justify-content:flex-end;margin-top:12px;font-size:12px}.pg button{border:1px solid #d5dbe8;background:#fff;border-radius:8px;padding:6px 12px;cursor:pointer}
.rod{font-size:11.5px;color:#5a6785;margin-top:12px}
@keyframes sobe{from{opacity:0;transform:translateY(8px)}to{opacity:1;transform:none}}
@media (max-width:1150px){.kp{grid-template-columns:1fr 1fr}.pb{grid-template-columns:1fr}}
@media print{body{background:#fff}.chips,.pg,.busca{display:none}.k,.pb,.card{animation:none;break-inside:avoid;box-shadow:0 0 0 1px #e3e8f2}table.it th{position:static}}
"""

_JS = r"""
const D=JSON.parse(document.getElementById('dados').textContent);const L=D.linhas;
const F={es:'',res:'',tema:'',q:''};let pg=0;const POR=100;
const esc=s=>String(s==null?'':s).replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
function vis(){const q=F.q.toLowerCase();return L.filter(l=>(!F.es||l.es===F.es)&&(!F.res||l.res===F.res)&&(!F.tema||l.tema===F.tema)&&
 (!q||(l.desc+' '+l.ncm+' '+l.nf+' '+l.cod+' '+l.cfop+' '+l.cest).toLowerCase().includes(q)))}
function tab(){const v=vis(),n=Math.max(1,Math.ceil(v.length/POR));if(pg>=n)pg=n-1;const p=v.slice(pg*POR,pg*POR+POR);
 document.getElementById('tb').innerHTML=p.map(l=>`<tr><td class="es">${l.es==='E'?'ENTRADA':'SAÍDA'}<div class="mut">${l.mod==='65'?'NFC-e':'NF-e'}</div></td><td>${esc(l.nf)}<div class="mut">${esc(l.data)}</div></td>
 <td>${esc(l.desc)}<div class="mut">${esc(l.cod)}${l.fonte==='XML'?' · item do XML':''}</div></td><td>${esc(l.ncm)}${l.cest?`<div class="mut">CEST ${esc(l.cest)}</div>`:''}</td>
 <td>${esc(l.regra)}</td><td>${esc(l.como)}</td><td><span class="r ${l.res.slice(0,4)}">${l.res}</span></td>
 <td>${l.res==='Divergente'?`<span class="fix">${esc(l.corrigir)}</span><div class="mut">${esc(l.apont)}</div><div class="mut">${esc(l.base)}</div>`:`<span class="mut">${esc(l.corrigir||'')}</span>`}</td></tr>`).join('')
 ||'<tr><td colspan="8" class="mut">Nenhum item com esse filtro.</td></tr>';
 document.getElementById('pgi').textContent=`${v.length.toLocaleString('pt-BR')} item(ns) · página ${pg+1} de ${n}`}
function marca(){document.querySelectorAll('.ch[data-f]').forEach(c=>c.classList.toggle('on',F[c.dataset.f]===c.dataset.v&&c.dataset.v!==''))}
function filtra(k,v,rola){F[k]=F[k]===v?'':v;marca();pg=0;tab();if(rola)document.getElementById('itens').scrollIntoView({behavior:'smooth',block:'start'})}
document.querySelectorAll('.ch[data-f]').forEach(c=>c.onclick=()=>filtra(c.dataset.f,c.dataset.v,false));
document.querySelectorAll('.pb[data-tema]').forEach(c=>c.onclick=()=>{F.res='';F.tema='';filtra('tema',c.dataset.tema,true)});
document.getElementById('q').oninput=e=>{F.q=e.target.value;pg=0;tab()};
document.getElementById('ant').onclick=()=>{if(pg>0){pg--;tab()}};document.getElementById('prox').onclick=()=>{pg++;tab()};
F.res=D.temDiv?'Divergente':'';marca();tab();
"""

ICONE = ''      # caminho do ícone do módulo (o Electron passa com --icone; dentro do pacote o renderer não fica acessível ao Python)


def _icone():
    p = ICONE or os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'renderer', 'img', 'menu', 'm-fiscal-auditsped.png')
    try:
        import base64
        with open(p, 'rb') as fh:
            return 'data:image/png;base64,' + base64.b64encode(fh.read()).decode()
    except OSError:
        return ''


def _mil(n):
    return f'{n:,}'.replace(',', '.')


def gerar_html(res, pdf=False):
    e = _h.escape
    rc = res['resultado']
    div = rc['Divergente']
    avisos = []
    if res['sem_itens']:
        avisos.append(f'{_mil(len(res["sem_itens"]))} nota(s) de saída não têm os itens no SPED e os XMLs delas não foram selecionados: ficaram fora '
                      'da auditoria item a item. Selecione os XMLs das NF-e e NFC-e de saída do período.')
    if res['simples']:
        avisos.append(f"{res['simples']} item(ns) com CSOSN ficaram fora: esta auditoria é para empresas do Lucro Real e do Presumido.")
    kpis = (f'<div class="k big"><b class="n{" ok" if not div else ""}">{_mil(div)}</b><div><strong>{"itens com problema" if div else "nenhum item com problema"}</strong>'
            f'<span>em {_mil(res["notas_div"])} nota(s) · {_mil(rc["Correto"])} itens corretos de {_mil(res["itens"])}</span></div></div>'
            f'<div class="k"><span>Problemas diferentes</span><b>{len(res["problemas"])}</b></div>'
            f'<div class="k"><span>ICMS que pode ter faltado</span><b>R$ {_fm(res["risco"])}</b></div>'
            f'<div class="k"><span>ICMS pago a mais</span><b>R$ {_fm(res["pago_a_mais"])}</b></div>')
    cards = ''
    for p in res['problemas']:
        prods = ', '.join(p['produtos'][:4])
        cards += (f'<div class="pb{" e" if p["lado"] == "entradas" else ""}" data-tema="{e(p["tema"])}"><div><h3>{e(p["titulo"])}</h3><div class="q">'
                  f'<i>Onde</i><span>{e(p["lado"].capitalize())}</span>'
                  f'<i>Como deve ser</i><span class="g">{e(p["deve"])}</span>'
                  f'<i>O que fazer</i><span>{e(p["acao"])}</span>'
                  f'<i>Produtos</i><span>{e(prods)}</span>'
                  f'<i>Base legal</i><span>{e(p["base"])}</span></div>'
                  f'<div class="x">Ex.: {e(p["exemplo"])}</div></div>'
                  f'<div class="rt"><b>{_mil(p["itens"])} ite{"m" if p["itens"] == 1 else "ns"}</b><span>em {_mil(p["notas"])} nota(s)</span>'
                  + (f'<span>ICMS a menor ≈ R$ {_fm(p["impacto"])}</span>' if p['impacto'] else '')
                  + ('' if pdf else '<em>Ver os itens →</em>') + '</div></div>')
    if not cards:
        cards = '<div class="ok0">Nenhum problema encontrado: todos os itens batem com a regra do produto no RICMS/RO.</div>'
    if pdf:
        sel = [l for l in res['linhas'] if l['res'] == 'Divergente'][:5000]
        corpo = ''.join(f'<tr><td class="es">{"ENTRADA" if l["es"] == "E" else "SAÍDA"}</td><td>{e(l["nf"])}<div class="mut">{e(l["data"])}</div></td>'
                        f'<td>{e(l["desc"])}<div class="mut">NCM {e(l["ncm"])}</div></td><td>{e(l["regra"])}</td><td>{e(l["como"])}</td>'
                        f'<td><span class="fix">{e(l["corrigir"])}</span><div class="mut">{e(l["base"])}</div></td></tr>' for l in sel)
        tabela = (f'<div class="card" id="itens"><h3>Itens com problema ({_mil(len(sel))})</h3><table class="it"><thead><tr><th>E/S</th><th>NF</th>'
                  '<th>Produto</th><th>Regra do produto</th><th>Como está</th><th>O que corrigir</th></tr></thead>'
                  f'<tbody>{corpo or "<tr><td colspan=6 class=mut>Nenhum item com problema.</td></tr>"}</tbody></table></div>')
    else:
        chips = ''.join(f'<span class="ch" data-f="es" data-v="{v}">{t}</span>' for v, t in (('E', 'Entradas'), ('S', 'Saídas')))
        chips += ''.join(f'<span class="ch" data-f="res" data-v="{r}">{r} {_mil(rc[r])}</span>' for r in ('Divergente', 'Correto'))
        tabela = (f'<div class="card" id="itens"><h3>Itens</h3><div class="chips">{chips}'
                  '<input class="busca" id="q" placeholder="buscar produto, NCM, CEST, código ou NF"></div>'
                  '<div style="overflow:auto;max-height:72vh"><table class="it"><thead><tr><th>E/S</th><th>NF</th><th>Produto</th><th>NCM</th>'
                  '<th>Regra do produto (RICMS/RO)</th><th>Como está na nota / SPED</th><th>Resultado</th><th>O que corrigir</th></tr></thead><tbody id="tb"></tbody></table></div>'
                  '<div class="pg"><span id="pgi"></span><button id="ant">‹ anterior</button><button id="prox">próxima ›</button></div></div>')
    campos = ('es', 'mod', 'nf', 'data', 'desc', 'cod', 'fonte', 'ncm', 'cest', 'regra', 'como', 'res', 'corrigir', 'apont', 'base', 'tema', 'cfop')
    dados = json.dumps({'linhas': [] if pdf else [{k: l.get(k, '') for k in campos} for l in res['linhas']], 'temDiv': bool(div)},
                       ensure_ascii=False).replace('</', '<\\/')
    fontes = f"S.T: Anexo VI até o {e(res['versao_st'])}" + (f" · {e(res['versao_benef'])}" if res['versao_benef'] else '') + ' · alíquotas: Lei 688/96, art. 27'
    ico = _icone()
    return f"""<!doctype html><html lang="pt-BR"><head><meta charset="utf-8"><title>Auditoria do SPED Fiscal · {e(res['empresa'])}</title><style>{_CSS}</style></head>
<body><div class="wrap">
<div class="top"><div class="id">{f'<img src="{ico}" alt="">' if ico else ''}<div><h1>Auditoria do SPED Fiscal · {e(res['empresa'])}</h1>
<p>CNPJ {e(res['cnpj'])} · IE {e(res['ie'])} · {e(res['periodo'])} · entradas e saídas conferidas com o RICMS/RO. Cada problema vem explicado e com o que corrigir.</p></div></div></div>
{''.join(f'<div class="aviso">{e(a)}</div>' for a in avisos)}
<div class="kp">{kpis}</div>
<h2>{"O que precisa ser corrigido" if res['problemas'] else "Resultado"}</h2>{cards}
{tabela}
<p class="rod">{fontes} · Só textos vigentes (revogados e redações anteriores ficam fora) · Nada no SPED é alterado · gerado pelo FiscoCont+</p></div>
<script type="application/json" id="dados">{dados}</script>{'' if pdf else f'<script>{_JS}</script>'}
</body></html>"""


# ------------------------------------------------------------------ Excel (linguagem simples: Resumo, Problemas, Itens)
def gerar_xlsx(res, caminho):
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
    from openpyxl.utils import get_column_letter
    wb = Workbook()
    HDR = PatternFill('solid', fgColor='1F2937')
    HF = Font(name='Calibri', size=10, bold=True, color='FFFFFF')
    F = Font(name='Calibri', size=10)
    B = Font(name='Calibri', size=10, bold=True)
    BD = Border(bottom=Side(style='thin', color='E5E7EB'))
    RES = {'Divergente': ('FDE2E2', '991B1B'), 'Correto': ('E7F6EC', '166534')}
    AW = Alignment(vertical='top', wrap_text=True)

    def cab(ws, cols, wid, linha=1):
        for j, (c, w) in enumerate(zip(cols, wid), 1):
            x = ws.cell(linha, j, c)
            x.font, x.fill = HF, HDR
            x.alignment = Alignment(vertical='center', wrap_text=True)
            ws.column_dimensions[get_column_letter(j)].width = w
        ws.row_dimensions[linha].height = 22
    # ---- Resumo
    ws = wb.active
    ws.title = 'Resumo'
    ws.sheet_view.showGridLines = False
    ws['A1'] = f"Auditoria do SPED Fiscal · {res['empresa']}"
    ws['A1'].font = Font(name='Calibri', size=14, bold=True, color='1F2937')
    ws['A2'] = f"CNPJ {res['cnpj']} · IE {res['ie']} · {res['periodo']}"
    ws['A3'] = 'Como usar: a aba "Problemas" mostra cada tipo de erro e o que fazer; a aba "Itens" traz item a item, com filtro em "Resultado".'
    for c in ('A2', 'A3'):
        ws[c].font = Font(name='Calibri', size=10, color='6B7280')
    rc = res['resultado']
    linhas = [('Itens conferidos', res['itens'], '#,##0'), ('Itens corretos', rc['Correto'], '#,##0'), ('Itens com problema', rc['Divergente'], '#,##0'),
              ('Notas com problema', res['notas_div'], '#,##0'), ('Problemas diferentes', len(res['problemas']), '#,##0'),
              ('ICMS que pode ter faltado (R$)', res['risco'], '#,##0.00'), ('ICMS pago a mais (R$)', res['pago_a_mais'], '#,##0.00'),
              ('Notas de saída sem itens (sem C170 e sem XML)', len(res['sem_itens']), '#,##0')]
    for i, (t, v, f) in enumerate(linhas, 5):
        ws.cell(i, 1, t).font = F
        x = ws.cell(i, 2, v)
        x.font, x.number_format = B, f
        ws.cell(i, 1).border = ws.cell(i, 2).border = BD
    for i, k in ((6, 'Correto'), (7, 'Divergente')):
        ws.cell(i, 1).fill = PatternFill('solid', fgColor=RES[k][0])
    ws.cell(len(linhas) + 6, 1, f"Regras: RICMS/RO (Dec. 22.721/2018) — S.T até o {res['versao_st']}"
            + (f" · {res['versao_benef']}" if res['versao_benef'] else '') + ' · alíquotas: Lei 688/96, art. 27 · gerado pelo FiscoCont+').font = \
        Font(name='Calibri', size=9, color='6B7280')
    ws.column_dimensions['A'].width = 52
    ws.column_dimensions['B'].width = 18
    # ---- Problemas
    ws = wb.create_sheet('Problemas')
    ws.sheet_view.showGridLines = False
    cab(ws, ['Problema', 'Onde', 'Como deve ser', 'O que fazer', 'Itens', 'Notas', 'ICMS a menor (R$)', 'Produtos (exemplos)', 'Base legal'],
        [46, 14, 44, 40, 8, 8, 16, 50, 46])
    for i, p in enumerate(res['problemas'], 2):
        vals = [p['titulo'], p['lado'], p['deve'], p['acao'], p['itens'], p['notas'], p['impacto'], ', '.join(p['produtos']), p['base']]
        for j, v in enumerate(vals, 1):
            x = ws.cell(i, j, v)
            x.font, x.border, x.alignment = (B if j == 1 else F), BD, AW
        ws.cell(i, 7).number_format = '#,##0.00'
    if not res['problemas']:
        ws.cell(2, 1, 'Nenhum problema encontrado.').font = B
    ws.freeze_panes = 'A2'
    # ---- Itens
    ws = wb.create_sheet('Itens')
    ws.sheet_view.showGridLines = False
    cols = ['NF', 'Data', 'Entrada/Saída', 'Código', 'Produto', 'NCM', 'CEST', 'Regra do produto (RICMS/RO)', 'Como está na nota / SPED', 'Resultado',
            'O que corrigir', 'Detalhe', 'Base legal']
    cab(ws, cols, [10, 11, 12, 14, 40, 11, 11, 44, 34, 12, 44, 60, 40])
    fills = {k: (PatternFill('solid', fgColor=v[0]), Font(name='Calibri', size=10, bold=True, color=v[1])) for k, v in RES.items()}
    ordem = sorted(res['linhas'], key=lambda l: (l['res'] != 'Divergente', l['tema'], l['nf']))
    for i, l in enumerate(ordem, 2):
        dv = l['res'] == 'Divergente'
        vals = [l['nf'], l['data'], 'Entrada' if l['es'] == 'E' else 'Saída', l['cod'], l['desc'], l['ncm'], l.get('cest', ''), l['regra'], l['como'],
                l['res'], l['corrigir'] if dv else (l['corrigir'] or '—'), l['apont'] if dv else '', l['base']]
        for j, v in enumerate(vals, 1):
            x = ws.cell(i, j, v)
            x.font, x.border, x.alignment = F, BD, AW
        f, fo = fills[l['res']]
        x = ws.cell(i, 10)
        x.fill, x.font = f, fo
        if dv:
            ws.cell(i, 11).font = Font(name='Calibri', size=10, bold=True, color='166534')
    ws.freeze_panes = 'A2'
    ws.auto_filter.ref = f"A1:M{max(len(ordem) + 1, 2)}"
    ws.page_setup.orientation = 'landscape'
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.page_setup.fitToWidth, ws.page_setup.fitToHeight = 1, 0
    # ---- notas sem itens (quando houver)
    if res['sem_itens']:
        ws = wb.create_sheet('Notas sem itens')
        ws.sheet_view.showGridLines = False
        cab(ws, ['E/S', 'Modelo', 'NF', 'Data', 'Chave', 'Valor'], [6, 8, 10, 12, 48, 14])
        for i, n in enumerate(res['sem_itens'], 2):
            for j, v in enumerate([n['es'], n['mod'], n['num'], n['data'], n['chave'], n['vl']], 1):
                x = ws.cell(i, j, v)
                x.font, x.border = F, BD
            ws.cell(i, 6).number_format = '#,##0.00'
        ws.freeze_panes = 'A2'
    wb.save(caminho)


# ------------------------------------------------------------------ CLI
def main_cli(argv):
    """auditoria-sped --sped arq.txt [--xmls pasta|zip ...] --json saida.json [--html arq.html] [--pdfhtml arq.html] [--xlsx arq.xlsx]"""
    def opt(n):
        return argv[argv.index(n) + 1] if n in argv and argv.index(n) + 1 < len(argv) else None
    xmls = []
    if '--xmls' in argv:
        k = argv.index('--xmls') + 1
        while k < len(argv) and not argv[k].startswith('--'):
            xmls.append(argv[k])
            k += 1
    from fiscal_core import _read_text
    global ICONE
    ICONE = opt('--icone') or ''
    saida = opt('--json')
    try:
        texto = _read_text(opt('--sped'))
        if '|0000|' not in texto[:2000]:
            raise ValueError('O arquivo não é um SPED Fiscal (EFD ICMS/IPI).')
        res = analisar(texto, xmls)
        if opt('--html'):
            with open(opt('--html'), 'w', encoding='utf-8') as fh:
                fh.write(gerar_html(res))
        if opt('--pdfhtml'):
            with open(opt('--pdfhtml'), 'w', encoding='utf-8') as fh:
                fh.write(gerar_html(res, pdf=True))
        if opt('--xlsx'):
            gerar_xlsx(res, opt('--xlsx'))
        resumo = {k: v for k, v in res.items() if k not in ('linhas', 'sem_itens')}
        resumo['sem_itens'] = len(res['sem_itens'])
        out = resumo
    except Exception as ex:  # pragma: no cover
        out = {'erro': str(ex)}
    if saida:
        with open(saida, 'w', encoding='utf-8') as fh:
            json.dump(out, fh, ensure_ascii=False)
    else:
        print(json.dumps(out, ensure_ascii=False)[:2000])
    return 0


if __name__ == '__main__':
    sys.exit(main_cli(sys.argv[1:]))
